import tempfile
import unittest
from unittest.mock import patch

import payments_core as pay


class PaymentFlowAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        pay.init(self.tmp.name, provider='yookassa', shop_id='test',
                 secret_key='test', return_url='https://example.test/tariff')
        self.order = pay.create_order('buyer', 'registration', 30, 50, 990,
                                      email='buyer@example.test', description='Access')

    def tearDown(self):
        self.tmp.cleanup()

    def test_invoice_payload_and_no_silent_fallback(self):
        seen = []

        def fake_request(method, path, payload=None, idempotence_key=None):
            seen.append((method, path, payload))
            return {'id': 'inv-1', 'delivery_method': {'url': 'https://example.test/invoice'}}

        with patch.object(pay, '_yookassa_request', side_effect=fake_request):
            self.assertEqual(pay.start_invoice(self.order), 'https://example.test/invoice')
        self.assertEqual(seen[0][1], '/invoices')
        self.assertEqual(seen[0][2]['delivery_method_data']['type'], 'self')
        self.assertEqual(seen[0][2]['payment_data']['amount']['value'], '990.00')
        self.assertEqual(seen[0][2]['payment_data']['metadata']['order_id'], self.order['id'])
        self.assertNotIn('receipt', seen[0][2]['payment_data'])

        with patch.object(pay, '_yookassa_request', side_effect=pay.PaymentError('provider error')):
            with self.assertRaises(pay.PaymentError):
                pay.start_invoice(self.order)

    def test_webhook_rejects_wrong_invoice_currency_and_amount(self):
        pay.update_order(self.order['id'], invoice_id='inv-1')
        payment = {'id': 'p-1', 'status': 'succeeded',
                   'metadata': {'order_id': self.order['id']},
                   'amount': {'value': '990.00', 'currency': 'RUB'},
                   'invoice_details': {'id': 'inv-1'}}
        with patch.object(pay, 'get_payment', return_value=payment):
            order, status = pay.verify_webhook({'id': 'p-1'})
        self.assertEqual(status, 'succeeded')
        self.assertEqual(order['provider_payment_id'], 'p-1')

        for change in ({'invoice_details': {'id': 'inv-other'}},
                       {'amount': {'value': '990.00', 'currency': 'USD'}},
                       {'amount': {'value': '9.90', 'currency': 'RUB'}}):
            bad = {**payment, **change, 'id': 'p-bad'}
            with self.subTest(change=change), patch.object(pay, 'get_payment', return_value=bad):
                with self.assertRaises(pay.PaymentError):
                    pay.verify_webhook({'id': 'p-bad'})


if __name__ == '__main__':
    unittest.main()
