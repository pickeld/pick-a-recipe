"""Which push endpoints the server will POST to, at subscribe and send time.

The endpoint is client-supplied and the server sends signed requests to it, so
anything outside the allow-list would turn notifications into an SSRF channel.
"""

import base64
import os
import socket
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())

import push  # noqa: E402
import requests  # noqa: E402
from requests.adapters import BaseAdapter  # noqa: E402

_POLICY_ENV = ('PUSH_RELAY_ORIGINS', 'PUSH_UNIFIEDPUSH', 'UNIFIEDPUSH_ORIGINS')
FCM = 'https://fcm.googleapis.com/fcm/send/abc'
RELAY_ISSUED_ID = (
    '1k1.ijUXD7d2ynkXtnEqYlJnv4IGSZo74YQj8X_fP7pXhGN84L3k1VQ5qvUsHvO_KQT-TsMD'
    '9W6A5i4JbXpwhAjFJ3v-64eUR_macEyi3YTX2elK_8-XepEZrmpBuu01cjBUFnrZjJyiej3Z'
    'DY4lYwd1iXhpL9M0gGOb8GjswjZMPjJqilIoj6c4P1dYXPgyEf95PV3qpPlH29C5Yo32_0EC'
    '0vGc2H9GcxEWBkAU0H03AboDP0smoE5opqYo3f4yBHhyPmRRYMxREPa7cj1KadCYhOZn3Kui'
    'izc1ZINnLCOS9qNHe8fL06xY6_YqbLnsebqS3shyNBXGOBbpp08O0OqQ_k7AwVgkvpYT5w2s'
    'TaFjOO-Wi8cNpgJXmHDvm0GztVki1ffyTDX3hl94PJLFVPr09xf2kZBojK2q6wBt7QR1n-dk'
    'kcekZUld3CEu4Mmv9neDhB2WYP5URZjlWTsP1uTNRgK47jexhfdxG5MgvouCA6c-41BNe8qa'
    'JPbD6wtX-L20mugXkYoPeHKuzqDRYmGcYHclX69f4RrGTPaz0AWqcSklH-WenN7ACQ1O2PMC'
    '9ru_DLRolAGiOotF73aiB4hhM3HDUpf3bnOKDu8EnPdk0VPI7CQDqRvLwUxJEYtcVZyyuWwR'
    'jU0kdSn48nAH0nbI3TgyhjbImkgrppxc0wAG59sdT4I7VqBug_kaTNXSElEpctejh-jjoyEd'
    'Tu65eF2gewH5gftIe3ITfWUufeeBlV0YsPsDtNYs-PrjsUu-YaB7ROvbfMghHHUPpjAwPq1j'
    'YARGJdIjwHLum-kD-ioH422twQi71q3SnNY-oyfCXxI2XCzS6zewsUc30Y93hlvo_0lzmvLV'
    'EDTBF8lyJ1m31Sx9PvaUkIrHcEx8nnPezQkfuNEbwHX0gXYYKTt3mUbQ13wOOPNzvqKK612k'
    'uJEYh-CXafG3a7ncRFl8WqymtVouPtjH8I84ilRDBgLZ6f60rJeBoZcxiddToV4W7Cq5PuPY'
    'O1Khv0mUmlcetJzWmpjfZcxASkc0WljKdE41nibV9_OBHpbi3HB0zKJnkCLgFoEhzL4lFN5G'
    '9CM'
)


def _env(**values):
    clean = {k: v for k, v in os.environ.items() if k not in _POLICY_ENV}
    return patch.dict(os.environ, {**clean, **values}, clear=True)


def _addrinfo(ip):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))]


