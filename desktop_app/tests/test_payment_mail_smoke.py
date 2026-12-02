"""Small checks for payment selection and theme-aware verification mail."""
import os
import sys
import importlib
import tempfile
import re
import unittest
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from unittest.mock import patch

os.environ['FSEM_DATA_FOLDER'] = tempfile.mkdtemp(prefix='fsem-payment-mail-')
os.environ['APP_ENV'] = 'dev'
os.environ['PAYMENT_PROVIDER'] = 'offline'
os.environ['PAYMENT_TEST_TARIFF_ENABLED'] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

web = importlib.import_module(os.environ.get('FSEM_TEST_WEB_MODULE', 'web'))  # noqa: E402


class PaymentMailSmoke(unittest.TestCase):
    def test_checkout_return_tracks_the_exact_order(self):
        core = web.payments_core
        order = {'id': 'ord_exact', 'user': 'alice', 'price': 1.0,
                 'currency': 'RUB', 'payment_method': 'any'}
        response = {'id': 'payment-exact', 'status': 'pending',
                    'confirmation': {'confirmation_url': 'https://yookassa.ru/pay/example'}}
        with patch.dict(core.CONFIG, {'provider': 'yookassa', 'shop_id': 'test',
                                      'secret_key': 'test',
                                      'return_url': 'https://sverka-fsem.ru/pay/return'}), \
             patch.object(core, '_request', return_value=response) as request, \
             patch.object(core, 'update_order'):
            self.assertEqual(core.start_payment(order), response['confirmation']['confirmation_url'])
        payload = request.call_args.args[2]
        self.assertEqual(parse_qs(urlsplit(payload['confirmation']['return_url']).query)['order_id'],
                         ['ord_exact'])
        client = web.app.test_client()
        response = client.get('/pay/return?order_id=ord_exact')
        self.assertIn('order_id=ord_exact', response.headers['Location'])

    def test_second_paid_registration_adds_access(self):
        base = datetime.now() + timedelta(days=5)
        user = {'approved': True, 'access_until': base.isoformat(),
                'search_limit': 3, 'searches': 1}
        order = {'id': 'second-paid', 'user': 'alice', 'kind': 'registration',
                 'days': 14, 'searches': 3, 'price': 990}
        with patch.object(web, 'load_users', return_value={'alice': user}), \
             patch.object(web, 'save_users'), \
             patch.object(web.payments_core, 'update_order'), \
             patch.object(web, 'add_log'), \
             patch.object(web, 'add_notification'), \
             patch.object(web.socketio, 'emit'):
            self.assertTrue(web._apply_paid_order(order))
        self.assertEqual(user['search_limit'], 6)
        self.assertEqual(user['searches'], 1)
        self.assertEqual((datetime.fromisoformat(user['access_until']) - base).days, 14)
        self.assertIn(order['id'], user['applied_payment_orders'])

    def test_canceled_checkout_can_start_again(self):
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        old = {'id': 'old', 'status': 'pending', 'provider_payment_id': 'p-old',
               'confirmation_url': 'https://yookassa.ru/old'}
        fresh = {'id': 'fresh', 'status': 'created', 'provider_payment_id': '',
                 'confirmation_url': ''}
        plan = {'name': 'Старт', 'price': 990, 'days': 14, 'searches': 3}
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web, 'current_plans', return_value={'start': plan}), \
             patch.object(web, 'load_users', return_value={'alice': {'email': 'alice@example.test'}}), \
             patch.object(web.payments_core, 'create_order', side_effect=[old, fresh]) as create, \
             patch.object(web, '_sync_payment_order', return_value={**old, 'status': 'canceled'}), \
             patch.object(web.payments_core, 'start_payment', return_value='https://yookassa.ru/new'), \
             patch.object(web, '_mark_renew_started'):
            response = client.post('/api/pay/create', json={'plan': 'start', 'method': 'any'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['order_id'], 'fresh')
        self.assertEqual(create.call_count, 2)

    def test_confirmed_webhook_grants_access_once(self):
        order = {'id': 'paid-webhook', 'user': 'alice', 'kind': 'registration',
                 'days': 14, 'searches': 3, 'price': 990, 'status': 'pending'}
        user = {'approved': False, 'search_limit': 0, 'searches': 0}
        def update(_order_id, **fields):
            order.update(fields)
            return order
        client = web.app.test_client()
        event = {'event': 'payment.succeeded', 'object': {'id': 'provider-paid'}}
        with patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web.payments_core, 'verify_webhook', return_value=(order, 'succeeded')), \
             patch.object(web.payments_core, 'update_order', side_effect=update), \
             patch.object(web, 'load_users', return_value={'alice': user}), \
             patch.object(web, 'save_users'), \
             patch.object(web, 'add_log'), \
             patch.object(web, 'add_notification'), \
             patch.object(web.socketio, 'emit'):
            self.assertEqual(client.post('/pay/yookassa/webhook', json=event).status_code, 200)
            self.assertEqual(client.post('/pay/yookassa/webhook', json=event).status_code, 200)
        self.assertTrue(user['approved'])
        self.assertEqual(user['search_limit'], 3)
        self.assertEqual(user['applied_payment_orders'], ['paid-webhook'])

    def test_webhook_retries_when_provider_has_not_confirmed(self):
        client = web.app.test_client()
        with patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web.payments_core, 'verify_webhook',
                          return_value=({'id': 'waiting'}, 'pending')), \
             patch.object(web, '_apply_paid_order') as apply:
            response = client.post('/pay/yookassa/webhook',
                                   json={'event': 'payment.succeeded',
                                         'object': {'id': 'provider-waiting'}})
        self.assertEqual(response.status_code, 503)
        apply.assert_not_called()

    def test_work_place_controls_match_route(self):
        page = '<div class="container"></div></body></html>'
        with patch.object(web, '_is_desktop_app', return_value=False):
            check = web._with_work_place(page, 'checks', '/app/file')
            library = web._with_work_place(page, 'data', '/library')
        self.assertIn('Где сверять', check)
        self.assertIn('fsem://open/local/app/file', check)
        self.assertNotIn('id="workPlaceDevice"', check)
        self.assertIn('Где хранить библиотеку', library)
        self.assertIn('id="workPlaceDevice"', library)
        self.assertIn('/api/desktop/preferences', library)
        with web.app.app_context():
            self.assertIn('Где сверять', web.render_template_string(check))
            self.assertIn('Где хранить библиотеку', web.render_template_string(library))
        with patch.object(web, '_is_desktop_app', return_value=True):
            self.assertEqual(web._with_work_place(page, 'data', '/library'), page)

    def test_mail_themes(self):
        for theme in ('green', 'dark', 'light'):
            markup = web._wrap_mail('Код', '123456', '10 минут', theme)
            self.assertIn('123456', markup)
            self.assertNotIn('var(--', markup)
            self.assertIn(web._MAIL_PALETTES[theme]['outer'], markup)

    def test_mail_copy_link_hides_code_and_expires(self):
        markup = web._wrap_mail('Код', '654321', '10 минут', 'dark')
        link = re.search(r'href="([^"]*/copy-code/([A-Za-z0-9_-]+))"', markup)
        self.assertIsNotNone(link)
        self.assertNotIn('654321', link.group(1))
        client = web.app.test_client()
        response = client.get('/copy-code/' + link.group(2))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'654321', response.data)
        self.assertIn('no-store', response.headers['Cache-Control'])
        web.copy_code_tokens[link.group(2)]['expires'] = 0
        self.assertEqual(client.get('/copy-code/' + link.group(2)).status_code, 410)

    def test_real_one_ruble_payment_needs_receipt(self):
        self.assertEqual(web._paid_receipt_status({'kind': 'test', 'provider_test': False}), 'needs_manual')
        self.assertEqual(web._paid_receipt_status({'kind': 'test', 'provider_test': True}), 'sandbox')

    def test_payment_controls(self):
        for marker in ('id="payOnline"', "const payMethod = 'any'", 'refreshPaymentStatus'):
            self.assertIn(marker, web.TARIFF_HTML)
        self.assertIn('/api/pay/status', {rule.rule for rule in web.app.url_map.iter_rules()})
        self.assertTrue(web.PAYMENT_TEST_TARIFF_ENABLED)

    def test_invoice_rejects_malformed_contacts_before_saving(self):
        client = web.app.test_client()
        body = {'plan': 'base', 'org': 'МБУК Библиотека', 'inn': '026007122114',
                'phone': '+7 900 000-00-00', 'email': 'office@example.org'}
        for change in ({'org': 'мкмкмкмк'}, {'inn': '11уауауауа'}, {'inn': '026007122115'},
                       {'phone': '+7 900 abc'}, {'phone': '+7 900 000-00-00abc'},
                       {'email': 'name@@mail.ru'}):
            response = client.post('/api/invoice_request', json={**body, **change})
            self.assertEqual(response.status_code, 400)
            self.assertFalse(response.json['success'])

    def test_notification_delete_actions(self):
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'delete_notification', return_value=True) as one, \
             patch.object(web, 'delete_read_notifications', return_value=2) as read:
            result = client.post('/api/notifications/delete', json={'id': 'notice-1'})
            self.assertTrue(result.json['success'])
            one.assert_called_once_with('alice', 'notice-1')
            result = client.post('/api/notifications/delete', json={'read': True})
            self.assertEqual(result.json['removed'], 2)
            read.assert_called_once_with('alice')

    def test_invoice_uses_provider_and_binds_paid_order(self):
        core = web.payments_core
        order = core.create_order('alice', 'test', 0, 0, 1, email='alice@example.test',
                                  extra={'payment_method': 'invoice'})
        created = {'id': 'in-example', 'status': 'pending',
                   'delivery_method': {'url': 'https://yookassa.ru/my/i/example'}}
        with patch.object(core, 'enabled', return_value=True), \
             patch.object(core, '_request', return_value=created) as request:
            self.assertEqual(core.start_invoice(order), created['delivery_method']['url'])
        args = request.call_args
        self.assertEqual(args.args[1], core.CONFIG['api_base'] + '/invoices')
        self.assertEqual(args.args[2]['payment_data']['amount']['value'], '1.00')
        self.assertEqual(args.args[2]['metadata']['order_id'], order['id'])
        paid = {'id': 'payment-example', 'status': 'succeeded', 'paid': True,
                'amount': {'value': '1.00', 'currency': 'RUB'},
                'metadata': {'order_id': order['id']}, 'invoice_details': {'id': 'in-example'}}
        with patch.object(core, 'fetch_payment', return_value=paid):
            verified, status = core.verify_webhook({'id': 'payment-example'})
        self.assertEqual(verified['id'], order['id'])
        self.assertEqual(status, 'succeeded')
        paid['invoice_details']['id'] = 'other-invoice'
        with patch.object(core, 'fetch_payment', return_value=paid):
            with self.assertRaises(core.PaymentError):
                core.verify_webhook({'id': 'payment-example'})

    def test_invoice_retry_accepts_only_new_payment_confirmed_by_provider(self):
        core = web.payments_core
        order = {'id': 'invoice-retry', 'user': 'alice', 'price': 990,
                 'invoice_id': 'invoice-1', 'provider_payment_id': 'canceled-attempt'}
        payment = {'id': 'new-attempt', 'status': 'succeeded', 'paid': True,
                   'amount': {'value': '990.00', 'currency': 'RUB'},
                   'metadata': {'order_id': order['id']},
                   'invoice_details': {'id': 'invoice-1'}}
        invoice = {'id': 'invoice-1', 'metadata': {'order_id': order['id']},
                   'payment_details': {'id': 'new-attempt'}}
        with patch.object(core, 'get_order', return_value=order), \
             patch.object(core, 'fetch_payment', return_value=payment), \
             patch.object(core, 'fetch_invoice', return_value=invoice):
            verified, status = core.verify_webhook({'id': 'new-attempt'})
            self.assertEqual(verified['id'], order['id'])
            self.assertEqual(status, 'succeeded')
            invoice['payment_details']['id'] = 'another-payment'
            with self.assertRaises(core.PaymentError):
                core.verify_webhook({'id': 'new-attempt'})

    def test_one_ruble_card_and_sbp_payloads(self):
        core = web.payments_core
        for method in ('sbp', 'bank_card'):
            order = core.create_order('alice', 'test', 0, 0, 1, email='alice@example.test',
                                      extra={'payment_method': method})
            created = {'id': 'payment-' + method, 'status': 'pending',
                       'confirmation': {'confirmation_url': 'https://yookassa.ru/pay/example'}}
            with patch.object(core, 'enabled', return_value=True), \
                 patch.object(core, '_request', return_value=created) as request:
                self.assertEqual(core.start_payment(order), created['confirmation']['confirmation_url'])
            payload = request.call_args.args[2]
            self.assertEqual(payload['amount']['value'], '1.00')
            self.assertEqual(payload['payment_method_data']['type'], method)
            self.assertEqual(payload['confirmation']['type'], 'redirect')
            self.assertTrue(payload['capture'])

    def test_code_pages(self):
        client = web.app.test_client()
        for route in ('/register', '/reset_password'):
            response = client.get(route)
            self.assertEqual(response.status_code, 200)
            self.assertIn('Вставить код из буфера'.encode(), response.data)

    def test_payment_status_checks_ownership_and_provider(self):
        order = {'id': 'order-1', 'user': 'alice', 'provider_payment_id': 'provider-1',
                 'status': 'pending', 'applied_at': ''}
        def update(_id, **fields):
            order.update(fields)
        def apply(_order):
            order['applied_at'] = 'now'
            return True
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web.payments_core, 'get_order', return_value=order), \
             patch.object(web.payments_core, 'verify_webhook', return_value=(order, 'succeeded')) as verify, \
             patch.object(web.payments_core, 'update_order', side_effect=update), \
             patch.object(web, '_apply_paid_order', side_effect=apply):
            response = client.get('/api/pay/status?order_id=order-1')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json['status'], 'succeeded')
            self.assertTrue(response.json['access_applied'])
            verify.assert_called_once_with({'id': 'provider-1'})
            order['user'] = 'bob'
            self.assertEqual(client.get('/api/pay/status?order_id=order-1').status_code, 404)

    def test_invoice_status_uses_invoice_and_payment_ids(self):
        order = {'id': 'order-2', 'user': 'alice', 'invoice_id': 'in-example',
                 'provider_payment_id': '', 'status': 'pending', 'applied_at': ''}
        invoice = {'id': 'in-example', 'status': 'succeeded',
                   'metadata': {'order_id': 'order-2'},
                   'payment_details': {'id': 'payment-example'}}
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        def update(_id, **fields):
            order.update(fields)
        def apply(_order):
            order['applied_at'] = 'now'
            return True
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web.payments_core, 'get_order', return_value=order), \
             patch.object(web.payments_core, 'fetch_invoice', return_value=invoice), \
             patch.object(web.payments_core, 'verify_webhook', return_value=(order, 'succeeded')) as verify, \
             patch.object(web.payments_core, 'update_order', side_effect=update), \
             patch.object(web, '_apply_paid_order', side_effect=apply):
            response = client.get('/api/pay/status?order_id=order-2')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['status'], 'succeeded')
        self.assertEqual(order['provider_payment_id'], 'payment-example')
        verify.assert_called_once_with({'id': 'payment-example'})

    def test_one_ruble_test_order_does_not_start_renewal(self):
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        fake = {'id': 'test-1', 'price': 1.0, 'confirmation_url': ''}
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web, 'load_users', return_value={'alice': {'email': 'alice@example.test'}}), \
             patch.object(web.payments_core, 'create_order', return_value=fake) as create, \
             patch.object(web.payments_core, 'start_payment', return_value='https://yookassa.ru/pay/test'), \
             patch.object(web, '_mark_renew_started') as renewal:
            response = client.post('/api/pay/create', json={'plan': 'test', 'method': 'sbp'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['success'])
        self.assertEqual(create.call_args.args[1:5], ('test', 0, 0, 1.0))
        self.assertEqual(create.call_args.kwargs['extra']['payment_method'], 'sbp')
        renewal.assert_not_called()

    def test_tariff_shows_test_and_provider_checkout_button(self):
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        info = {'expired': False, 'not_activated': False,
                'remaining_seconds': 864000, 'left': 3, 'limit': 3,
                'remaining_str': '10 дней'}
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, 'load_users', return_value={'alice': {'approved': False, 'onboarding_done': True}}), \
             patch.object(web, 'load_settings', return_value={}), \
             patch.object(web, 'get_user_limit_info', return_value=info), \
             patch.object(web, '_get_user_payments', return_value=[]), \
             patch.object(web, '_active_payment_for', return_value=None), \
             patch.object(web.payments_core, 'list_orders', return_value=[]), \
             patch.object(web, '_payments_ready', return_value=True):
            response = client.get('/tariff')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Проверка оплаты'.encode(), response.data)
        if web.__name__ == 'web123':
            self.assertIn('Физическое лицо'.encode(), response.data)
            self.assertNotIn(b'data-test-pay=', response.data)
        else:
            self.assertIn('Оплата онлайн'.encode(), response.data)
        self.assertIn(b'id="payOnline"', response.data)

    def test_web123_test_tariff_uses_persistent_provider_order(self):
        if web.__name__ != 'web123':
            self.skipTest('web123 payment route')
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        order = {'id': 'test-one-ruble', 'status': 'created', 'provider_payment_id': ''}
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, '_payments_ready', return_value=True), \
             patch.object(web, 'load_users', return_value={'alice': {'email': 'alice@example.test'}}), \
             patch.object(web.payments_core, 'create_order', return_value=order) as create, \
             patch.object(web.payments_core, 'start_payment', return_value='https://yookassa.ru/test'):
            response = client.post('/api/pay/order', json={'plan': 'test', 'method': 'sbp'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['redirect_url'], 'https://yookassa.ru/test')
        self.assertEqual(create.call_args.args[4], 1.0)
        self.assertEqual(create.call_args.kwargs['extra']['payment_method'], 'sbp')

    def test_web123_test_tariff_hidden_before_keys_are_set(self):
        if web.__name__ != 'web123':
            self.skipTest('web123 payment page')
        client = web.app.test_client()
        with client.session_transaction() as sess:
            sess['user'] = 'alice'
        info = {'expired': False, 'not_activated': False,
                'remaining_seconds': 864000, 'left': 3, 'limit': 3,
                'remaining_str': '10 дней'}
        with patch.object(web, 'check_auth_soft', return_value=True), \
             patch.object(web, 'is_demo', return_value=False), \
             patch.object(web, 'load_users', return_value={'alice': {'approved': False, 'onboarding_done': True}}), \
             patch.object(web, 'load_settings', return_value={}), \
             patch.object(web, 'get_user_limit_info', return_value=info), \
             patch.object(web, '_get_user_payments', return_value=[]), \
             patch.object(web, '_active_payment_for', return_value=None), \
             patch.object(web.payments_core, 'list_orders', return_value=[]), \
             patch.object(web, '_payments_ready', return_value=False):
            response = client.get('/tariff')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'data-plan-card="test"', response.data)
        self.assertIn(b'data-plan-card="base"', response.data)


if __name__ == '__main__':
    unittest.main()
