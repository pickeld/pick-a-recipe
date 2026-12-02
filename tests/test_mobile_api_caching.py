"""What the native apps rely on: Bearer job retry, and cache headers a WebView can live with.

The iOS and Android apps call the API with `Authorization: Bearer <jwt>` and no
cookie, and will load the SPA in WebViews that have no service worker, so the
HTTP cache headers are all that keeps them on the current build.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

PASSWORD = 'a properly long passphrase'
IMMUTABLE = 'public, max-age=31536000, immutable'
IMAGE_POLICY = 'private, max-age=86400, immutable'

_SCRIPT = f"""
    import contextlib, io, os, tempfile, traceback
    import database, mobile_auth, passwords
    import app as app_module
    from app import app
    from job_manager import get_job_manager
    from PIL import Image

    app.config['TESTING'] = True
    started = []
    get_job_manager().start_job = lambda job_id, *a, **k: started.append(job_id)

    def bearer(username):
        pair = mobile_auth.start_family(username, user_id=database.get_user(username)['id'])
        return {{'Authorization': 'Bearer ' + pair['access_token']}}

    def sign_in(username):
        client = app.test_client()
        resp = client.post('/auth/local/login', json={{'username': username, 'password': {PASSWORD!r}}})
        assert resp.status_code == 200, resp.data
        return client

    def page(resp):
        return {{'status': resp.status_code, 'cc': resp.headers.get('Cache-Control'),
                 'spa': b'spa-shell' in resp.data, 'empty': resp.data == b''}}

    root = tempfile.mkdtemp()
    dist = os.path.join(root, 'dist')
    os.makedirs(os.path.join(dist, 'assets'))
    for name, text in {{
        'index.html': '<!doctype html><div id="root">spa-shell</div>',
        'assets/index-Ab12Cd34.js': 'console.log("bundle")',
        'assets/logo.svg': '<svg xmlns="http://www.w3.org/2000/svg"/>',
        'push-sw.js': '// push listeners',
        'manifest.webmanifest': '{{}}',
        'workbox-abeb32eb.js': '// hashed-looking, but outside assets/',
    }}.items():
        with open(os.path.join(dist, name), 'w') as handle:
            handle.write(text)
    with open(os.path.join(root, 'secret.txt'), 'w') as handle:
        handle.write('outside-dist')
    app_module.FRONTEND_DIST = dist

    out = {{}}
    errors = {{}}

    @contextlib.contextmanager
    def section(name):
        # One failing section must not hide the results of the others.
        try:
            yield
        except Exception:
            errors[name] = traceback.format_exc()

    anon = app.test_client()

    # First run: no account yet, so /setup serves the shell.
    out['setup'] = [page(anon.get('/setup')), page(anon.head('/setup'))]
    # HEAD used to fall through to the POST branch and create the first admin.
    sneaky = anon.open('/setup', method='HEAD', data={{
        'username': 'mallory', 'password': {PASSWORD!r}, 'confirm_password': {PASSWORD!r},
    }})
    out['setup_head_body'] = [sneaky.status_code, database.get_user('mallory') is None]

    database.claim_first_local_admin('alice', passwords.hash_password({PASSWORD!r}))
    database.create_local_user('bob', passwords.hash_password({PASSWORD!r}), is_admin=False)
    alice = sign_in('alice')
    app_client = app.test_client()
    bob = bearer('bob')

    # ----- Jobs over Bearer -----
    with section('jobs'):
        def job_call(resp):
            return {{'status': resp.status_code, 'cookie': 'Set-Cookie' in resp.headers,
                     'body': resp.get_json()}}

        created = job_call(app_client.post('/api/jobs', json={{'url': 'https://example.com/v/1'}}, headers=bob))
        created['owner'] = database.get_job(created['body']['job_id'])['user_id']
        out['create'] = created

        by_url = job_call(app_client.post('/api/jobs/retry', json={{'url': 'https://example.com/v/2'}}, headers=bob))
        by_url['owner'] = database.get_job(by_url['body']['job_id'])['user_id']
        out['retry_url'] = by_url

        hid = database.create_history_entry(
            created['body']['job_id'], 'https://example.com/v/3', None, None, None, None, None,
            'failed', 'boom', user_id='bob',
        )
        by_id = job_call(app_client.post('/api/jobs/retry', json={{'history_id': hid}}, headers=bob))
        job = database.get_job(by_id['body']['job_id'])
        by_id.update(owner=job['user_id'], priority=job['queue_priority'],
                     retry_from=job['retry_from_history_id'], hid=hid)
        out['retry_id'] = by_id

        alice_job = alice.post('/api/jobs', json={{'url': 'https://example.com/v/alice'}}).get_json()['job_id']
        listed = app_client.get('/api/jobs', headers=bob).get_json()['jobs']
        out['listed'] = {{'ids': sorted(j['id'] for j in listed), 'alice_job': alice_job,
                          'bob_jobs': sorted([created['body']['job_id'], by_url['body']['job_id'],
                                              by_id['body']['job_id']])}}
        out['queue'] = app_client.get('/api/jobs/queue', headers=bob).status_code
        out['anon_jobs'] = [
            [r.status_code, r.is_json] for r in (
                anon.post('/api/jobs', json={{'url': 'https://example.com/x'}}),
                anon.post('/api/jobs/retry', json={{'url': 'https://example.com/x'}}),
                anon.get('/api/jobs'),
                anon.get('/api/jobs/queue'),
            )
        ]
        mixed = alice.post('/api/jobs/retry', json={{'url': 'https://example.com/v/4'}}, headers=bob)
        out['cookie_wins'] = database.get_job(mixed.get_json()['job_id'])['user_id']
        out['workers_started'] = len(started)

    # ----- Recipe images -----
    with section('images'):
        jpeg = io.BytesIO()
        Image.new('RGB', (8, 8), (200, 80, 40)).save(jpeg, 'JPEG')
        rid = app_client.post('/api/kitchen/recipes', headers=bob, json={{
            'name': 'Toast', 'ingredients': ['1 slice bread'], 'steps': ['Toast it.'],
        }}).get_json()['id']
        upload = app_client.post(f'/api/kitchen/recipes/{{rid}}/images', headers=bob,
                                 data={{'image': (io.BytesIO(jpeg.getvalue()), 'toast.jpg')}},
                                 content_type='multipart/form-data')
        out['upload'] = upload.status_code
        url = upload.get_json()['url']

        def image(resp):
            return {{'status': resp.status_code, 'cc': resp.headers.get('Cache-Control'),
                     'etag': resp.headers.get('ETag'), 'expires': resp.headers.get('Expires'),
                     'nosniff': resp.headers.get('X-Content-Type-Options')}}

        got = app_client.get(url, headers=bob)
        etag = got.headers.get('ETag')
        out['image_get'] = image(got)
        out['image_head'] = image(app_client.head(url, headers=bob))
        out['image_304'] = image(app_client.get(url, headers={{**bob, 'If-None-Match': etag}}))
        out['image_anon'] = image(anon.get(url, headers={{'If-None-Match': etag}}))
        out['image_missing'] = image(app_client.get('/api/kitchen/images/no-such-id', headers=bob))

    # ----- SPA shell -----
    with section('shell'):
        shell = {{}}
        for path in ('/', '/jobs/some-job', '/tasks', '/settings', '/library/abc', '/index.html'):
            shell[path] = [page(alice.get(path)), page(alice.head(path))]
        shell['/login'] = [page(anon.get('/login')), page(anon.head('/login'))]
        out['shell'] = shell
        first = alice.get('/')
        out['shell_304'] = page(alice.get('/', headers={{'If-None-Match': first.headers['ETag']}}))
        anon_root = anon.get('/')
        out['anon_root'] = [anon_root.status_code, anon_root.headers.get('Location')]

    # ----- Build files -----
    with section('build'):
        hashed = '/assets/index-Ab12Cd34.js'
        hashed_get = alice.get(hashed)
        out['hashed'] = [page(hashed_get), page(alice.head(hashed)),
                         page(alice.get(hashed, headers={{'If-None-Match': hashed_get.headers['ETag']}}))]
        out['unhashed'] = {{p: page(anon.get(p)) for p in
                            ('/assets/logo.svg', '/push-sw.js', '/manifest.webmanifest',
                             '/assets/../index.html', '/workbox-abeb32eb.js')}}
        escapes = [alice.get(p) for p in
                   ('/../secret.txt', '/%2e%2e/secret.txt', '/assets/../../secret.txt')]
        out['escape_leaked'] = any(b'outside-dist' in r.data for r in escapes)
        missing_api = alice.get('/api/no-such-route')
        out['missing_api'] = [missing_api.status_code, missing_api.get_json()]
        gone = '/assets/index-Zz98Yx76.js'
        out['missing_asset'] = {{
            'GET ' + gone: page(alice.get(gone)),
            'HEAD ' + gone: page(alice.head(gone)),
            'anon GET ' + gone: page(anon.get(gone)),
            'GET /foo/../assets/x-AbCdEfGh.js': page(alice.get('/foo/../assets/x-AbCdEfGh.js')),
            'GET /assets': page(alice.get('/assets')),
            'GET /assets/': page(alice.get('/assets/')),
        }}
        out['assets_lookalike'] = {{p: page(alice.get(p)) for p in ('/assets-old', '/assets/../nope')}}

    # ----- No build at all: legacy templates -----
    with section('legacy'):
        app_module.FRONTEND_DIST = os.path.join(root, 'no-build')
        legacy = {{'/tasks': alice.get('/tasks'), '/settings': alice.get('/settings'),
                   '/login': anon.get('/login')}}
        out['legacy'] = {{p: [r.status_code, b'<title>' in r.data, b'spa-shell' in r.data]
                          for p, r in legacy.items()}}
        out['legacy_missing_asset'] = page(alice.get('/assets/index-Zz98Yx76.js'))

    out['errors'] = errors
    emit(**out)
