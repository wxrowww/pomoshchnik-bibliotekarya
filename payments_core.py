# payments_core.py — ЮKassa API v3 + локальное хранение заказов
# Документация: https://yookassa.ru/developers/api
# Контракт: web.py (create_order / start_payment / start_invoice / verify_webhook)

from __future__ import annotations

import base64
import json
import os
import threading
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

API_BASE = 'https://api.yookassa.ru/v3'

STATUS_PENDING = 'pending'
STATUS_SUCCEEDED = 'succeeded'
STATUS_CANCELED = 'canceled'

PAYMENT_METHODS = ('any', 'sbp', 'bank_card', 'sberbank', 'yoo_money', 'invoice')


class PaymentError(Exception):
    """Ошибка платёжного слоя."""


_lock = threading.RLock()
_cfg: Dict[str, Any] = {
    'data_folder': '',
    'orders_file': '',
    'provider': 'offline',
    'shop_id': '',
    'secret_key': '',
    'return_url': '',
    'vat_code': '1',
    'receipt_mode': 'self_employed_manual',
}


def init(
    data_folder: str,
    provider: str = 'offline',
    shop_id: str = '',
    secret_key: str = '',
    return_url: str = '',
    vat_code: str = '1',
    receipt_mode: str = 'self_employed_manual',
) -> None:
    data_folder = os.path.abspath(data_folder or '.')
    os.makedirs(data_folder, exist_ok=True)
    with _lock:
        _cfg.update({
            'data_folder': data_folder,
            'orders_file': os.path.join(data_folder, 'payment_orders.json'),
            'provider': (provider or 'offline').strip().lower(),
            'shop_id': (shop_id or '').strip(),
            'secret_key': (secret_key or '').strip(),
            'return_url': (return_url or '').strip(),
            'vat_code': str(vat_code or '1').strip() or '1',
            'receipt_mode': (receipt_mode or 'self_employed_manual').strip().lower(),
        })
        if not os.path.exists(_cfg['orders_file']):
            _save_all({})


def enabled() -> bool:
    provider = (_cfg.get('provider') or 'offline').strip().lower()
    if provider in ('none', '0', 'false', 'manual'):
        return False
    return bool(_cfg.get('shop_id') and _cfg.get('secret_key'))


def _load_all() -> Dict[str, dict]:
    fp = _cfg.get('orders_file') or ''
    if not fp or not os.path.exists(fp):
        return {}
    try:
        with open(fp, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_all(data: Dict[str, dict]) -> None:
    fp = _cfg.get('orders_file') or ''
    if not fp:
        return
    tmp = fp + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, fp)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _new_order_id() -> str:
    return 'ord_' + uuid.uuid4().hex[:16]


def get_order(order_id: str) -> Optional[dict]:
    if not order_id:
        return None
    with _lock:
        return dict(_load_all().get(order_id) or {}) or None


def list_orders(user: Optional[str] = None, limit: int = 200) -> List[dict]:
    limit = max(1, min(int(limit or 200), 1000))
    with _lock:
        items = list(_load_all().values())
    if user:
        items = [o for o in items if o.get('user') == user]
    items.sort(key=lambda o: o.get('created_at') or '', reverse=True)
    return [dict(o) for o in items[:limit]]


def update_order(order_id: str, **fields) -> dict:
    if not order_id:
        raise PaymentError('Нет order_id')
    with _lock:
        all_o = _load_all()
        order = all_o.get(order_id)
        if not order:
            raise PaymentError(f'Заказ {order_id} не найден')
        for k, v in fields.items():
            if v is not None:
                order[k] = v
        order['updated_at'] = _now_iso()
        all_o[order_id] = order
        _save_all(all_o)
        return dict(order)


