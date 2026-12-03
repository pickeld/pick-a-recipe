"""Links from shared text (P2-5): url_safety.extract_shared_url, POST /api/jobs and /share.

Native share sheets hand the app a caption with the link in it, or a title
and a text. The server picks the link the same way for every client.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402
from url_safety import (  # noqa: E402
    UnsafeURLError,
    assert_public_http_url,
    extract_shared_url,
)


class ExtractSharedUrlTests(unittest.TestCase):
    def test_bare_link(self):
        self.assertEqual(extract_shared_url('https://example.com/r/1'), 'https://example.com/r/1')

    def test_link_inside_a_caption(self):
        text = 'Check out this recipe! https://www.tiktok.com/@chef/video/123?lang=en so good'
        self.assertEqual(extract_shared_url(text), 'https://www.tiktok.com/@chef/video/123?lang=en')

    def test_first_of_several_links(self):
        text = 'https://a.example/one and https://b.example/two'
        self.assertEqual(extract_shared_url(text), 'https://a.example/one')

    def test_earlier_text_wins_over_later(self):
        self.assertEqual(
            extract_shared_url('Pasta night https://text.example/p', 'https://title.example/t'),
            'https://text.example/p',
        )

    def test_falls_through_to_a_later_text(self):
        self.assertEqual(
            extract_shared_url('no link here', None, 'Title https://title.example/t'),
            'https://title.example/t',
        )

    def test_no_link(self):
        self.assertIsNone(extract_shared_url('just words', '', None))
        self.assertIsNone(extract_shared_url())

    def test_trailing_punctuation_is_dropped(self):
        self.assertEqual(extract_shared_url('See https://example.com/r.'), 'https://example.com/r')
        self.assertEqual(extract_shared_url('(https://example.com/r)'), 'https://example.com/r')
        self.assertEqual(extract_shared_url('"https://example.com/r"'), 'https://example.com/r')

    def test_balanced_brackets_stay(self):
        url = 'https://en.wikipedia.org/wiki/Curry_(dish)'
        self.assertEqual(extract_shared_url(f'Read {url}.'), url)

    def test_scheme_is_case_insensitive(self):
        self.assertEqual(extract_shared_url('HTTPS://Example.com/R'), 'HTTPS://Example.com/R')

    def test_unacceptable_links_are_skipped(self):
        text = ('http://localhost/admin http://10.0.0.1/x https://u:p@example.com/x '
                'https://example.com:8443/x https://good.example/ok')
        self.assertEqual(extract_shared_url(text), 'https://good.example/ok')

    def test_other_schemes_are_ignored(self):
        self.assertIsNone(extract_shared_url('ftp://example.com/x javascript:alert(1)'))

    def test_only_the_first_8_kib_is_scanned(self):
        self.assertIsNone(extract_shared_url('x' * 8192 + ' https://late.example/r'))
        self.assertEqual(
            extract_shared_url('x' * 100 + ' https://early.example/r ' + 'y' * 100_000),
            'https://early.example/r',
        )

    def test_over_long_link_is_skipped(self):
        long_link = 'https://example.com/' + 'a' * 2100
        self.assertIsNone(extract_shared_url(long_link))
        self.assertEqual(
            extract_shared_url(long_link + ' https://short.example/r'),
            'https://short.example/r',
        )

    def test_non_strings_are_ignored(self):
        self.assertEqual(extract_shared_url(None, 5, 'https://example.com/r'), 'https://example.com/r')

    def test_full_check_still_applies_dns(self):
        # Extraction never resolves names: the fetch-time check is unchanged.
        with self.assertRaises(UnsafeURLError):
            assert_public_http_url('http://127.0.0.1/')


_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}


class CreateJobFromSharedTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent("""
            import io, json
            import database, mobile_auth, passwords
            import app as app_module
            from app import app

            app.config['TESTING'] = True
            database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
            user = database.get_user('admin')
            pair = mobile_auth.start_family('admin', user_id=user['id'])
            headers = {'Authorization': 'Bearer ' + pair['access_token']}
            starts = []
            app_module.get_job_manager().start_job = lambda job_id, *a, **k: starts.append(job_id)
            client = app.test_client()

            def post(body, **kw):
                before = len(starts)
                r = client.post('/api/jobs', headers=headers, json=body, **kw)
                body = r.get_json()
                row = database.get_job(body['job_id']) if r.status_code == 200 else None
                return {'status': r.status_code, 'body': body,
                        'started': len(starts) - before,
                        'stored': row['url'] if row else None}

            out = {
                'url': post({'url': 'https://example.com/plain'}),
                'url_caption': post({'url': 'Try this https://example.com/c ok'}),
                'text': post({'text': 'Look! https://example.com/t.'}),
                'title_text': post({'title': 'Soup https://title.example/s', 'text': 'no link'}),
                'no_link': post({'text': 'nothing to see'}),
                'empty': post({}),
                'not_string': post({'text': ['https://example.com/x']}),
                'not_json': post(None, data='https://example.com/x', content_type='text/plain'),
                'anon': client.post('/api/jobs', json={'text': 'https://example.com/a'}).status_code,
                'charset': post(None, data=json.dumps({'url': 'https://example.com/cs'}),
                                content_type='application/json; charset=utf-8'),
                'text_at_limit': post({'text': 'https://example.com/edge ' + 'x' * (16 * 1024 - 25)}),
                'title_at_limit': post({'title': 'https://example.com/t ' + 'y' * (1024 - 22)}),
                'body_too_large': post({'url': 'https://example.com/big', 'pad': 'z' * (64 * 1024)}),
                'text_too_long': post({'text': 'https://example.com/long ' + 'x' * (16 * 1024)}),
                'title_too_long': post({'title': 'https://example.com/long ' + 'y' * 1024}),
                'url_too_long': post({'url': 'https://example.com/' + 'u' * (16 * 1024)}),
                'chunked_too_large': post(None, input_stream=io.BytesIO(
                    json.dumps({'url': 'https://example.com/chunk', 'pad': 'z' * (64 * 1024)}).encode()),
                    content_type='application/json',
                    environ_overrides={'wsgi.input_terminated': True}),
                'batch': client.post('/api/jobs/batch', headers=headers,
                                     json={'urls': ['https://example.com/b1', 'https://example.com/b2']}).status_code,
            }
            emit(**out)
        """), **_ENV))

    def test_plain_url_unchanged(self):
        r = self.res['url']
        self.assertEqual((r['status'], r['stored'], r['started']), (200, 'https://example.com/plain', 1))

    def test_caption_in_url_field(self):
        self.assertEqual(self.res['url_caption']['stored'], 'https://example.com/c')

    def test_text_field(self):
        r = self.res['text']
        self.assertEqual((r['status'], r['body']['url'], r['stored']), (200, 'https://example.com/t', 'https://example.com/t'))

    def test_title_when_text_has_no_link(self):
        self.assertEqual(self.res['title_text']['stored'], 'https://title.example/s')

    def test_no_link_is_400_and_starts_nothing(self):
        r = self.res['no_link']
        self.assertEqual((r['status'], r['body'], r['started']), (400, {'error': 'No link found in the shared text'}, 0))

    def test_missing_fields(self):
        for key in ('empty', 'not_json'):
            self.assertEqual((self.res[key]['status'], self.res[key]['body']), (400, {'error': 'URL is required'}), key)

    def test_non_string_field(self):
        self.assertEqual(self.res['not_string']['status'], 400)
        self.assertEqual(self.res['not_string']['started'], 0)

    def test_signed_out_is_401(self):
        self.assertEqual(self.res['anon'], 401)

    def test_existing_callers_unaffected(self):
        r = self.res['charset']
        self.assertEqual((r['status'], r['stored']), (200, 'https://example.com/cs'))
        self.assertEqual(self.res['batch'], 200)

    def test_fields_at_their_limits_are_accepted(self):
        self.assertEqual(self.res['text_at_limit']['stored'], 'https://example.com/edge')
        self.assertEqual(self.res['title_at_limit']['stored'], 'https://example.com/t')

    def test_oversized_requests_are_413_and_start_nothing(self):
        for key in ('body_too_large', 'text_too_long', 'title_too_long', 'url_too_long', 'chunked_too_large'):
            r = self.res[key]
            self.assertEqual((r['status'], r['started'], r['stored']), (413, 0, None), key)


class ShareRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent("""
            from app import app
            app.config['TESTING'] = True

            def shared(form):
                client = app.test_client()
                client.post('/share', data=form)
                with client.session_transaction() as s:
                    return s.get('shared_url')

            emit(
                caption=shared({'text': 'Yum https://example.com/r!'}),
                url_first=shared({'url': 'https://u.example/x', 'text': 'https://t.example/y'}),
                title=shared({'title': 'T https://title.example/z'}),
                words=shared({'text': 'no link'}),
            )
        """), **_ENV))

    def test_link_from_caption(self):
        self.assertEqual(self.res['caption'], 'https://example.com/r')

    def test_url_field_first(self):
        self.assertEqual(self.res['url_first'], 'https://u.example/x')

    def test_title_link(self):
        self.assertEqual(self.res['title'], 'https://title.example/z')

    def test_text_without_link_still_prefills(self):
        self.assertEqual(self.res['words'], 'no link')


if __name__ == '__main__':
    unittest.main()
