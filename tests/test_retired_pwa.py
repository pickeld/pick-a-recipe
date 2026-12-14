"""The site is not a PWA any more: no manifest, and /sw.js only removes an old worker.

A browser that installed an earlier version keeps a worker registered at
/sw.js with the old app shell precached. It re-checks that URL, so the
URL must answer with a worker that clears the caches and unregisters itself.
Forked interpreter, as in test_privacy_page.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

_SCRIPT = """
    import os, tempfile
    import app as app_module
    from app import app
    app.config['TESTING'] = True
    client = app.test_client()

    # A build that still carries the old files must not change the answer.
    dist = tempfile.mkdtemp()
    for name, text in {'index.html': '<div id="root">spa-shell</div>',
                       'sw.js': '// old precaching worker',
                       'manifest.webmanifest': '{}'}.items():
        with open(os.path.join(dist, name), 'w') as handle:
            handle.write(text)
    app_module.FRONTEND_DIST = dist

    sw = client.get('/sw.js')
    manifest = client.get('/manifest.json')
    emit(sw={'status': sw.status_code, 'body': sw.get_data(as_text=True),
             'type': sw.headers.get('Content-Type'), 'cache': sw.headers.get('Cache-Control'),
             'allowed': sw.headers.get('Service-Worker-Allowed')},
         manifest_type=manifest.headers.get('Content-Type'),
         manifest_body=manifest.get_data(as_text=True))
"""


class RetiredPwaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _result(_run(_SCRIPT))

    def test_sw_removes_itself_and_its_caches(self):
        sw = self.out['sw']
        self.assertEqual(sw['status'], 200)
        self.assertNotIn('old precaching worker', sw['body'])
        self.assertIn('caches.delete', sw['body'])
        self.assertIn('unregister()', sw['body'])
        # A worker that handled fetches would keep serving the old shell.
        self.assertNotIn("'fetch'", sw['body'])
        self.assertIn('javascript', sw['type'])
        self.assertIn('no-store', sw['cache'])
        self.assertEqual(sw['allowed'], '/')

    def test_no_manifest(self):
        # Whatever the catch-all answers, it is not a web app manifest.
        self.assertNotIn('manifest', self.out['manifest_type'])
        self.assertNotIn('{}', self.out['manifest_body'])


if __name__ == '__main__':
    unittest.main()
