"""App WebView session handoff: one-time codes, safe redirects, family liveness.

Forked interpreters with mobile_auth's clock pinned, as in
test_mobile_refresh_families. The app mints a code with its Bearer token and
the WebView spends it at /auth/app-session for an ordinary cookie session,
which then lives only as long as the app's refresh family.
"""

import json
import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

SECRET = 'test-only-signing-key-of-adequate-length-0123456789'
OIDC = dict(AUTH_MODE='oidc', OIDC_ISSUER_URL='https://idp.example.test',
            OIDC_CLIENT_ID='cid', OIDC_CLIENT_SECRET='secret')

_PRELUDE = """
    import hashlib, os, threading, time, types
    import jwt
    import database, login_throttle, mobile_auth, passwords
    from app import app, socketio

    PASSWORD = 'a properly long passphrase'
    app.config['TESTING'] = True
    T = int(time.time())
    clock = [T]
    mobile_auth.time = types.SimpleNamespace(time=lambda: clock[0])

    def hashed(password=PASSWORD):
        return passwords.hash_password(password)

    def login(username, password=PASSWORD, **extra):
        return app.test_client().post('/api/mobile/auth/login', json={
            'username': username, 'password': password, **extra})

    def claims(token):
        return jwt.decode(token, options={'verify_signature': False})

    def count(sql, *params):
        with database.get_db() as conn:
            return conn.execute(sql, params).fetchone()[0]

    def bearer(access):
        return {'Authorization': 'Bearer ' + access}

    def me(access):
        return app.test_client().get('/api/mobile/me', headers=bearer(access)).status_code

    def mint(access):
        return app.test_client().post('/api/mobile/web-session', headers=bearer(access))

    def code_for(access):
        return mint(access).get_json()['code']

    # What a native loadUrl(url, headers) / load(URLRequest) sends over HTTPS.
    # Over plain HTTP, Chromium leaves out Sec-Fetch-Site.
    APP_LOAD = {'Sec-Fetch-Site': 'none', 'X-PAR-Handoff': '1'}

    def redeem(code, nxt=None, client=None, method='get', site='none', handoff='1'):
        query = {'code': code} if nxt is None else {'code': code, 'next': nxt}
        headers = {} if site is None else {'Sec-Fetch-Site': site}
        if handoff is not None:
            headers['X-PAR-Handoff'] = handoff
        return getattr(client or app.test_client(), method)('/auth/app-session',
                                                            query_string=query, headers=headers)

    def handed_off(access):
        client = app.test_client()
        response = redeem(code_for(access), client=client)
        assert response.status_code == 302, response.status_code
        return client

    def handoff_headers(response):
        return [response.headers.get('Cache-Control'),
                response.headers.get('Referrer-Policy')]
"""


def _run_web(script: str, **env) -> dict:
    env.setdefault('JWT_SECRET_KEY', SECRET)
    return _result(_run(textwrap.dedent(_PRELUDE) + textwrap.dedent(script), **env))