class TestBrowserHosts(unittest.TestCase):

    def setUp(self):
        patcher = _env()
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_known_browser_services_are_accepted(self):
        for url in (
            FCM,
            'https://updates.push.services.mozilla.com/wpush/v2/abc',
            'https://web.push.apple.com/QH8Y?x=1',
            'https://wns2-db5p.notify.windows.com/w/?token=abc',
        ):
            with self.subTest(url=url):
                dest = push.classify_endpoint(url)
                self.assertEqual(dest.kind, 'webpush')
                self.assertEqual(dest.url, url)

    def test_case_trailing_dot_and_default_port_are_normalized(self):
        dest = push.classify_endpoint('HTTPS://FCM.GoogleAPIs.com.:443/fcm/Send/AbC?k=V')

        self.assertEqual(dest.origin, 'https://fcm.googleapis.com')
        self.assertEqual(dest.url, 'https://fcm.googleapis.com/fcm/Send/AbC?k=V')

    def test_look_alikes_and_unsafe_urls_are_rejected(self):
        for url in (
            'https://evilnotify.windows.com/w/',
            'https://notify.windows.com/w/',
            'https://fcm.googleapis.com.evil.com/fcm/send/abc',
            'https://android.googleapis.com/gcm/send/abc',
            'https://push.example/abc',
            'http://fcm.googleapis.com/fcm/send/abc',
            'https://fcm.googleapis.com:8443/fcm/send/abc',
            'https://fcm.googleapis.com:443:1/fcm/send/abc',
            'https://user:pw@fcm.googleapis.com/fcm/send/abc',
            'https://user@fcm.googleapis.com/fcm/send/abc',
            'https://fcm.googleapis.com/fcm/send/abc#frag',
            'https://fcm.googleapis.com../fcm/send/abc',
            'https://fcm%2egoogleapis.com/fcm/send/abc',
            'https://fcm.googleapis.com\\@evil.com/abc',
            'https://fcm.googleapis.com/fcm send/abc',
            'https://fcm.googleapis.com',
            'https://1.2.3.4/push',
            'https://127.1/push',
            'https://0x7f.1/push',
            'https://[::1]/push',
            'https://localhost/push',
            'https://printer.local/push',
            FCM + 'a' * 2048,
            None, 42, {'endpoint': FCM},
        ):
            with self.subTest(url=url):
                with self.assertRaises(push.PushEndpointRejected):
                    push.classify_endpoint(url)


