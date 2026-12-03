"""GET /account-deletion: the public page Google Play links to.

Forked interpreters, as in test_account_deletion: AUTH_MODE is fixed when
`app` is imported. A fresh DATA_DIR in local mode has no account, so the
server is still before first-run setup.
"""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import account_deletion_page  # noqa: E402
from app_harness import result as _result, run as _run  # noqa: E402

OIDC = dict(AUTH_MODE='oidc', OIDC_ISSUER_URL='https://idp.example.test',
            OIDC_CLIENT_ID='cid', OIDC_CLIENT_SECRET='secret')

_SCRIPT = """
    import account_deletion_page
    import app as app_module
    from app import app
    app.config['TESTING'] = True
    client = app.test_client()

    def fetch(query='', **headers):
        resp = client.get('/account-deletion' + query, headers=headers)
        return {
            'status': resp.status_code,
            'body': resp.get_data(as_text=True),
            'type': resp.headers.get('Content-Type'),
            'vary': resp.headers.get('Vary'),
            'cache': resp.headers.get('Cache-Control'),
            'csp': resp.headers.get('Content-Security-Policy'),
            'nosniff': resp.headers.get('X-Content-Type-Options'),
            'language': resp.headers.get('Content-Language'),
            'cookie': resp.headers.get('Set-Cookie'),
            'location': resp.headers.get('Location'),
        }

    pages = {
        'plain': fetch(),
        'he': fetch(**{'Accept-Language': 'he-IL,he;q=0.9,en;q=0.8'}),
        'iw': fetch(**{'Accept-Language': 'iw'}),
        'fr_then_he': fetch(**{'Accept-Language': 'fr-FR, he;q=0.5'}),
        'en_over_he': fetch(**{'Accept-Language': 'en-US, he;q=0.5'}),
        'force_en': fetch('?lang=en', **{'Accept-Language': 'he'}),
        'force_he': fetch('?lang=he', **{'Accept-Language': 'en'}),
        'bad_lang': fetch('?lang=%3Cscript%3E', **{'Accept-Language': 'he'}),
    }

    # A string carrying markup must come out escaped.
    first = account_deletion_page.CONTENT['en']['intro'][0]
    account_deletion_page.CONTENT['en']['intro'][0] = [('<b>"x" & </b>', True)]
    pages['injected'] = fetch('?lang=en')
    account_deletion_page.CONTENT['en']['intro'][0] = first

    # Signed in: the session cookie is re-issued, so the page goes private.
    with client.session_transaction() as sess:
        sess['user'] = 'alice'
        sess.permanent = True
    signed_in = fetch()

    emit(pages=pages,
         signed_in=signed_in,
         setup_required=app_module._setup_required(),
         login_location=client.get('/login').headers.get('Location'))
"""


class AccountDeletionPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local = _result(_run(_SCRIPT))
        cls.pages = cls.local['pages']

    def test_public_before_setup_without_session(self):
        self.assertTrue(self.local['setup_required'])
        # The gate is live, and this page is not behind it.
        self.assertTrue(self.local['login_location'].endswith('/setup'))
        page = self.pages['plain']
        self.assertEqual(page['status'], 200, page['body'][:300])
        self.assertIsNone(page['location'])
        self.assertTrue(page['type'].startswith('text/html'))
        self.assertIn('Delete your Pick-a-Recipe account', page['body'])

    def test_public_under_oidc_too(self):
        got = _result(_run("""
            from app import app
            resp = app.test_client().get('/account-deletion')
            emit(status=resp.status_code, body=resp.get_data(as_text=True))
        """, **OIDC))
        self.assertEqual(got['status'], 200)
        self.assertIn('Delete my account', got['body'])

    def test_english_by_default(self):
        body = self.pages['plain']['body']
        self.assertIn('<html lang="en" dir="ltr">', body)
        self.assertEqual(self.pages['plain']['language'], 'en')

    def test_hebrew_from_accept_language(self):
        for name in ('he', 'iw', 'fr_then_he'):
            with self.subTest(name):
                body = self.pages[name]['body']
                self.assertIn('<html lang="he" dir="rtl">', body)
                self.assertIn('מחיקת החשבון שלך ב-Pick-a-Recipe', body)
                self.assertEqual(self.pages[name]['language'], 'he')
        self.assertIn('lang="en"', self.pages['en_over_he']['body'][:200])

    def test_lang_query_overrides_header(self):
        self.assertIn('<html lang="en" dir="ltr">', self.pages['force_en']['body'])
        self.assertIn('<html lang="he" dir="rtl">', self.pages['force_he']['body'])
        # An unknown value falls back to the header and is not reflected.
        self.assertIn('<html lang="he" dir="rtl">', self.pages['bad_lang']['body'])
        self.assertNotIn('<script', self.pages['bad_lang']['body'].lower())

    def test_toggle_links(self):
        en, he = self.pages['plain']['body'], self.pages['force_he']['body']
        self.assertIn('href="?lang=he"', en)
        self.assertNotIn('href="?lang=en"', en)
        self.assertIn('href="?lang=en"', he)

    def test_vary_and_cache_headers(self):
        for name, page in self.pages.items():
            with self.subTest(name):
                self.assertIn('Accept-Language', page['vary'])
                self.assertEqual(page['cache'], 'public, max-age=300')
                self.assertEqual(page['nosniff'], 'nosniff')
                self.assertIsNone(page['cookie'])
                self.assertNotIn('Cookie', page['vary'])

    def test_signed_in_visitor_is_not_publicly_cached(self):
        page = self.local['signed_in']
        self.assertEqual(page['status'], 200)
        self.assertEqual(page['cache'], 'private, max-age=300')

    def test_escaping(self):
        body = self.pages['injected']['body']
        self.assertIn('<strong>&lt;b&gt;&#34;x&#34; &amp; &lt;/b&gt;</strong>', body)
        self.assertNotIn('<b>', body)

    def test_no_javascript(self):
        for name in ('plain', 'force_he'):
            body = self.pages[name]['body']
            self.assertNotIn('<script', body.lower())
            self.assertNotRegex(body, r'\son[a-z]+=')
            # Every step is in the HTML itself.
            self.assertEqual(len(re.findall(r'<li>', body)), 3)
        self.assertNotIn('script-src', self.pages['plain']['csp'])
        self.assertIn("default-src 'none'", self.pages['plain']['csp'])

    def test_no_placeholders(self):
        for name in ('plain', 'force_he'):
            body = self.pages[name]['body']
            self.assertNotRegex(body, r'&lt;[a-z ]+&gt;')
            self.assertNotIn('<developer name>', body)
            self.assertNotIn('<contact email>', body)


class PickLanguageTests(unittest.TestCase):
    def test_rules(self):
        pick = account_deletion_page.pick_language
        self.assertEqual(pick(None, []), 'en')
        self.assertEqual(pick('', [('he', 1)]), 'he')
        self.assertEqual(pick('HE', [('en', 1)]), 'he')
        self.assertEqual(pick('iw', []), 'he')
        self.assertEqual(pick('de', [('de', 1)]), 'en')
        self.assertEqual(pick(None, [('*', 1)]), 'en')
        self.assertEqual(pick(None, [('he_IL', 1)]), 'he')

    def test_both_languages_have_the_same_shape(self):
        en, he = account_deletion_page.CONTENT['en'], account_deletion_page.CONTENT['he']
        self.assertEqual(set(en), set(he))
        for key in ('intro', 'steps', 'after'):
            self.assertEqual(len(en[key]), len(he[key]), key)


if __name__ == '__main__':
    unittest.main()
