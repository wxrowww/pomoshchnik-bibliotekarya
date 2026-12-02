"""Exercise the device API without importing the large server or its real data."""
import ast
import copy
import re
import threading
import time
import unittest
import uuid
import warnings
from datetime import datetime
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[2] / 'web.py'
FUNCTIONS = {'api_desktop_devices', 'api_desktop_task', 'api_desktop_permissions',
             'api_desktop_revoke', 'api_desktop_unlink', 'api_desktop_identity',
             'api_desktop_snapshot'}


class Request:
    method = 'POST'
    is_json = True
    content_length = 100

    def __init__(self):
        self.headers = {'X-Desktop-Device': '1'}
        self.host_url = 'https://example.test/'
        self.body = {}

    def get_json(self, silent=True):
        return self.body


class DeviceTaskTests(unittest.TestCase):
    def setUp(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
        selected = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS:
                node.decorator_list = []
                selected.append(node)
        self.assertEqual(len(selected), len(FUNCTIONS))
        self.files = {}
        self.request = Request()
        self.session = {'user': 'alice'}
        self.device_id = str(uuid.uuid4())
        self.browser_checks_blocked = False

        def load_json(name, default):
            return copy.deepcopy(self.files.get(name, default))

        def save_json(name, value):
            self.files[name] = copy.deepcopy(value)

        def snapshot(user):
            return {'user': user, 'books': copy.deepcopy(self.files.get('library', {}).get(user, [])),
                    'readers': copy.deepcopy(self.files.get('readers', {}).get(user, [])),
                    'loans': copy.deepcopy(self.files.get('loans', {}).get(user, []))}

        env = {'request': self.request, 'session': self.session, 'jsonify': lambda value: value,
               'check_auth_soft': lambda: True, 'is_demo': lambda: False,
               'auth_gate': lambda: None, 'account_check_denial': lambda user: None,
               '_browser_checks_blocked': lambda: self.browser_checks_blocked,
               '_BROWSER_CHECKS_OFF': 'Browser checks disabled',
               'load_json': load_json, 'save_json': save_json, 'add_log': lambda *args: None,
               '_desktop_sync_snapshot': snapshot,
               'load_library': lambda: load_json('library', {}),
               'save_library': lambda value: save_json('library', value),
               'load_readers': lambda: load_json('readers', {}),
               'save_readers': lambda value: save_json('readers', value),
               'load_loans': lambda: load_json('loans', {}),
               'save_loans': lambda value: save_json('loans', value),
               'action_lock': threading.RLock(), 'DESKTOP_DEVICES_FILE': 'devices',
               'DESKTOP_REVOKED_FILE': 'revoked', 'DESKTOP_ONLINE_SECONDS': 150,
               'DESKTOP_REVOKE_TTL': 900, 'DESKTOP_RELEASE_VERSION': '0.5.8',
               'DESKTOP_PLATFORMS': {'linux': 'Linux'}, 're': re, 'time': time,
               'uuid': uuid, 'datetime': datetime}
        exec(compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), 'exec'), env)
        self.api = env

    def call(self, name, body, device=True):
        self.request.method = 'POST'
        self.request.body = body
        self.request.headers = {'X-Desktop-Device': '1'} if device else {}
        return self.api[name]()

    def heartbeat(self, checks=False, local_change=False):
        return self.call('api_desktop_devices', {'id': self.device_id, 'version': '0.5.8', 'bridge_version': 2,
            'platform': 'linux', 'permissions': {'checks': checks, 'storage': False},
            'local_change': local_change})

    def test_task_requires_permission_and_reports_real_completion(self):
        self.assertIsNone(self.heartbeat()['task'])
        self.assertEqual(self.call('api_desktop_task', {'id': self.device_id}, False)[1], 409)
        self.assertEqual(self.call('api_desktop_permissions', {'id': self.device_id, 'checks': True}, False)['ok'], True)
        self.assertEqual(self.call('api_desktop_task', {'id': self.device_id}, False)[1], 409)
        self.heartbeat(checks=True)
        queued = self.call('api_desktop_task', {'id': self.device_id}, False)['task']
        self.assertEqual(queued['state'], 'queued')
        claimed = self.heartbeat(checks=True)['task']
        self.assertEqual(claimed['id'], queued['id'])
        self.assertEqual(claimed['state'], 'running')
        self.assertIsNone(self.heartbeat(checks=True)['task'])
        self.assertTrue(self.call('api_desktop_devices', {'id': self.device_id, 'action': 'task_progress',
            'task_id': queued['id'], 'progress': 42})['ok'])
        self.assertEqual(self.files['devices']['alice'][self.device_id]['task']['progress'], 42)
        self.assertTrue(self.call('api_desktop_devices', {'id': self.device_id, 'action': 'task_done',
            'task_id': queued['id'], 'ok': True, 'message': 'готово'})['ok'])
        self.assertEqual(self.files['devices']['alice'][self.device_id]['last_task']['message'], 'готово')
        self.assertEqual(self.call('api_desktop_devices', {'id': self.device_id, 'action': 'task_done',
            'task_id': queued['id'], 'ok': True})[1], 409)

    def test_task_is_scoped_to_account_and_revoke_blocks_heartbeat(self):
        self.heartbeat(checks=True, local_change=True)
        self.session['user'] = 'bob'
        self.assertEqual(self.call('api_desktop_task', {'id': self.device_id}, False)[1], 404)
        self.session['user'] = 'alice'
        self.assertTrue(self.call('api_desktop_revoke', {'id': self.device_id}, False)['ok'])
        self.assertEqual(self.heartbeat(checks=True)['revoked'], True)

    def test_browser_permission_blocks_task_even_when_device_allows_it(self):
        self.heartbeat(checks=True, local_change=True)
        self.browser_checks_blocked = True
        response, code = self.call('api_desktop_task', {'id': self.device_id}, False)
        self.assertEqual(code, 403)
        self.assertEqual(response['error'], 'Browser checks disabled')
        self.assertIsNone(self.files['devices']['alice'][self.device_id]['task'])
        self.browser_checks_blocked = False
        self.assertEqual(self.call('api_desktop_task', {'id': self.device_id}, False)['task']['state'], 'queued')

    def test_old_client_cannot_receive_new_task_protocol(self):
        self.call('api_desktop_devices', {'id': self.device_id, 'version': '0.5.6',
            'platform': 'linux', 'permissions': {'checks': True, 'storage': False},
            'local_change': True})
        response, code = self.call('api_desktop_task', {'id': self.device_id}, False)
        self.assertEqual(code, 409)
        self.assertIn('Обновите', response['error'])

    def test_voluntary_unlink_removes_device_without_revocation(self):
        self.heartbeat()
        self.assertTrue(self.call('api_desktop_unlink', {'id': self.device_id})['ok'])
        self.assertNotIn(self.device_id, self.files['devices']['alice'])
        self.assertNotIn(self.device_id, self.files.get('revoked', {}))
        self.assertIsNone(self.heartbeat()['task'])

    def test_snapshot_merges_check_result_but_rejects_catalog_conflict(self):
        original = {'id': 'book1', 'title': 'Книга', 'status_fsem': 'Не проверено',
                    'checked_at': '2026-01-01T00:00:00', 'updated_at': '2026-01-01T00:00:00'}
        self.files['library'] = {'alice': [original]}
        self.request.headers = {'X-Desktop-Sync': '1'}
        self.request.body = {'user': 'alice', 'books': [{**original, 'status_fsem': 'Опасно',
            'checked_at': '2026-11-30T10:00:00', 'updated_at': '2026-11-30T10:00:00'}],
            'readers': [], 'loans': []}
        self.assertTrue(self.api['api_desktop_snapshot']()['ok'])
        self.assertEqual(self.files['library']['alice'][0]['status_fsem'], 'Опасно')
        self.request.body['books'][0]['title'] = 'Другая книга'
        response, code = self.api['api_desktop_snapshot']()
        self.assertEqual(code, 409)
        self.assertEqual(response['conflicts'][0]['id'], 'book1')


if __name__ == '__main__':
    unittest.main()