class TestConfiguredOrigins(unittest.TestCase):

    def test_relays_are_off_by_default(self):
        for value in (None, '', ' none '):
            env = {} if value is None else {'PUSH_RELAY_ORIGINS': value}
            with self.subTest(value=value), _env(**env):
                self.assertEqual(push.relay_origins(), ())
                with self.assertRaises(push.PushEndpointRejected):
                    push.classify_endpoint('https://relay.example.com/push/1k1.abc')

    def test_listed_relays_are_parsed_and_bad_entries_ignored(self):
        raw = ('https://relay.example.com, http://plain.example.com, '
               'https://pathy.example.com/x, https://RELAY2.example.com:443/')
        with _env(PUSH_RELAY_ORIGINS=raw), self.assertLogs('push', 'WARNING') as logs:
            origins = push.relay_origins()

        self.assertEqual(origins, ('https://relay.example.com', 'https://relay2.example.com'))
        self.assertEqual(len(logs.records), 2)

    def test_a_bad_entry_is_logged_without_its_secrets(self):
        raw = 'https://user:hunter2@relay.example.com, https://up.example.com/topic?token=s3cret'
        with _env(PUSH_RELAY_ORIGINS=raw), self.assertLogs('push', 'WARNING') as logs:
            self.assertEqual(push.relay_origins(), ())
        text = '\n'.join(logs.output)
        for secret in ('hunter2', 'user', 's3cret', 'topic'):
            self.assertNotIn(secret, text)

    def test_ip_and_local_names_are_not_valid_origins(self):
        raw = ('https://203.0.113.7, https://0x7f.1, https://relay.local, '
               'https://relay.localhost, https://relay.internal')
        with _env(PUSH_RELAY_ORIGINS=raw), self.assertLogs('push', 'WARNING') as logs:
            self.assertEqual(push.relay_origins(), ())
        self.assertEqual(len(logs.records), 5)

    def test_an_origin_in_both_lists_is_only_a_relay(self):
        with _env(PUSH_RELAY_ORIGINS='https://both.example.com', PUSH_UNIFIEDPUSH='true',
                  UNIFIEDPUSH_ORIGINS='https://both.example.com, https://up.example.com'), \
                self.assertLogs('push', 'WARNING'):
            self.assertEqual(push.unifiedpush_origins(), ('https://up.example.com',))
            with self.assertRaises(push.PushEndpointRejected):
                push.classify_endpoint('https://both.example.com/UP?token=abc')

    def test_relay_endpoints_must_be_push_slash_id(self):
        with _env(PUSH_RELAY_ORIGINS='https://relay.example.com'):
            dest = push.classify_endpoint('https://relay.example.com/push/1k1.aB_-9')
            self.assertEqual(dest.kind, 'relay')
            for path in ('/push/', '/push/a/b', '/other/abc', '/push/1k1.abc?x=1',
                         '/push/abc', '/push/1k1.', '/push/.abc', '/push/1k1.a.b'):
                with self.subTest(path=path), self.assertRaises(push.PushEndpointRejected):
                    push.classify_endpoint('https://relay.example.com' + path)

    def test_an_id_the_relay_issued_is_accepted(self):
        # Sealed by push-relay's KeyRing.seal for a 729-character FCM token, the
        # same shape /register returns. Keep it in step with the relay's ID format.
        endpoint = 'https://relay.example.com/push/' + RELAY_ISSUED_ID
        with _env(PUSH_RELAY_ORIGINS='https://relay.example.com'):
            self.assertEqual(push.classify_endpoint(endpoint).kind, 'relay')

    def test_unifiedpush_needs_the_switch_and_an_admin_listing(self):
        url = 'https://up.example.com/UP?token=abc'
        with _env(UNIFIEDPUSH_ORIGINS='https://up.example.com'):
            self.assertEqual(push.unifiedpush_origins(), ())
            with self.assertRaises(push.PushEndpointRejected):
                push.classify_endpoint(url)
        with _env(PUSH_UNIFIEDPUSH='true', UNIFIEDPUSH_ORIGINS='https://up.example.com'):
            self.assertEqual(push.classify_endpoint(url).kind, 'unifiedpush')
            with self.assertRaises(push.PushEndpointRejected):
                push.classify_endpoint('https://other.example.com/UP?token=abc')


class _RedirectAdapter(BaseAdapter):
    def __init__(self):
        super().__init__()
        self.sent = []

    def send(self, request, **kwargs):
        self.sent.append(request.url)
        resp = requests.Response()
        resp.status_code = 302
        resp.headers['Location'] = 'https://169.254.169.254/latest/'
        resp.url = request.url
        resp.request = request
        resp._content = b''
        return resp

    def close(self):
        pass


def _receiver_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    point = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b'=').decode()  # noqa: E731
    return b64(point), b64(os.urandom(16))


