"""GET /privacy: the public privacy policy Google Play links to.

Forked interpreters, as in test_account_deletion_page: a fresh DATA_DIR in
local mode has no account, so the server is still before first-run setup.
"""

import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import privacy_page  # noqa: E402
from app_harness import result as _result, run as _run  # noqa: E402

_SCRIPT = """
    import privacy_page
    import app as app_module
    from app import app
    app.config['TESTING'] = True
    client = app.test_client()

    def fetch(query='', **headers):
        resp = client.get('/privacy' + query, headers=headers)
        return {
            'status': resp.status_code,
            'body': resp.get_data(as_text=True),
            'cache': resp.headers.get('Cache-Control'),
            'csp': resp.headers.get('Content-Security-Policy'),
            'language': resp.headers.get('Content-Language'),
            'cookie': resp.headers.get('Set-Cookie'),
            'location': resp.headers.get('Location'),
        }

    pages = {
        'plain': fetch(),
        'he': fetch(**{'Accept-Language': 'he-IL,he;q=0.9'}),
        'force_en': fetch('?lang=en', **{'Accept-Language': 'he'}),
    }
    first = privacy_page.CONTENT['en']['sections'][0][1][0]
    privacy_page.CONTENT['en']['sections'][0][1][0] = ('p', [('<b>"x"</b>', True, 'javascript:"x"')])
    pages['injected'] = fetch('?lang=en')
    privacy_page.CONTENT['en']['sections'][0][1][0] = first
    deletion = client.get('/account-deletion')

    emit(pages=pages, setup_required=app_module._setup_required(),
         deletion_status=deletion.status_code,
         deletion_body=deletion.get_data(as_text=True))
"""


class PrivacyPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local = _result(_run(_SCRIPT))
        cls.pages = cls.local['pages']

    def test_public_before_setup(self):
        self.assertTrue(self.local['setup_required'])
        page = self.pages['plain']
        self.assertEqual(page['status'], 200, page['body'][:300])
        self.assertIsNone(page['location'])
        self.assertIsNone(page['cookie'])
        self.assertEqual(page['cache'], 'public, max-age=300')
        self.assertIn("default-src 'none'", page['csp'])
        self.assertIn('Privacy Policy', page['body'])
        self.assertNotIn('<script', page['body'].lower())

    def test_languages(self):
        self.assertIn('<html lang="en" dir="ltr">', self.pages['plain']['body'])
        self.assertIn('<html lang="he" dir="rtl">', self.pages['he']['body'])
        self.assertIn('מדיניות פרטיות', self.pages['he']['body'])
        self.assertEqual(self.pages['he']['language'], 'he')
        self.assertIn('<html lang="en" dir="ltr">', self.pages['force_en']['body'])

    def test_links_to_deletion_page(self):
        self.assertIn('href="/account-deletion"', self.pages['plain']['body'])
        self.assertIn('href="/account-deletion?lang=he"', self.pages['he']['body'])

    def test_escaping(self):
        body = self.pages['injected']['body']
        self.assertNotIn('<b>"x"</b>', body)
        self.assertIn('&lt;b&gt;&#34;x&#34;&lt;/b&gt;', body)
        # An href is escaped as an attribute, never left to close the quote.
        self.assertNotIn('href="javascript:"x""', body)

    def test_deletion_page_unchanged_by_shared_helper(self):
        self.assertEqual(self.local['deletion_status'], 200)
        self.assertIn('Delete your Pick-a-Recipe account', self.local['deletion_body'])
        self.assertIn('color-scheme: light dark', self.local['deletion_body'])

    def test_locales_have_the_same_shape(self):
        en, he = privacy_page.CONTENT['en'], privacy_page.CONTENT['he']
        self.assertEqual(set(en), set(he))
        self.assertEqual(len(en['sections']), len(he['sections']))
        for (_, eb), (_, hb) in zip(en['sections'], he['sections']):
            self.assertEqual([k for k, _ in eb], [k for k, _ in hb])
            for (kind, e), (_, h) in zip(eb, hb):
                if kind == 'ul':
                    self.assertEqual(len(e), len(h))

    def test_import_sends_tag_names_to_the_ai_provider(self):
        for lang, phrase in (('en', 'names of the tags in your library'), ('he', 'שמות התגיות שבספרייה')):
            self.assertIn(phrase, repr(privacy_page.CONTENT[lang]))

    def test_no_push_claims_while_push_is_deferred(self):
        # The MVP ships without push; the policy must not describe a relay.
        for lang in ('en', 'he'):
            text = repr(privacy_page.CONTENT[lang])
            self.assertNotRegex(text, re.compile('relay|Firebase|ממסר', re.I))


if __name__ == '__main__':
    unittest.main()
