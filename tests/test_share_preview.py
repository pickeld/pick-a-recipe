"""Link previews for /s/<token>: Open Graph tags in the HTML, escaped, scoped to the share."""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

_SCRIPT = """
    import io, os, re, tempfile
    from PIL import Image
    import database, passwords
    from app import app
    app.config['TESTING'] = True
    dist = tempfile.mkdtemp()
    with open(os.path.join(dist, 'index.html'), 'w', encoding='utf-8') as fh:
        fh.write('<!doctype html><html><head><meta charset="UTF-8" /><title>Pick-a-Recipe</title></head>'
                 '<body><div id="root"></div></body></html>')
    app.config['FRONTEND_DIST'] = dist

    database.claim_first_local_admin('boss', passwords.hash_password('a properly long passphrase'))
    client = app.test_client()
    assert client.post('/auth/local/login', json={'username': 'boss',
                       'password': 'a properly long passphrase'}).status_code == 200
    anon = app.test_client()

    def recipe(name, description):
        rid = client.post('/api/kitchen/recipes', json={
            'name': name, 'description': description,
            'ingredients': ['2 eggs', '1 cup flour'], 'steps': ['Mix.'],
        }).get_json()['id']
        buf = io.BytesIO()
        Image.new('RGB', (40, 30), 'red').save(buf, format='PNG')
        buf.seek(0)
        resp = client.post(f'/api/kitchen/recipes/{rid}/images', data={'image': (buf, 'x.png')},
                           content_type='multipart/form-data')
        assert resp.status_code in (200, 201), resp.data
        return rid, resp.get_json()['id']

    rid, image_id = recipe('Pancakes <script>alert(1)</script> & "co"', 'Fluffy & quick')
    other, other_image = recipe('Private', 'Not shared')
    token = client.post(f'/api/kitchen/recipes/{rid}/share').get_json()['token']

    page = anon.get('/s/' + token, headers={'User-Agent': 'WhatsApp/2.23'})
    html = page.get_data(as_text=True)
    meta = dict(re.findall(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"', html))
    out = {
        'status': page.status_code,
        'type': page.headers.get('Content-Type'),
        'cache': page.headers.get('Cache-Control'),
        'referrer': page.headers.get('Referrer-Policy'),
        'meta': meta,
        'raw_script': '<script>alert' in html,
        'titles': html.count('<title>'),
        'root': '<div id="root"></div>' in html,
        'token': token,
        'image_id': image_id,
        'other_image_id': other_image,
    }
    image_path = meta['og:image'].split('://', 1)[1].split('/', 1)[1]
    out['image_status'] = anon.get('/' + image_path).status_code
    out['other_image_status'] = anon.get(f'/api/public/share/{token}/images/{other_image}').status_code

    unknown = anon.get('/s/' + 'x' * 43).get_data(as_text=True)
    out['unknown_meta'] = dict(re.findall(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"', unknown))
    client.delete(f'/api/kitchen/recipes/{rid}/share')
    revoked = anon.get('/s/' + token).get_data(as_text=True)
    out['revoked_meta'] = dict(re.findall(r'<meta (?:property|name)="([^"]+)" content="([^"]*)"', revoked))
    out['revoked_has_name'] = 'Pancakes' in revoked
    out['bad_token'] = anon.get('/s/%22%3E%3Cscript%3E').get_data(as_text=True).count('<script>')
    emit(**out)
"""


class TestSharePreview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false',
                               PUBLIC_URL='https://recipes.example'))

    def test_serves_the_shell_with_preview_tags(self):
        r = self.res
        self.assertEqual(r['status'], 200)
        self.assertTrue(r['type'].startswith('text/html'))
        self.assertTrue(r['root'])
        self.assertEqual(r['titles'], 1)
        meta = r['meta']
        self.assertEqual(meta['og:title'], 'Pancakes &lt;script&gt;alert(1)&lt;/script&gt; &amp; &#34;co&#34;')
        self.assertEqual(meta['og:description'], 'Fluffy &amp; quick')
        self.assertEqual(meta['og:url'], f"https://recipes.example/s/{r['token']}")
        self.assertEqual(meta['og:image'], f"https://recipes.example/api/public/share/{r['token']}/images/{r['image_id']}")
        self.assertEqual(meta['twitter:card'], 'summary_large_image')
        self.assertEqual(meta['robots'], 'noindex')

    def test_everything_is_escaped(self):
        self.assertFalse(self.res['raw_script'])
        self.assertEqual(self.res['bad_token'], 0)

    def test_link_survives_revocation_and_caching_rules(self):
        self.assertEqual(self.res['cache'], 'no-store')
        self.assertEqual(self.res['referrer'], 'no-referrer')

    def test_image_is_public_for_this_share_only(self):
        self.assertEqual(self.res['image_status'], 200)
        self.assertEqual(self.res['other_image_status'], 404)

    def test_unknown_and_revoked_tokens_get_generic_tags(self):
        for key in ('unknown_meta', 'revoked_meta'):
            meta = self.res[key]
            self.assertEqual(meta['og:title'], 'Pick-a-Recipe')
            self.assertEqual(meta['og:url'], 'https://recipes.example/')
            self.assertNotIn('og:image', meta)
            self.assertEqual(meta['twitter:card'], 'summary')
        self.assertFalse(self.res['revoked_has_name'])
