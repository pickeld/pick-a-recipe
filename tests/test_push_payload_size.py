"""Every job notification fits the 2,048-byte payload budget.

Push services cap the encrypted message near 4 KB, and a relay that forwards
it to APNs base64-encodes it inside its own envelope. Long Hebrew recipe names
and error messages are the realistic way to blow past that, so these drive the
real job hooks with them and encrypt what comes out.
"""

import base64
import json
import os
import sys
import tempfile
import unicodedata
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())

from test_push_endpoint_policy import _receiver_keys  # noqa: E402

ENDPOINT = 'https://fcm.googleapis.com/fcm/send/size'
HEBREW_WITH_NIQQUD = ('בְּרֵאשִׁית בָּרָא אֱלֹהִים ' * 100)[:2000]
EMOJI_AND_QUOTES = ('👨‍👩‍👧‍👦🏳️‍🌈 "שקשוקה" \\ ' * 100)[:2000]
TRAILING_JUNK = set('\u200d\ufe0e\ufe0f\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


class TestJobNotificationSize(unittest.TestCase):

    def setUp(self):
        import job_manager
        import push
        from database import get_db, save_push_subscription
        self.push = push
        with get_db() as conn:
            conn.execute('DELETE FROM push_subscriptions')
            conn.commit()
        self.p256dh, self.auth = _receiver_keys()
        save_push_subscription('alice', ENDPOINT, self.p256dh, self.auth)

        self.sent = []
        self._real = (push.webpush, push._executor)
        push.webpush = lambda **kwargs: self.sent.append(kwargs['data'])

        class _Inline:
            def submit(self, fn, *args):
                fn(*args)

        push._executor = _Inline()

        class _Socket:
            def emit(self, *args, **kwargs):
                pass

        self.job_manager = job_manager
        self.jm = job_manager.JobManager(_Socket())

    def tearDown(self):
        self.push.webpush, self.push._executor = self._real

    def _job(self):
        from database import create_job
        return create_job('https://example.com/v', user_id='alice')

    def _check(self, data: str, job_id: str) -> dict:
        from pywebpush import WebPusher

        size = len(data.encode('utf-8'))
        self.assertLessEqual(size, 2048)
        payload = json.loads(data)
        self.assertEqual(set(payload), {'title', 'body', 'url', 'tag'})
        self.assertEqual(payload['url'], f'/jobs/{job_id}')
        self.assertEqual(payload['tag'], f'job-{job_id}')

        body = payload['body']
        self.assertTrue(body.endswith('…'))
        before = body[-2]
        self.assertFalse(unicodedata.combining(before), repr(before))
        self.assertNotIn(before, TRAILING_JUNK)

        sub = {'endpoint': ENDPOINT, 'keys': {'p256dh': self.p256dh, 'auth': self.auth}}
        ciphertext = WebPusher(sub).encode(data.encode('utf-8'), 'aes128gcm')['body']
        self.assertLessEqual(len(ciphertext), 2151)
        envelope = json.dumps({
            'aps': {'alert': {'loc-key': 'PUSH_PLACEHOLDER'}, 'mutable-content': 1},
            'p': _b64url(ciphertext),
        }, separators=(',', ':'))
        self.assertLessEqual(len(envelope.encode('utf-8')), 4096)
        return payload

    def test_completion_with_a_long_pointed_hebrew_name(self):
        job_id = self._job()
        self.jm.complete_job(job_id, {'name': HEBREW_WITH_NIQQUD}, None, 'mealie')

        payload = self._check(self.sent[-1], job_id)
        self.assertEqual(payload['title'], 'Recipe saved')
        self.assertTrue(payload['body'].startswith('בְּרֵאשִׁית'))

    def test_completion_in_hebrew_with_a_long_pointed_name(self):
        from database import save_push_subscription
        save_push_subscription('alice', ENDPOINT, self.p256dh, self.auth, 'he')
        job_id = self._job()
        self.jm.complete_job(job_id, {'name': HEBREW_WITH_NIQQUD}, None, 'Library')

        payload = self._check(self.sent[-1], job_id)
        self.assertEqual(payload['title'], 'המתכון נשמר')

    def test_failure_with_a_long_hebrew_error(self):
        job_id = self._job()
        self.jm.fail_job(job_id, ('התמלול נכשל אחרי זמן רב מדי ' * 300)[:5000])

        payload = self._check(self.sent[-1], job_id)
        self.assertEqual(payload['title'], 'Recipe failed')

    def test_approval_with_emoji_sequences_quotes_and_backslashes(self):
        job_id = self._job()
        self.jm.transition(job_id, self.job_manager.RUNNING)
        self.jm.open_approval(job_id, {'name': EMOJI_AND_QUOTES}, None, [], 'mealie')

        payload = self._check(self.sent[-1], job_id)
        self.assertEqual(payload['title'], 'Recipe needs your approval')
        self.assertIn('"שקשוקה" \\', payload['body'])

    def test_byte_budget_trims_inside_the_character_caps(self):
        # Every field within its character cap, but 4-byte characters, a long
        # link and a non-ASCII tag put the total near 2.7 KB.
        url = '/jobs/' + 'a' * 500
        tag = '🍲' * 128
        data = self.push._fit_payload({
            'title': '🍳' * 120, 'body': 'שָׁ🥘' * 100, 'url': url, 'tag': tag,
        })

        payload = json.loads(data)
        self.assertLessEqual(len(data.encode('utf-8')), 2048)
        self.assertGreater(len(data.encode('utf-8')), 2000)
        self.assertEqual((payload['url'], payload['tag']), (url, tag))
        self.assertEqual(payload['title'], '🍳' * 120)
        self.assertLess(len(payload['body']), 300)
        self.assertTrue(payload['body'].endswith('…'))
        self.assertFalse(unicodedata.combining(payload['body'][-2]))

    def test_malformed_links_and_tags_fall_back(self):
        for url in ('https://evil.example/', '//evil.example/x', '/\\evil', '/מתכון', '/' + 'a' * 600):
            with self.subTest(url=url):
                payload = json.loads(self.push._fit_payload({'title': 't', 'body': 'b', 'url': url}))
                self.assertEqual(payload['url'], '/')
        payload = json.loads(self.push._fit_payload({'title': 't', 'body': 'b', 'tag': 'x' * 129}))
        self.assertEqual(payload['tag'], 'pick-a-recipe')

    def test_a_lone_surrogate_in_the_name_does_not_fail_the_job(self):
        from database import get_job
        job_id = self._job()
        self.jm.transition(job_id, self.job_manager.RUNNING)
        name = json.loads('"Shakshuka \\ud83c"')
        self.jm.open_approval(job_id, {'name': name}, None, [], 'mealie')

        self.assertEqual(get_job(job_id)['status'], self.job_manager.AWAITING_APPROVAL)
        payload = json.loads(self.sent[-1])
        self.assertIn('Shakshuka', payload['body'])
        self.sent[-1].encode('utf-8')

    def test_a_payload_that_cannot_be_built_is_dropped_quietly(self):
        real = self.push._fit_payload
        self.push._fit_payload = lambda payload: 1 / 0
        try:
            with self.assertLogs('push', 'ERROR'):
                self.push.notify_user('alice', title='t', body='b')
        finally:
            self.push._fit_payload = real
        self.assertEqual(self.sent, [])

    def test_control_characters_in_links_and_tags_fall_back(self):
        for url in ('/\t/evil.example', '/\n/evil.example', '/' + '\x01' * 511, '/a\x7f'):
            with self.subTest(url=url):
                payload = json.loads(self.push._fit_payload({'title': 't', 'body': 'b', 'url': url}))
                self.assertEqual(payload['url'], '/')
        for tag in ('\x01' * 128, 'job-\ud83c', 'a\tb'):
            with self.subTest(tag=tag):
                data = self.push._fit_payload({'title': 't', 'body': 'b', 'tag': tag})
                self.assertEqual(json.loads(data)['tag'], 'pick-a-recipe')

    def test_titles_stop_at_120_characters(self):
        payload = json.loads(self.push._fit_payload({'title': 'x' * 500, 'body': 'b'}))
        self.assertEqual(len(payload['title']), 120)
        self.assertTrue(payload['title'].endswith('…'))

    def test_the_cut_never_ends_on_a_joiner_selector_or_bidi_mark(self):
        for junk in TRAILING_JUNK | {' ', '\u05b0'}:
            # 298 letters, then the junk at the 299th code point where the
            # 300-character cap cuts.
            body = 'א' * 298 + junk + 'ב' * 50
            with self.subTest(junk=hex(ord(junk))):
                payload = json.loads(self.push._fit_payload({'title': 't', 'body': body}))
                self.assertTrue(payload['body'].endswith('…'))
                self.assertNotIn(payload['body'][-2], TRAILING_JUNK | {' ', '\u05b0'})

    def test_serialization_is_compact_utf8(self):
        data = self.push._fit_payload({'title': 'שלום', 'body': 'b', 'url': '/', 'tag': 't'})
        self.assertEqual(data, '{"title":"שלום","body":"b","url":"/","tag":"t"}')


if __name__ == '__main__':
    unittest.main()