class TestPolicyAtSend(unittest.TestCase):

    def setUp(self):
        from database import get_db
        with get_db() as conn:
            conn.execute('DELETE FROM push_subscriptions')
            conn.commit()
        self.p256dh, self.auth = _receiver_keys()
        self._real = (push.webpush, push._executor)

        class _Inline:
            def submit(self, fn, *args):
                fn(*args)

        push._executor = _Inline()
        patcher = _env()
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        push.webpush, push._executor = self._real

    def _save(self, endpoint):
        from database import save_push_subscription
        save_push_subscription('alice', endpoint, self.p256dh, self.auth)

    def _stored(self):
        from database import get_push_subscriptions
        return {s['endpoint'] for s in get_push_subscriptions('alice')}

    def _capture(self, side_effect=None):
        calls = []

        def fake(**kwargs):
            calls.append(kwargs)
            if side_effect:
                side_effect(kwargs)

        push.webpush = fake
        return calls

    def test_disallowed_rows_are_skipped_but_kept(self):
        self._save(FCM)
        self._save('https://push.example/secret-token')
        calls = self._capture()

        with self.assertLogs('push', 'WARNING') as logs:
            push.notify_user('alice', title='t', body='b')

        self.assertEqual([c['subscription_info']['endpoint'] for c in calls], [FCM])
        self.assertEqual(self._stored(), {FCM, 'https://push.example/secret-token'})
        self.assertIn("'push.example'", logs.output[0])
        self.assertNotIn('secret-token', logs.output[0])

    def test_a_redirect_is_never_followed(self):
        self._save(FCM)
        adapter = _RedirectAdapter()
        real_target = push._send_target

        def target(dest):
            url, headers, session = real_target(dest)
            session.mount('https://', adapter)
            return url, headers, session

        with patch.object(push, '_send_target', target):
            push.notify_user('alice', title='t', body='b')

        # Real pywebpush, real encryption: one POST, and a 302 is a failure.
        self.assertEqual(adapter.sent, [FCM])
        self.assertEqual(self._stored(), {FCM})

    def test_unifiedpush_posts_to_the_checked_ip_under_the_real_name(self):
        from url_safety import TlsHostnameAdapter
        os.environ.update(PUSH_UNIFIEDPUSH='1', UNIFIEDPUSH_ORIGINS='https://up.example.com')
        self._save('https://up.example.com/UP?token=abc')
        calls = self._capture()

        with patch('url_safety.socket.getaddrinfo', return_value=_addrinfo('93.184.216.34')):
            push.notify_user('alice', title='t', body='b')

        call = calls[0]
        self.assertEqual(call['subscription_info']['endpoint'], 'https://93.184.216.34/UP?token=abc')
        self.assertEqual(call['headers'], {'Host': 'up.example.com'})
        self.assertEqual(call['vapid_claims']['aud'], 'https://up.example.com')
        session = call['requests_session']
        self.assertFalse(session.trust_env)
        adapter = session.get_adapter('https://93.184.216.34/')
        self.assertIsInstance(adapter, TlsHostnameAdapter)
        self.assertEqual(adapter._tls_hostname, 'up.example.com')

    def test_unifiedpush_host_on_a_private_address_is_not_sent_to(self):
        os.environ.update(PUSH_UNIFIEDPUSH='1', UNIFIEDPUSH_ORIGINS='https://up.example.com')
        self._save('https://up.example.com/UP?token=abc')
        calls = self._capture()

        with patch('url_safety.socket.getaddrinfo', return_value=_addrinfo('10.0.0.5')), \
                self.assertLogs('push', 'WARNING'):
            push.notify_user('alice', title='t', body='b')

        self.assertEqual(calls, [])
        self.assertEqual(self._stored(), {'https://up.example.com/UP?token=abc'})

    def test_relay_key_mismatch_is_reported_not_pruned(self):
        os.environ['PUSH_RELAY_ORIGINS'] = 'https://relay.example.com'
        self._save('https://relay.example.com/push/1k1.abc')

        def mismatch(_kwargs):
            exc = push.WebPushException('forbidden')
            exc.response = SimpleNamespace(status_code=403, text='{"error":"vapid_key_mismatch"}')
            raise exc

        self._capture(side_effect=mismatch)
        with self.assertLogs('push', 'WARNING') as logs:
            push.notify_user('alice', title='t', body='b')

        self.assertIn('VAPID', logs.output[0])
        self.assertEqual(self._stored(), {'https://relay.example.com/push/1k1.abc'})

    def test_unlisting_a_relay_keeps_its_rows(self):
        self._save('https://relay.example.com/push/1k1.abc')
        calls = self._capture()

        with self.assertLogs('push', 'WARNING'):
            push.notify_user('alice', title='t', body='b')

        self.assertEqual(calls, [])
        self.assertEqual(self._stored(), {'https://relay.example.com/push/1k1.abc'})


if __name__ == '__main__':
    unittest.main()