def create_order(
    user: str,
    kind: str,
    days: int,
    searches: int,
    price: float,
    email: str = '',
    description: str = '',
    extra: Optional[dict] = None,
) -> dict:
    """Каждый вызов = новый заказ. Старые pending пользователя -> canceled."""
    if not user:
        raise PaymentError('Нет пользователя')
    kind = (kind or 'renewal').strip()
    if kind not in ('registration', 'renewal', 'test'):
        raise PaymentError('Неизвестный тип заказа')
    try:
        days = int(days or 0)
        searches = int(searches or 0)
        price = round(float(price), 2)
    except (TypeError, ValueError) as e:
        raise PaymentError('Некорректная сумма/параметры') from e
    if price <= 0:
        raise PaymentError('Сумма должна быть больше нуля')
    if price > 1_000_000:
        raise PaymentError('Сумма слишком большая')

    extra = extra if isinstance(extra, dict) else {}
    method = (extra.get('payment_method') or 'any').strip()
    if method not in PAYMENT_METHODS:
        method = 'any'
    request_id = (extra.get('request_id') or '').strip()
    description = (description or f'Оплата доступа ({kind})')[:128]
    email = (email or '').strip()[:200]

    with _lock:
        all_o = _load_all()
        for o in all_o.values():
            if (
                o.get('user') == user
                and o.get('status') == STATUS_PENDING
                and not o.get('applied_at')
            ):
                o['status'] = STATUS_CANCELED
                o['updated_at'] = _now_iso()

        oid = _new_order_id()
        order = {
            'id': oid,
            'user': user,
            'kind': kind,
            'days': days,
            'searches': searches,
            'price': price,
            'currency': 'RUB',
            'description': description,
            'email': email,
            'payment_method': method,
            'request_id': request_id,
            'status': STATUS_PENDING,
            'provider': 'yookassa' if enabled() else 'offline',
            'provider_payment_id': '',
            'provider_test': False,
            'invoice_id': '',
            'confirmation_url': '',
            'receipt_status': '',
            'pay_gen': 1,
            'created_at': _now_iso(),
            'updated_at': _now_iso(),
            'paid_at': '',
            'applied_at': '',
            'invoice_notified_at': '',
            'metadata': {
                'order_id': oid,
                'user': user,
                'kind': kind,
            },
        }
        all_o[oid] = order
        _save_all(all_o)
        return dict(order)


def _auth_header() -> str:
    token = base64.b64encode(
        f"{_cfg['shop_id']}:{_cfg['secret_key']}".encode('utf-8')
    ).decode('ascii')
    return 'Basic ' + token