"""


class TestMobileApiAndCaching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(
            textwrap.dedent(_SCRIPT), AUTH_MODE='local', KITCHEN_BACKFILL='false',
            JWT_SECRET_KEY='test-only-signing-key-of-adequate-length-0123456789',
        ))

    def need(self, name):
        if name in self.res['errors']:
            self.fail(f'{name} section crashed:\n' + self.res['errors'][name])

    def test_setup_and_sign_in_ran(self):
        self.assertIn('setup', self.res)

    # ----- Jobs -----

    def test_bearer_create_and_retry_are_owned_by_the_token_user(self):
        self.need('jobs')
        for key in ('create', 'retry_url', 'retry_id'):
            with self.subTest(key):
                self.assertEqual(self.res[key]['status'], 200)
                self.assertEqual(self.res[key]['owner'], 'bob')
                self.assertFalse(self.res[key]['cookie'])

    def test_retry_by_history_id_keeps_its_response_and_priority(self):
        self.need('jobs')
        retry = self.res['retry_id']
        self.assertEqual(retry['body']['url'], 'https://example.com/v/3')
        self.assertIs(retry['body']['auto_start'], True)
        self.assertEqual(retry['priority'], 1)
        self.assertEqual(retry['retry_from'], retry['hid'])
        self.assertEqual(self.res['retry_url']['body']['url'], 'https://example.com/v/2')

    def test_job_list_is_scoped_to_the_bearer_user(self):
        self.need('jobs')
        listed = self.res['listed']
        self.assertEqual(listed['ids'], listed['bob_jobs'])
        self.assertNotIn(listed['alice_job'], listed['ids'])

    def test_queue_stats_accept_bearer(self):
        self.need('jobs')
        self.assertEqual(self.res['queue'], 200)

    def test_anonymous_job_calls_get_a_json_401(self):
        self.need('jobs')
        self.assertEqual(self.res['anon_jobs'], [[401, True]] * 4)

    def test_cookie_session_wins_over_a_bearer_for_someone_else(self):
        self.need('jobs')
        self.assertEqual(self.res['cookie_wins'], 'alice')

    def test_only_the_worker_start_was_stubbed(self):
        self.need('jobs')
        self.assertEqual(self.res['workers_started'], 5)

    # ----- Images -----

    def test_image_is_cached_privately_with_a_validator(self):
        self.need('images')
        self.assertEqual(self.res['upload'], 201)
        got = self.res['image_get']
        self.assertEqual(got['status'], 200)
        self.assertEqual(got['cc'], IMAGE_POLICY)
        self.assertTrue(got['etag'])
        self.assertIsNone(got['expires'])
        self.assertEqual(got['nosniff'], 'nosniff')

    def test_image_head_matches_get(self):
        self.need('images')
        head, got = self.res['image_head'], self.res['image_get']
        self.assertEqual(head['status'], 200)
        self.assertEqual((head['cc'], head['etag'], head['expires']),
                         (got['cc'], got['etag'], got['expires']))

    def test_image_revalidation_keeps_the_policy(self):
        self.need('images')
        cached = self.res['image_304']
        self.assertEqual(cached['status'], 304)
        self.assertEqual(cached['cc'], IMAGE_POLICY)
        self.assertEqual(cached['etag'], self.res['image_get']['etag'])

    def test_image_revalidation_still_requires_auth(self):
        self.need('images')
        self.assertEqual(self.res['image_anon']['status'], 401)

    def test_image_errors_are_never_stored(self):
        self.need('images')
        self.assertEqual((self.res['image_anon']['status'], self.res['image_anon']['cc']), (401, 'no-store'))
        self.assertEqual((self.res['image_missing']['status'], self.res['image_missing']['cc']), (404, 'no-store'))

    # ----- SPA shell -----

    def test_setup_serves_the_shell_uncached_before_the_first_account(self):
        got, head = self.res['setup']
        self.assertEqual((got['status'], got['cc'], got['spa']), (200, 'no-cache', True))
        self.assertEqual((head['status'], head['cc'], head['empty']), (200, 'no-cache', True))

    def test_head_with_a_form_body_never_creates_the_first_account(self):
        self.assertEqual(self.res['setup_head_body'], [200, True])

    def test_every_shell_route_is_revalidated(self):
        self.need('shell')
        for path, (got, head) in self.res['shell'].items():
            with self.subTest(path):
                self.assertEqual((got['status'], got['cc'], got['spa']), (200, 'no-cache', True))
                self.assertEqual((head['status'], head['cc']), (200, 'no-cache'))

    def test_shell_revalidation_returns_304(self):
        self.need('shell')
        self.assertEqual((self.res['shell_304']['status'], self.res['shell_304']['cc']),
                         (304, 'no-cache'))

    def test_anonymous_root_still_redirects_to_login(self):
        self.need('shell')
        status, location = self.res['anon_root']
        self.assertEqual(status, 302)
        self.assertTrue(location.endswith('/login'), location)

    # ----- Build files -----

    def test_hashed_assets_are_immutable(self):
        self.need('build')
        got, head, cached = self.res['hashed']
        self.assertEqual((got['status'], got['cc']), (200, IMMUTABLE))
        self.assertEqual((head['status'], head['cc']), (200, IMMUTABLE))
        self.assertEqual((cached['status'], cached['cc']), (304, IMMUTABLE))

    def test_unhashed_build_files_are_revalidated(self):
        self.need('build')
        for path, got in self.res['unhashed'].items():
            with self.subTest(path):
                self.assertEqual((got['status'], got['cc']), (200, 'no-cache'))

    def test_paths_outside_the_build_are_never_served(self):
        self.need('build')
        self.assertFalse(self.res['escape_leaked'])

    def test_unknown_api_route_is_a_json_404(self):
        self.need('build')
        self.assertEqual(self.res['missing_api'], [404, {'error': 'Not found'}])

    def test_missing_assets_are_an_uncached_404_not_the_shell(self):
        # A WebView holding an old index.html asks for chunks a deploy removed.
        self.need('build')
        for path, got in self.res['missing_asset'].items():
            with self.subTest(path):
                self.assertEqual((got['status'], got['cc'], got['spa']), (404, 'no-store', False))

    def test_paths_that_only_look_like_assets_still_get_the_shell(self):
        self.need('build')
        for path, got in self.res['assets_lookalike'].items():
            with self.subTest(path):
                self.assertEqual((got['status'], got['cc'], got['spa']), (200, 'no-cache', True))

    def test_without_a_build_pages_render_their_templates(self):
        self.need('legacy')
        for path, (status, templated, spa) in self.res['legacy'].items():
            with self.subTest(path):
                self.assertEqual((status, templated, spa), (200, True, False))

    def test_without_a_build_a_missing_asset_is_still_a_plain_404(self):
        self.need('legacy')
        got = self.res['legacy_missing_asset']
        self.assertEqual((got['status'], got['cc'], got['spa']), (404, 'no-store', False))


if __name__ == '__main__':
    unittest.main()
