"""Платёжный слой: заказы и провайдеры оплаты.

Заготовка для эквайринга (ЮKassa и аналоги). Сейчас поддерживается:
  * yookassa — редирект на страницу оплаты ЮKassa (карта, СБП, ЮMoney);
  * offline  — без онлайн-кассы: счёт/реквизиты, подтверждение вручную.

Ключи берутся из окружения (.env):
  PAYMENT_PROVIDER=yookassa
  YOOKASSA_SHOP_ID=...
  YOOKASSA_SECRET_KEY=...
  PAYMENT_RETURN_URL=https://sverka-fsem.ru/tariff?paid=1

Пока ключей нет, enabled() = False и заказы не создаются: сайт работает
по прежней схеме (реквизиты + «Я оплатил»).
"""

import base64
import json
import os
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime

DATA_DIR = None
ORDERS_FILE = None
_lock = threading.Lock()

CONFIG = {
    'provider': 'offline',
    'shop_id': '',
    'secret_key': '',
    'return_url': '',
    'api_base': 'https://api.yookassa.ru/v3',
    'vat_code': 1,
    'timeout': 20,
}

ALLOWED_STATUSES = ('created', 'pending', 'succeeded', 'canceled', 'refunded')


class PaymentError(Exception):
    pass


def init(data_dir, **overrides):
    """Вызывается один раз при старте приложения."""
    global DATA_DIR, ORDERS_FILE
    DATA_DIR = data_dir
    ORDERS_FILE = os.path.join(data_dir, 'payments.json')
    for k, v in overrides.items():
        if k in CONFIG and v not in (None, ''):
            CONFIG[k] = v
    try:
        CONFIG['vat_code'] = int(CONFIG['vat_code'])
    except Exception:
        CONFIG['vat_code'] = 1


def provider_name():
    return (CONFIG.get('provider') or 'offline').strip().lower()


def enabled():
    """Онлайн-оплата доступна только когда провайдер и ключи заданы."""
    p = provider_name()
    if p == 'yookassa':
        return bool(CONFIG.get('shop_id') and CONFIG.get('secret_key'))
    return False


def _now():
    return datetime.now().isoformat(timespec='seconds')


def _load():
    try:
        with open(ORDERS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get('orders'), dict):
            return data
    except Exception:
        pass
    return {'orders': {}}


def _save(data):
    tmp = ORDERS_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, ORDERS_FILE)


def _new_id():
    return 'ord_' + uuid.uuid4().hex[:16]


def get_order(order_id):
    return _load()['orders'].get(order_id)


def list_orders(user=None, limit=50):
    items = list(_load()['orders'].values())
    if user:
        items = [o for o in items if o.get('user') == user]
    items.sort(key=lambda o: o.get('created_at') or '', reverse=True)
    return items[:limit]


def create_order(user, kind, days, searches, price, email='', description='', extra=None):
    """Создаёт локальный заказ. Повторный вызов для незавершённого заказа
    того же пользователя возвращает существующий (идемпотентность)."""
    price = round(float(price or 0), 2)
    if price <= 0:
        raise PaymentError('Некорректная сумма')
    with _lock:
        data = _load()
        for o in data['orders'].values():
            if (o.get('user') == user and o.get('kind') == kind
                    and o.get('status') in ('created', 'pending')
                    and abs(float(o.get('price') or 0) - price) < 0.01):
                return o
        order = {
            'id': _new_id(),
            'user': user,
            'kind': kind,
            'days': int(days or 0),
            'searches': int(searches or 0),
            'price': price,
            'currency': 'RUB',
            'email': email or '',
            'description': description or 'Доступ к сервису сверки с ФСЭМ',
            'provider': provider_name(),
            'provider_payment_id': '',
            'confirmation_url': '',
            'status': 'created',
            'created_at': _now(),
            'paid_at': '',
            'applied_at': '',
            'payload': {},
        }
        if extra:
            order.update(extra)
        data['orders'][order['id']] = order
        _save(data)
        return order


def update_order(order_id, **fields):
    with _lock:
        data = _load()
        order = data['orders'].get(order_id)
        if not order:
            return None
        if 'status' in fields and fields['status'] not in ALLOWED_STATUSES:
            raise PaymentError('Недопустимый статус')
        order.update(fields)
        _save(data)
        return order