def _yookassa_request(
    method: str,
    path: str,
    payload: Optional[dict] = None,
    idempotence_key: Optional[str] = None,
    timeout: int = 25,
) -> dict:
    if not enabled():
        raise PaymentError('ЮKassa не настроена (нет shop_id / secret_key)')

    url = API_BASE + path
    body = None
    headers = {
        'Authorization': _auth_header(),
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    if method.upper() in ('POST', 'PUT', 'PATCH'):
        headers['Idempotence-Key'] = idempotence_key or str(uuid.uuid4())
        body = json.dumps(payload or {}, ensure_ascii=False).encode('utf-8')

    try:
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()
    except Exception:
        ctx = None

    req = urllib.request.Request(url, data=body, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode('utf-8') or '{}'
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', 'replace')
        try:
            err = json.loads(raw)
            desc = err.get('description') or err.get('code') or raw[:240]
        except Exception:
            desc = raw[:240]
        raise PaymentError(f'ЮKassa HTTP {e.code}: {desc}') from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise PaymentError(f'Сеть ЮKassa: {e}') from None
    except json.JSONDecodeError as e:
        raise PaymentError(f'Некорректный ответ ЮKassa: {e}') from None


def _return_url_for(order: dict) -> str:
    base = (_cfg.get('return_url') or '').rstrip('/')
    if not base:
        raise PaymentError('Не задан PAYMENT_RETURN_URL')
    sep = '&' if '?' in base else '?'
    return f"{base}{sep}order_id={order['id']}"


def _receipt_payload(order: dict) -> Optional[dict]:
    mode = _cfg.get('receipt_mode') or ''
    if mode == 'self_employed_manual':
        return None
    email = (order.get('email') or '').strip()
    if not email or '@' not in email:
        return None
    try:
        vat = int(_cfg.get('vat_code') or 1)
    except (TypeError, ValueError):
        vat = 1
    return {
        'customer': {'email': email},
        'items': [{
            'description': (order.get('description') or 'Доступ к сервису')[:128],
            'quantity': '1.00',
            'amount': {
                'value': f"{float(order['price']):.2f}",
                'currency': 'RUB',
            },
            'vat_code': vat,
            'payment_mode': 'full_prepayment',
            'payment_subject': 'service',
        }],
    }


def _payment_method_data(method: str) -> Optional[dict]:
    if not method or method in ('any', 'invoice'):
        return None
    return {'type': method}


def get_payment(payment_id: str) -> dict:
    if not payment_id:
        raise PaymentError('Нет payment_id')
    return _yookassa_request('GET', '/payments/' + payment_id)


def fetch_invoice(invoice_id: str) -> dict:
    if not invoice_id:
        raise PaymentError('Нет invoice_id')
    return _yookassa_request('GET', '/invoices/' + invoice_id)


def start_payment(order: dict) -> str:
    if not order or not order.get('id'):
        raise PaymentError('Нет заказа')
    if order.get('status') == STATUS_SUCCEEDED:
        return order.get('confirmation_url') or ''

    method = order.get('payment_method') or 'any'
    payload: Dict[str, Any] = {
        'amount': {
            'value': f"{float(order['price']):.2f}",
            'currency': 'RUB',
        },
        'capture': True,
        'confirmation': {
            'type': 'redirect',
            'return_url': _return_url_for(order),
        },
        'description': (order.get('description') or 'Оплата доступа')[:128],
        'metadata': {
            'order_id': order['id'],
            'user': order.get('user') or '',
            'kind': order.get('kind') or '',
        },
    }
    pmd = _payment_method_data(method)
    if pmd:
        payload['payment_method_data'] = pmd

    receipt = _receipt_payload(order)
    if receipt:
        payload['receipt'] = receipt

    idem = f"pay-{order['id']}-{method}"
    payment = _yookassa_request('POST', '/payments', payload, idempotence_key=idem)

    payment_id = payment.get('id') or ''
    conf = payment.get('confirmation') or {}
    url = conf.get('confirmation_url') or ''
    test_flag = bool(payment.get('test'))

    update_order(
        order['id'],
        provider_payment_id=payment_id,
        confirmation_url=url,
        provider_test=test_flag,
        status=STATUS_PENDING if payment.get('status') in (
            'pending', 'waiting_for_capture'
        ) else (STATUS_SUCCEEDED if payment.get('status') == 'succeeded' else STATUS_PENDING),
    )
    if not url and payment.get('status') != 'succeeded':
        raise PaymentError('ЮKassa не вернула ссылку на оплату')
    return url


def start_invoice(order: dict) -> str:
    if not order or not order.get('id'):
        raise PaymentError('Нет заказа')

    payment_data = {
        'amount': {'value': f"{float(order['price']):.2f}", 'currency': 'RUB'},
        'capture': True,
        'description': (order.get('description') or 'Оплата доступа')[:128],
        'metadata': {
            'order_id': order['id'],
            'user': order.get('user') or '',
            'kind': order.get('kind') or '',
        },
    }
    receipt = _receipt_payload(order)
    if receipt:
        payment_data['receipt'] = receipt
    payload = {
        'payment_data': payment_data,
        'delivery_method_data': {'type': 'self'},
        'cart': [{
            'description': (order.get('description') or 'Оплата доступа')[:128],
            'quantity': 1.0,
            'price': {
                'value': f"{float(order['price']):.2f}",
                'currency': 'RUB',
            },
        }],
        'expires_at': (datetime.utcnow() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
        'locale': 'ru_RU',
        'description': (order.get('description') or 'Оплата доступа')[:128],
        'metadata': {
            'order_id': order['id'],
            'user': order.get('user') or '',
            'kind': order.get('kind') or '',
        },
    }

    idem = f"inv-{order['id']}"
    invoice = _yookassa_request('POST', '/invoices', payload, idempotence_key=idem)
    invoice_id = invoice.get('id') or ''
    url = (invoice.get('delivery_method') or {}).get('url') or ''
    if not invoice_id or not url:
        raise PaymentError('ЮKassa не вернула счёт-ссылку')
    update_order(order['id'], invoice_id=invoice_id, confirmation_url=url,
                 payment_method='invoice', provider_test=bool(invoice.get('test')))
    return url


def verify_webhook(obj: dict) -> Tuple[dict, str]:
    if not isinstance(obj, dict):
        raise PaymentError('Пустой объект платежа')

    payment_id = (obj.get('id') or '').strip()
    if not payment_id:
        raise PaymentError('Нет id платежа')

    payment = get_payment(payment_id)
    status_raw = (payment.get('status') or '').strip()
    if status_raw == 'succeeded':
        status = STATUS_SUCCEEDED
    elif status_raw == 'canceled':
        status = STATUS_CANCELED
    else:
        status = STATUS_PENDING

    meta = payment.get('metadata') or {}
    order_id = (meta.get('order_id') or '').strip()

    with _lock:
        all_o = _load_all()
        order = None
        if order_id and order_id in all_o:
            order = all_o[order_id]
        else:
            for o in all_o.values():
                if o.get('provider_payment_id') == payment_id:
                    order = o
                    break

        if not order:
            raise PaymentError(f'Заказ для платежа {payment_id} не найден')

        if (payment.get('amount') or {}).get('currency') != 'RUB':
            raise PaymentError('Валюта платежа не совпадает с заказом')
        invoice_id = order.get('invoice_id') or ''
        if invoice_id:
            if (payment.get('invoice_details') or {}).get('id') != invoice_id:
                raise PaymentError('Платёж не относится к счёту заказа')
            if order.get('provider_payment_id') and order['provider_payment_id'] != payment_id:
                invoice = fetch_invoice(invoice_id)
                if ((invoice.get('metadata') or {}).get('order_id') != order['id']
                        or (invoice.get('payment_details') or {}).get('id') != payment_id):
                    raise PaymentError('Повторная оплата счёта не подтверждена')
        elif order.get('provider_payment_id') and order['provider_payment_id'] != payment_id:
            raise PaymentError('Платёж не совпадает с заказом')

        amount = ((payment.get('amount') or {}).get('value')) or ''
        try:
            paid_amount = float(amount)
        except (TypeError, ValueError):
            paid_amount = -1
        if abs(paid_amount - float(order.get('price') or 0)) > 0.02:
            raise PaymentError(
                f'Сумма платежа ({paid_amount}) не совпадает с заказом ({order.get("price")})'
            )

        order['provider_payment_id'] = payment_id
        order['provider_test'] = bool(payment.get('test'))
        if status == STATUS_SUCCEEDED:
            order['status'] = STATUS_SUCCEEDED
            if not order.get('paid_at'):
                order['paid_at'] = _now_iso()
        elif status == STATUS_CANCELED:
            if order.get('status') != STATUS_SUCCEEDED:
                order['status'] = STATUS_CANCELED
        order['updated_at'] = _now_iso()
        all_o[order['id']] = order
        _save_all(all_o)
        return dict(order), status


def sync_order_with_provider(order_id: str) -> dict:
    order = get_order(order_id)
    if not order:
        raise PaymentError('Заказ не найден')
    payment_id = order.get('provider_payment_id') or ''
    if order.get('invoice_id') and not payment_id:
        inv = fetch_invoice(order['invoice_id'])
        details = inv.get('payment_details') or {}
        payment_id = details.get('id') or ''
        if inv.get('status') == 'canceled' and not payment_id:
            return update_order(order_id, status=STATUS_CANCELED)
    if not payment_id:
        return order
    checked, _status = verify_webhook({'id': payment_id})
    return checked