class TestMint(unittest.TestCase):
    """Who can mint a code, what is stored, the cap and pruning."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_web("""
            database.claim_first_local_admin('boss', hashed())
            A = login('boss').get_json()

            client = app.test_client()
            no_bearer = client.post('/api/mobile/web-session')
            garbage = client.post('/api/mobile/web-session', headers=bearer('garbage'))
            browser = app.test_client()
            with browser.session_transaction() as s:
                s['user'] = 'boss'
            cookie_only = browser.post('/api/mobile/web-session')

            ok = mint(A['access_token'])
            code = ok.get_json()['code']
            with database.get_db() as conn:
                rows = [dict(r) for r in conn.execute('SELECT * FROM mobile_web_session_codes')]
            web = app.test_client()
            redeem(code, client=web)
            handed_cookie_mint = web.post('/api/mobile/web-session').status_code

            # The cap: five unspent codes per family; in-flight ones stay valid.
            B = login('boss').get_json()
            five = [code_for(B['access_token']) for _ in range(5)]
            clock[0] = T + 10
            capped = mint(B['access_token'])
            inflight = redeem(five[0]).headers['Location']
            after_slot = mint(B['access_token']).status_code
            sibling = mint(A['access_token']).status_code

            # Expired rows go inside the mint transaction, and again at boot.
            clock[0] = T + 70
            survivor = code_for(B['access_token'])
            left_after_mint = count('SELECT COUNT(*) FROM mobile_web_session_codes')
            database.time = types.SimpleNamespace(time=lambda: T + 200)
            database.init_db()
            database.init_db()
            with database.get_db() as conn:
                indexes = sorted(r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' "
                    "AND tbl_name = 'mobile_web_session_codes' AND name LIKE 'idx_%'"))

            emit(
                no_bearer=no_bearer.status_code, garbage=garbage.status_code,
                cookie_only=cookie_only.status_code,
                handed_cookie_mint=handed_cookie_mint,
                status=ok.status_code, keys=sorted(ok.get_json()),
                no_store=[ok.headers.get('Cache-Control'),
                          capped.headers.get('Cache-Control'),
                          no_bearer.headers.get('Cache-Control')],
                code_length=len(code),
                rows=rows, digest=hashlib.sha256(code.encode()).hexdigest(),
                raw_in_row=any(code in str(v) for r in rows for v in r.values()),
                fam=claims(A['access_token'])['fam'],
                boss_id=database.get_user('boss')['id'], T=T,
                capped=capped.status_code, retry_after=capped.headers.get('Retry-After'),
                inflight=inflight, after_slot=after_slot, sibling=sibling,
                left_after_mint=left_after_mint,
                survivor_kept=survivor is not None,
                left_after_boot=count('SELECT COUNT(*) FROM mobile_web_session_codes'),
                indexes=indexes,
            )
        """)

    def test_only_a_live_bearer_token_mints(self):
        self.assertEqual(self.res['no_bearer'], 401)
        self.assertEqual(self.res['garbage'], 401)
        self.assertEqual(self.res['cookie_only'], 401)
        self.assertEqual(self.res['handed_cookie_mint'], 401)

    def test_the_code_is_returned_once_and_never_cached(self):
        self.assertEqual(self.res['status'], 200)
        self.assertEqual(self.res['keys'], ['account_id', 'code'])
        self.assertEqual(self.res['code_length'], 43)
        self.assertEqual(self.res['no_store'], ['no-store'] * 3)

    def test_only_the_hash_is_stored(self):
        self.assertEqual(len(self.res['rows']), 1)
        row = self.res['rows'][0]
        self.assertFalse(self.res['raw_in_row'])
        self.assertEqual(row, {
            'code_hash': self.res['digest'], 'family_id': self.res['fam'],
            'user_id': self.res['boss_id'], 'username': 'boss',
            'created_at': self.res['T'], 'expires_at': self.res['T'] + 60,
            'used_at': None})

    def test_a_family_holds_at_most_five_unspent_codes(self):
        self.assertEqual(self.res['capped'], 429)
        self.assertEqual(self.res['retry_after'], '50')
        self.assertEqual(self.res['inflight'], '/')
        self.assertEqual(self.res['after_slot'], 200)
        self.assertEqual(self.res['sibling'], 200)

    def test_expired_codes_are_pruned(self):
        self.assertTrue(self.res['survivor_kept'])
        self.assertEqual(self.res['left_after_mint'], 1)
        self.assertEqual(self.res['left_after_boot'], 0)
        self.assertEqual(self.res['indexes'],
                         ['idx_mobile_web_code_expiry', 'idx_mobile_web_code_family'])

    def test_the_contract_fixture_matches_the_response(self):
        with open(os.path.join(ROOT, 'contracts', 'fixtures', 'web-session.v1.json')) as fh:
            fixture = json.load(fh)
        self.assertEqual(sorted(fixture), self.res['keys'])
        self.assertIsInstance(fixture['code'], str)


class TestAccountId(unittest.TestCase):
    """account_id: one random value per account, the same in every token pair and code."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_web("""
            import re
            database.claim_first_local_admin('boss', hashed())
            database.create_local_user('cook', hashed())
            first = login('boss').get_json()
            again = login('boss').get_json()
            refreshed = app.test_client().post('/api/mobile/auth/refresh', json={
                'refresh_token': first['refresh_token']}).get_json()
            web = mint(first['access_token']).get_json()
            cook = login('cook').get_json()
            cook_id = database.get_user('cook')['id']

            # A restore to an older backup, or a fresh database at the same
            # address, hands cook's row id to someone else.
            database.delete_user('cook')
            with database.get_db() as conn:
                conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'users'", (cook_id - 1,))
                conn.commit()
            database.create_local_user('chef', hashed())
            chef = login('chef').get_json()

            # The boot migration fills in rows that predate the column, and
            # leaves every existing value alone on the next boot.
            with database.get_db() as conn:
                conn.execute('UPDATE users SET account_uid = NULL WHERE username = ?', ('chef',))
                conn.commit()
            database.init_db()
            backfilled = database.get_user('chef')['account_uid']
            database.init_db()
            boss_after_boots = database.get_user('boss')['account_uid']
            emit(first=first['account_id'], again=again['account_id'],
                 refreshed=refreshed['account_id'], web=web['account_id'],
                 cook=cook['account_id'], chef=chef['account_id'],
                 chef_reused_id=database.get_user('chef')['id'] == cook_id,
                 backfilled=backfilled, chef_after=database.get_user('chef')['account_uid'],
                 boss_after_boots=boss_after_boots,
                 shape=bool(re.fullmatch(r'[0-9a-f]{32}', first['account_id'])))
        """)

    def test_it_is_an_opaque_random_string(self):
        self.assertTrue(self.res['shape'])

    def test_it_stays_the_same_across_sign_ins_refreshes_codes_and_boots(self):
        self.assertEqual({self.res['again'], self.res['refreshed'], self.res['web'],
                          self.res['boss_after_boots']}, {self.res['first']})

    def test_another_account_never_shares_it_even_on_a_reused_row_id(self):
        self.assertNotEqual(self.res['cook'], self.res['first'])
        self.assertTrue(self.res['chef_reused_id'])
        self.assertNotEqual(self.res['chef'], self.res['cook'])

    def test_rows_without_one_get_one_at_boot(self):
        self.assertRegex(self.res['backfilled'], r'^[0-9a-f]{32}$')
        self.assertEqual(self.res['chef_after'], self.res['backfilled'])


class TestRedeem(unittest.TestCase):
    """Spending a code: the cookie, single use, expiry, redirects, throttling."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_web(r"""
            database.claim_first_local_admin('boss', hashed())
            database.create_local_user('cook', hashed())
            A = login('boss').get_json()
            acc = A['access_token']

            first, code = app.test_client(), code_for(acc)
            granted = redeem(code, client=first)
            first_me = first.get('/api/me')
            reuse = redeem(code)

            other = app.test_client()
            with other.session_transaction() as s:
                s.update(user='cook', is_admin=False, shared_url='https://cook.example/r',
                         auto_start_extraction=True)
            redeem(code_for(acc), client=other)
            replaced = other.get('/api/me').get_json()
            anon = app.test_client()
            with anon.session_transaction() as s:
                s.update(shared_url='https://share.example/r', auto_start_extraction=True)
            redeem(code_for(acc), client=anon)
            carried = anon.get('/api/me').get_json()

            race_code, barrier, results = code_for(acc), threading.Barrier(4), []
            def race():
                barrier.wait()
                results.append(mobile_auth.redeem_web_session_code(race_code))
            threads = [threading.Thread(target=race) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]

            c59, c60 = code_for(acc), code_for(acc)
            clock[0] = T + 59
            at_59 = redeem(c59).headers['Location']
            clock[0] = T + 60
            at_60 = redeem(c60).headers['Location']
            clock[0] = T

            F = login('boss').get_json()
            revoked_code = code_for(F['access_token'])
            mobile_auth.logout(F['refresh_token'])
            revoked = redeem(revoked_code).headers['Location']

            database.create_local_user('baker', hashed())
            baker_code = code_for(login('baker').get_json()['access_token'])
            with database.get_db() as conn:
                conn.execute("DELETE FROM users WHERE username = 'baker'")
                conn.commit()
            database.create_local_user('baker', hashed())
            recreated = redeem(baker_code).headers['Location']
            baker_unrevoked = count("SELECT COUNT(*) FROM mobile_refresh_tokens "
                                    "WHERE username = 'baker' AND revoked_at IS NULL")

            head_code = code_for(acc)
            head = redeem(head_code, method='head')
            after_head = redeem(head_code).headers['Location']

            junk = [redeem(c).headers['Location'] for c in ('nope', 'x' * 500, '')]
            no_code = app.test_client().get('/auth/app-session', headers=APP_LOAD).headers['Location']

            # Junk never takes the write lock.
            locks, real_locked = [], mobile_auth._locked
            mobile_auth._locked = lambda op: (locks.append(1), real_locked(op))[1]
            junk_misses = [redeem(c).headers['Location']
                           for c in ('bad', 'A' * 43, mobile_auth.secrets.token_urlsafe(32))]
            junk_locks = len(locks)
            mobile_auth._locked = real_locked

            # Only a load the app starts (its own header, and not cross-site when
            # the browser says) signs in; a refused attempt leaves the code unspent.
            planted = code_for(acc)
            sites = {str(site): redeem(planted, site=site).headers['Location']
                     for site in ('cross-site', 'same-site')}
            # What a cross-site page can send: no app header, over HTTPS or HTTP.
            forged = {f'{site}/{handoff}': redeem(planted, site=site, handoff=handoff).headers['Location']
                      for site in ('none', 'cross-site', None)
                      for handoff in (None, '0', 'true', '')}
            planted_after = redeem(planted).headers['Location']
            same_origin = redeem(code_for(acc), site='same-origin').headers['Location']
            # Plain-HTTP LAN server: Chromium sends no Sec-Fetch-Site at all.
            over_http = redeem(code_for(acc), site=None).headers['Location']
            # No CORS: a cross-origin fetch with the header fails its preflight.
            preflight = app.test_client().options('/auth/app-session', headers={
                'Origin': 'http://evil.example', 'Access-Control-Request-Method': 'GET',
                'Access-Control-Request-Headers': 'x-par-handoff'})
            preflight_acl = sorted(h for h in preflight.headers.keys()
                                   if h.lower().startswith('access-control-'))

            # The stored account id is checked, not only the username.
            moved = code_for(acc)
            with database.get_db() as conn:
                conn.execute('UPDATE mobile_web_session_codes SET user_id = user_id + 1000 '
                             'WHERE code_hash = ?', (mobile_auth._code_digest(moved),))
                conn.commit()
            moved_to = redeem(moved).headers['Location']

            # The server's own access log never shows a code.
            import logging as _logging
            werk = _logging.getLogger('werkzeug')
            record = _logging.LogRecord('werkzeug', _logging.INFO, 'x.py', 1,
                                        '%s - - "%s" %s', ('1.2.3.4',
                                        'GET /auth/app-session?next=/x&code=SECRET-123 HTTP/1.1',
                                        '302'), None)
            for f in werk.filters:
                f.filter(record)
            access_line = record.getMessage()

            hostile = ['//evil', '/\\evil', '\\/evil', 'https://evil', 'javascript:alert(1)',
                       '/%2F%2Fevil', '/%2f%2fevil', '/%5Cevil', '/%09/evil', '/\tevil',
                       '/x\n/evil', '\t/evil', '/logout', '/logout/', '/auth/app-session?x',
                       '/api/me', '/API/me', '/socket.io/', '/./api', '/a/../api',
                       '/%2e%2e/api', '/x?\nq', '', 'library']
            landed = {h: redeem(code_for(acc), h).headers['Location'] for h in hostile}
            wire = app.test_client().get(
                '/auth/app-session?code=' + code_for(acc) + '&next=%2F%2Fevil', headers=APP_LOAD)
            allowed = redeem(code_for(acc), '/library?x=1#y').headers['Location']
            prefix = redeem(code_for(acc), '/apiary/logout').headers['Location']
            default = redeem(code_for(acc)).headers['Location']

            emit(
                granted=granted.status_code, location=granted.headers['Location'],
                cookie=granted.headers.get('Set-Cookie'),
                headers={'granted': handoff_headers(granted),
                         'refused': handoff_headers(reuse),
                         'head': handoff_headers(head)},
                first_me=[first_me.status_code, first_me.get_json()['user']],
                reuse=[reuse.status_code, reuse.headers['Location'],
                       'Set-Cookie' in reuse.headers],
                replaced=replaced, carried=carried,
                winners=sum(r is not None for r in results),
                winner=[r for r in results if r][0],
                fam=claims(acc)['fam'], boss_id=database.get_user('boss')['id'],
                at_59=at_59, at_60=at_60, revoked=revoked,
                recreated=recreated, baker_unrevoked=baker_unrevoked,
                head=head.status_code, after_head=after_head,
                junk=junk, no_code=no_code,
                junk_misses=junk_misses, junk_locks=junk_locks,
                sites=sites, forged=forged, planted_after=planted_after, same_origin=same_origin,
                over_http=over_http, preflight_acl=preflight_acl,
                moved_to=moved_to, access_line=access_line,
                landed=landed, wire=wire.headers['Location'], allowed=allowed,
                prefix=prefix, default=default,
            )
        """)

    def test_a_code_sets_an_ordinary_session_cookie(self):
        self.assertEqual(self.res['granted'], 302)
        self.assertEqual(self.res['location'], '/')
        cookie = self.res['cookie']
        self.assertTrue(cookie.startswith('session='))
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        self.assertNotIn('Secure', cookie)
        self.assertEqual(self.res['first_me'], [200, 'boss'])

    def test_every_outcome_is_uncacheable_and_sends_no_referrer(self):
        for name, headers in self.res['headers'].items():
            self.assertEqual(headers, ['no-store', 'no-referrer'], name)

    def test_a_code_is_spent_once(self):
        self.assertEqual(self.res['reuse'], [302, '/login', False])
        self.assertEqual(self.res['winners'], 1)
        self.assertEqual(self.res['winner'], {
            'username': 'boss', 'is_admin': True, 'user_id': self.res['boss_id'],
            'family_id': self.res['fam']})

    def test_the_session_replaces_another_account_and_keeps_an_anonymous_share(self):
        self.assertEqual(self.res['replaced']['user'], 'boss')
        self.assertIsNone(self.res['replaced']['shared_url'])
        self.assertFalse(self.res['replaced']['auto_start'])
        self.assertEqual(self.res['carried']['user'], 'boss')
        self.assertEqual(self.res['carried']['shared_url'], 'https://share.example/r')
        self.assertTrue(self.res['carried']['auto_start'])

    def test_a_code_lives_for_sixty_seconds(self):
        self.assertEqual(self.res['at_59'], '/')
        self.assertEqual(self.res['at_60'], '/login')

    def test_a_dead_family_or_a_recreated_account_refuses_the_code(self):
        self.assertEqual(self.res['revoked'], '/login')
        self.assertEqual(self.res['recreated'], '/login')
        self.assertEqual(self.res['baker_unrevoked'], 1)

    def test_head_does_not_spend_a_code(self):
        self.assertEqual(self.res['head'], 405)
        self.assertEqual(self.res['after_head'], '/')

    def test_malformed_codes_are_refused(self):
        self.assertEqual(self.res['junk'], ['/login'] * 3)
        self.assertEqual(self.res['no_code'], '/login')

    def test_junk_codes_never_take_the_write_lock(self):
        self.assertEqual(self.res['junk_misses'], ['/login'] * 3)
        self.assertEqual(self.res['junk_locks'], 0)

    def test_only_an_app_started_load_signs_in(self):
        self.assertEqual(self.res['sites'], {'cross-site': '/login', 'same-site': '/login'})
        self.assertEqual(set(self.res['forged'].values()), {'/login'})
        self.assertEqual(len(self.res['forged']), 12)
        self.assertEqual(self.res['planted_after'], '/')
        self.assertEqual(self.res['same_origin'], '/')

    def test_a_plain_http_server_still_signs_the_app_in(self):
        # Chromium sends Sec-Fetch-* only to HTTPS and localhost (P1 spike, API 35/36).
        self.assertEqual(self.res['over_http'], '/')

    def test_no_cors_grant_for_the_app_header(self):
        self.assertEqual(self.res['preflight_acl'], [])

    def test_the_stored_account_id_must_match(self):
        self.assertEqual(self.res['moved_to'], '/login')

    def test_the_access_log_never_shows_a_code(self):
        self.assertNotIn('SECRET-123', self.res['access_line'])
        self.assertIn('code=[redacted]', self.res['access_line'])
        self.assertIn('next=/x', self.res['access_line'])

    def test_unsafe_next_targets_land_on_the_root(self):
        for target, location in self.res['landed'].items():
            self.assertEqual(location, '/', repr(target))
        self.assertEqual(self.res['wire'], '/')

    def test_a_safe_next_is_kept_whole(self):
        self.assertEqual(self.res['allowed'], '/library?x=1#y')
        self.assertEqual(self.res['prefix'], '/apiary/logout')
        self.assertEqual(self.res['default'], '/')


class TestLiveness(unittest.TestCase):
    """A handed-off cookie lives exactly as long as its refresh family."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_web("""
            database.claim_first_local_admin('boss', hashed())
            database.create_local_user('cook', hashed())
            A = login('boss').get_json()
            web = handed_off(A['access_token'])
            before = [web.get('/api/jobs').status_code,
                      web.get('/api/kitchen/recipes').status_code]
            live_socket = socketio.test_client(app, flask_test_client=web)
            live_connected = live_socket.is_connected()
            live_socket.disconnect()

            reads, real_get_db = [], mobile_auth.get_db
            mobile_auth.get_db = lambda: (reads.append(1), real_get_db())[1]
            hit = web.get('/api/jobs').status_code
            hit_reads = len(reads)
            mobile_auth.logout(A['refresh_token'])
            B = login('boss').get_json()
            del reads[:]
            miss = web.get('/api/jobs').status_code
            miss_reads = len(reads)
            del reads[:]
            with_bearer = web.get('/api/jobs', headers=bearer(B['access_token'])).status_code
            with_bearer_reads = len(reads)
            mobile_auth.get_db = real_get_db

            after = [web.get('/api/jobs').status_code,
                     web.get('/api/kitchen/recipes').status_code,
                     web.get('/api/me').status_code]
            dead_connected = socketio.test_client(app, flask_test_client=web).is_connected()
            bearer_alone = app.test_client().get(
                '/api/jobs', headers=bearer(B['access_token'])).status_code

            # An admin reset ends the account's handed-off sessions too.
            cook_web = handed_off(login('cook').get_json()['access_token'])
            cook_before = cook_web.get('/api/me').status_code
            reset = app.test_client().patch('/api/users/cook', json={'password': PASSWORD + '!'},
                                            headers=bearer(B['access_token']))
            cook_after = cook_web.get('/api/me').status_code

            # Changing your own password from a handed-off session keeps its family.
            NEW = PASSWORD + '!'
            M1, M2 = login('cook', NEW).get_json(), login('cook', NEW).get_json()
            mine = handed_off(M1['access_token'])
            changed = mine.post('/api/me/password', json={
                'current_password': NEW, 'new_password': PASSWORD}).status_code
            after_change = [me(M1['access_token']), me(M2['access_token']),
                            mine.get('/api/me').status_code]

            # The role comes from the account row, not from the cookie, both ways.
            role_before = mine.get('/api/me').get_json()['is_admin']
            database.set_user_admin('cook', True)
            role_after = mine.get('/api/me').get_json()['is_admin']
            database.set_user_admin('cook', False)
            demoted = [mine.get('/api/me').get_json()['is_admin'],
                       mine.get('/api/users').status_code]

            # A refused code leaves a handed-off session alone, still tied to its family.
            K = login('boss').get_json()
            keep = handed_off(K['access_token'])
            keep_refused = redeem('bad', client=keep).headers['Location']
            keep_alive = keep.get('/api/me').status_code
            mobile_auth.logout(K['refresh_token'])
            keep_dead = keep.get('/api/me').status_code

            # A socket the revocation missed (say, held by another worker) is
            # dropped at its next event. Revoked in SQL, so no hook closes it.
            S = login('boss').get_json()
            sweb = handed_off(S['access_token'])
            sock = socketio.test_client(app, flask_test_client=sweb)
            sock_live = sock.is_connected()
            with database.get_db() as conn:
                conn.execute('UPDATE mobile_refresh_tokens SET revoked_at = ? '
                             'WHERE family_id = ?', (T, claims(S['access_token'])['fam']))
                conn.commit()
            sock_missed = sock.is_connected()
            sock.emit('subscribe_job', {'job_id': 'x'})
            sock_after = sock.is_connected()

            # Turning mobile auth off ends handed-off sessions, not ordinary cookies.
            J = login('boss').get_json()
            jweb = handed_off(J['access_token'])
            plain = app.test_client()
            plain.post('/auth/local/login', json={'username': 'boss', 'password': PASSWORD})
            os.environ['JWT_SECRET_KEY'] = ''
            jwt_off = [jweb.get('/api/me').status_code, plain.get('/api/me').status_code]

            emit(before=before, live_connected=live_connected,
                 hit=hit, hit_reads=hit_reads, miss=miss, miss_reads=miss_reads,
                 with_bearer=with_bearer, with_bearer_reads=with_bearer_reads,
                 after=after, dead_connected=dead_connected, bearer_alone=bearer_alone,
                 cook_before=cook_before, reset=reset.status_code, cook_after=cook_after,
                 changed=changed, after_change=after_change,
                 role_before=role_before, role_after=role_after, demoted=demoted,
                 keep=[keep_refused, keep_alive, keep_dead],
                 sock=[sock_live, sock_missed, sock_after], jwt_off=jwt_off)
        """)

    def test_the_cookie_reaches_the_api_and_the_socket(self):
        self.assertEqual(self.res['before'], [200, 200])
        self.assertTrue(self.res['live_connected'])

    def test_ending_the_family_signs_the_cookie_out(self):
        self.assertEqual(self.res['after'], [401, 401, 401])
        self.assertFalse(self.res['dead_connected'])

    def test_a_dead_family_does_not_fall_back_to_a_bearer_header(self):
        self.assertEqual(self.res['with_bearer'], 401)
        self.assertEqual(self.res['bearer_alone'], 200)

    def test_one_family_read_per_request(self):
        self.assertEqual(self.res['hit'], 200)
        self.assertEqual(self.res['hit_reads'], 1)
        self.assertEqual(self.res['miss'], 401)
        self.assertEqual(self.res['miss_reads'], 1)
        self.assertEqual(self.res['with_bearer_reads'], 1)

    def test_an_admin_reset_ends_the_handed_off_session(self):
        self.assertEqual(self.res['cook_before'], 200)
        self.assertEqual(self.res['reset'], 200)
        self.assertEqual(self.res['cook_after'], 401)

    def test_an_own_password_change_keeps_only_the_callers_family(self):
        self.assertEqual(self.res['changed'], 200)
        self.assertEqual(self.res['after_change'], [200, 401, 200])

    def test_the_role_follows_the_account_row(self):
        self.assertFalse(self.res['role_before'])
        self.assertTrue(self.res['role_after'])
        self.assertEqual(self.res['demoted'], [False, 403])

    def test_a_refused_code_keeps_the_session_bound_to_its_family(self):
        self.assertEqual(self.res['keep'], ['/login', 200, 401])

    def test_an_open_socket_is_dropped_once_its_family_ends(self):
        self.assertEqual(self.res['sock'], [True, True, False])

    def test_turning_mobile_auth_off_ends_handed_off_sessions(self):
        self.assertEqual(self.res['jwt_off'], [401, 200])


class TestSingleSignOn(unittest.TestCase):
    """Under OIDC a handed-off session is still checked against its family."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_web("""
            user = database.upsert_oidc_user('sub-olive', 'olive', is_admin=False)
            pair = mobile_auth.start_family(user['username'], user_id=user['id'])
            web = handed_off(pair['access_token'])
            first = web.get('/api/me').get_json()['is_admin']
            database.set_user_admin('olive', True)
            promoted = web.get('/api/me').get_json()['is_admin']

            plain = app.test_client()
            with plain.session_transaction() as s:
                s.update(user='olive', is_admin=False)
            plain_role = plain.get('/api/me').get_json()['is_admin']

            mobile_auth.logout(pair['refresh_token'])
            emit(first=first, promoted=promoted, plain_role=plain_role,
                 after=web.get('/api/me').status_code,
                 plain_after=plain.get('/api/me').status_code)
        """, **OIDC)

    def test_the_role_comes_from_the_account_row(self):
        self.assertFalse(self.res['first'])
        self.assertTrue(self.res['promoted'])

    def test_ordinary_sso_cookies_follow_the_row_too(self):
        # The cookie's own is_admin claim is ignored: the row was promoted.
        self.assertTrue(self.res['plain_role'])
        self.assertEqual(self.res['plain_after'], 200)

    def test_ending_the_family_signs_the_cookie_out(self):
        self.assertEqual(self.res['after'], 401)


class TestDisabled(unittest.TestCase):
    def test_without_a_signing_key_nothing_is_minted_or_redeemed(self):
        res = _run_web("""
            client = app.test_client()
            minted = client.post('/api/mobile/web-session', headers=bearer('x'))
            redeemed = client.get('/auth/app-session', query_string={'code': 'x'},
                                  headers=APP_LOAD)
            emit(minted=minted.status_code, redeemed=redeemed.headers['Location'])
        """, JWT_SECRET_KEY='')
        self.assertEqual(res, {'minted': 503, 'redeemed': '/login'})


if __name__ == '__main__':
    unittest.main()
