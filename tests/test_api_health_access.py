"""/api/health: status only for everyone, details and probes for admins (PAR-051)."""

import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())

REPORT = {
    'ok': True,
    'checks': [
        {'name': 'yt-dlp', 'ok': True, 'detail': 'yt-dlp 2026.12.01 OK', 'remediation': None},
        {'name': 'llm', 'ok': True,
         'detail': "Extraction uses Local [OpenAI-compatible] at http://10.0.0.5:11434/v1, "
                   "model 'secret-model'", 'remediation': None},
    ],
}


class ApiHealthAccessTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ['DATA_DIR'] = tempfile.mkdtemp()
        import config as config_module
        import database
        from app import app

        config_module.DATA_DIR = os.environ['DATA_DIR']
        app.config['TESTING'] = True
        database.init_db()
        database.create_local_user('health-admin', 'hash', is_admin=True)
        database.create_local_user('health-user', 'hash', is_admin=False)
        database.create_local_user('health-admin2', 'hash', is_admin=True)
        # The role comes from the row in both auth modes; under OIDC it also
        # needs a recent check by the provider, which a real sign-in records.
        with database.get_db() as conn:
            conn.execute("UPDATE users SET role_checked_at = strftime('%s', 'now')")
            conn.commit()
        cls.app = app

    def setUp(self):
        import health_probe_limit
        health_probe_limit.reset()
        self.calls = []

        def fake(probe_network=False):
            self.calls.append(probe_network)
            return REPORT

        patcher = patch('health.run_health_checks', side_effect=fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _client(self, username=None):
        client = self.app.test_client()
        if username:
            with client.session_transaction() as session:
                session['user'] = username
        return client

    def assert_status_only(self, response, ok=True):
        self.assertEqual(response.status_code, 200 if ok else 503)
        self.assertEqual(response.get_json(),
                         {'ok': ok, 'status': 'ok' if ok else 'unhealthy'})
        self.assertNotIn(b'10.0.0.5', response.data)
        self.assertNotIn(b'secret-model', response.data)
        self.assertIn('no-store', response.headers['Cache-Control'])

    def test_anonymous_gets_status_only(self):
        self.assert_status_only(self._client().get('/api/health'))
        self.assertEqual(self.calls, [False])

    def test_signed_in_user_gets_status_only(self):
        self.assert_status_only(self._client('health-user').get('/api/health'))

    def test_unhealthy_status_code_is_kept_for_monitors(self):
        unhealthy = {**REPORT, 'ok': False}
        with patch('health.run_health_checks', return_value=unhealthy):
            self.assert_status_only(self._client().get('/api/health'), ok=False)

    def test_a_failing_check_hides_the_error_from_non_admins(self):
        with patch('health.run_health_checks', side_effect=RuntimeError('db at 10.0.0.5')):
            anon = self._client().get('/api/health')
            admin = self._client('health-admin').get('/api/health')
        self.assertEqual(anon.status_code, 503)
        self.assertEqual(anon.get_json(), {'ok': False, 'status': 'error'})
        self.assertEqual(admin.get_json()['error'], 'db at 10.0.0.5')

    def test_admin_gets_the_checks(self):
        response = self._client('health-admin').get('/api/health')
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body['status'], 'ok')
        self.assertTrue(body['ok'])
        self.assertEqual(body['checks'], REPORT['checks'])
        self.assertIn('no-store', response.headers['Cache-Control'])

    def test_probe_is_refused_for_anonymous_and_users(self):
        self.assertEqual(self._client().get('/api/health?probe=1').status_code, 401)
        self.assertEqual(
            self._client('health-user').get('/api/health?probe=1').status_code, 403)
        self.assertEqual(self.calls, [])

    def test_admin_probe_runs_and_is_limited_per_admin(self):
        client = self._client('health-admin')
        first = client.get('/api/health?probe=1')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.calls, [True])

        second = client.get('/api/health?probe=1')
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.get_json()['code'], 'rate_limited')
        self.assertTrue(1 <= int(second.headers['Retry-After']) <= 10)
        self.assertEqual(self.calls, [True])

        # The limit is per admin, and a plain check is never limited.
        self.assertEqual(
            self._client('health-admin2').get('/api/health?probe=1').status_code, 200)
        self.assertEqual(client.get('/api/health').status_code, 200)

    def test_probe_limit_expires(self):
        import health_probe_limit

        clock = [1000.0]
        with patch('health_probe_limit.time.monotonic', side_effect=lambda: clock[0]):
            self.assertEqual(health_probe_limit.acquire('a'), 0.0)
            self.assertAlmostEqual(health_probe_limit.acquire('a'), 10.0)
            clock[0] += 10.0
            self.assertEqual(health_probe_limit.acquire('a'), 0.0)

    def test_global_probe_cap(self):
        import health_probe_limit

        clock = [5000.0]
        with patch('health_probe_limit.time.monotonic', side_effect=lambda: clock[0]):
            for i in range(health_probe_limit.GLOBAL_LIMIT):
                self.assertEqual(health_probe_limit.acquire(f'admin-{i}'), 0.0)
            wait = health_probe_limit.acquire('one-more')
            self.assertAlmostEqual(wait, health_probe_limit.GLOBAL_WINDOW)
            clock[0] += health_probe_limit.GLOBAL_WINDOW
            self.assertEqual(health_probe_limit.acquire('one-more'), 0.0)

        with patch('health_probe_limit.acquire', return_value=42.2):
            response = self._client('health-admin').get('/api/health?probe=1')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers['Retry-After'], '43')


if __name__ == '__main__':
    unittest.main()