# ---------------------------------------------------------------- providers

def _request(method, url, payload=None, idempotence_key=None):
    body = None
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    auth = base64.b64encode(
        ('%s:%s' % (CONFIG['shop_id'], CONFIG['secret_key'])).encode('utf-8')
    ).decode('ascii')
    headers['Authorization'] = 'Basic ' + auth
    if idempotence_key:
        headers['Idempotence-Key'] = idempotence_key
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=CONFIG['timeout']) as resp:
            return json.loads(resp.read().decode('utf-8') or '{}')
    except urllib.error.HTTPError as e:
        detail = ''
        try:
            detail = e.read().decode('utf-8')[:500]
        except Exception:
            pass
        raise PaymentError('ЮKassa HTTP %s: %s' % (e.code, detail))
    except urllib.error.URLError as e:
        raise PaymentError('Нет связи с ЮKassa: %s' % e.reason)


def _receipt(order):
    """Чек по 54-ФЗ. vat_code=1 — без НДС; для услуг обязательны
    payment_subject/payment_mode."""
    receipt = {
        'items': [{
            'description': (order.get('description') or 'Доступ к сервису')[:128],
            'quantity': '1.00',
            'amount': {'value': '%.2f' % float(order['price']), 'currency': order.get('currency') or 'RUB'},
            'vat_code': CONFIG['vat_code'],
            'payment_subject': 'service',
            'payment_mode': 'full_payment',
        }]
    }
    if order.get('email'):
        receipt['customer'] = {'email': order['email']}
    return receipt


def start_payment(order):
    """Создаёт платёж у провайдера и сохраняет ссылку на оплату."""
    if not enabled():
        raise PaymentError('Онлайн-оплата не настроена: задайте YOOKASSA_SHOP_ID и YOOKASSA_SECRET_KEY')
    payload = {
        'amount': {'value': '%.2f' % float(order['price']), 'currency': order.get('currency') or 'RUB'},
        'capture': True,
        'confirmation': {'type': 'redirect', 'return_url': CONFIG.get('return_url') or ''},
        'description': (order.get('description') or 'Доступ к сервису')[:128],
        'metadata': {'order_id': order['id'], 'user': order.get('user') or ''},
        'receipt': _receipt(order),
    }
    data = _request('POST', CONFIG['api_base'] + '/payments', payload,
                    idempotence_key=order['id'])
    url = ((data.get('confirmation') or {}).get('confirmation_url') or '')
    status = data.get('status') or 'pending'
    update_order(order['id'],
                 provider_payment_id=data.get('id') or '',
                 confirmation_url=url,
                 status='pending' if status in ('pending', 'waiting_for_capture') else status,
                 payload={'provider_status': status})
    return url


def fetch_payment(payment_id):
    """Читает фактический статус платежа у провайдера (для проверки вебхука)."""
    if not payment_id:
        raise PaymentError('Нет идентификатора платежа')
    return _request('GET', CONFIG['api_base'] + '/payments/' + str(payment_id))


def verify_webhook(object_payload):
    """Проверяет уведомление по данным провайдера, а не по телу запроса.

    Возвращает (order, provider_status). Бросает PaymentError, если платёж
    не совпадает с заказом или сумма другая.
    """
    payment_id = (object_payload or {}).get('id')
    if not payment_id:
        raise PaymentError('В уведомлении нет id платежа')
    payment = fetch_payment(payment_id)
    order_id = ((payment.get('metadata') or {}).get('order_id') or '')
    order = get_order(order_id)
    if not order:
        raise PaymentError('Заказ не найден: %s' % order_id)
    if order.get('provider_payment_id') and order['provider_payment_id'] != payment_id:
        raise PaymentError('Платёж не относится к заказу')
    try:
        amount = float(((payment.get('amount') or {}).get('value')) or 0)
    except Exception:
        amount = 0.0
    if abs(amount - float(order.get('price') or 0)) > 0.01:
        raise PaymentError('Сумма платежа не совпадает с заказом')
    return order, (payment.get('status') or '')


def provider_status_url(payment_id):
    return CONFIG['api_base'] + '/payments/' + str(payment_id)
