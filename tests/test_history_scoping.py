"""Per-user recipe history: who may read, delete, retry and re-upload which entry.

Users: admin, alice and bob. Entries are alice's, bob's, ownerless legacy rows
(user_id NULL, readable by everyone, managed only by admins) and an id that
does not exist. Every route is driven over a cookie session and over a
cookie-free Bearer token, one forked app per test class.
"""

import os
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_APP_PRELUDE = """
    import contextlib, itertools, traceback
    import database, mobile_auth, passwords
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    PASSWORD = 'a properly long passphrase'
    _hash = passwords.hash_password(PASSWORD)
    database.claim_first_local_admin('admin', _hash)
    database.create_local_user('alice', _hash, is_admin=False)
    database.create_local_user('bob', _hash, is_admin=False)

    def cookie(username):
        client = app.test_client()
        resp = client.post('/auth/local/login',
                           json={'username': username, 'password': PASSWORD})
        assert resp.status_code == 200, resp.data
        return client, {}

    def bearer(username):
        user = database.get_user(username)
        pair = mobile_auth.start_family(username, user_id=user['id'])
        return app.test_client(), {'Authorization': 'Bearer ' + pair['access_token']}

    TRANSPORTS = {'cookie': cookie, 'bearer': bearer}

    calls = {'start': [], 'upload': [], 'image': []}
    app_module.get_job_manager().start_job = (
        lambda job_id, *a, **k: calls['start'].append(job_id))

    # Re-upload refuses a target with no URL or token before any other work.
    import config as config_module
    config_module.set_config_value('mealie_host', 'http://mealie.test')
    config_module.set_config_value('mealie_api_key', 'test-token')

    def _upload(target, recipe, image_path, *, units='original'):
        calls['upload'].append(target)
        return True
    app_module.upload_to_target = _upload

    _resolve = app_module._resolve_history_image
    def _image(item):
        calls['image'].append(item['id'])
        return _resolve(item)
    app_module._resolve_history_image = _image

    MISSING = 10 ** 9
    _seq = itertools.count(1)

    def job(owner, status='cancelled', url=None):
        url = url or f'https://example.com/job/{next(_seq)}'
        job_id = database.create_job(url, user_id=owner)
        {'cancelled': database.cancel_job, 'completed': database.complete_job,
         'failed': lambda j: database.fail_job(j, 'boom')}[status](job_id)
        return job_id

    def entry(owner, status='success', url=None, title='Video'):
        url = url or f'https://example.com/v/{next(_seq)}'
        job_id = job(owner, 'completed' if status == 'success' else 'failed', url)
        ok = status == 'success'
        hid = database.create_history_entry(
            job_id, url, title, 'Soup' if ok else None, {'name': 'Soup'} if ok else None,
            None, None, status, error_message=None if ok else 'boom',
            output_target='mealie' if ok else None, user_id=owner,
        )
        assert hid, (owner, url)
        return hid

    def fresh(status='success'):
        return {'alice': entry('alice', status), 'bob': entry('bob', status),
                'legacy': entry(None, status), 'missing': MISSING}

    def history_url(hid):
        row = database.get_history_entry(hid, user_id='admin', is_admin=True, mode='read')
        return row['url'] if row else None

    def scalar(sql, *params):
        with database.get_db() as conn:
            return conn.execute(sql, params).fetchone()[0]

    out = {'errors': {}}

    @contextlib.contextmanager
    def section(name):
        try:
            yield
        except Exception:
            out['errors'][name] = traceback.format_exc()
"""


def _run_app(body: str) -> dict:
    return _result(_run(textwrap.dedent(_APP_PRELUDE) + textwrap.dedent(body), **_ENV))


ACTORS = ('alice', 'admin')
TARGETS = ('alice', 'bob', 'legacy', 'missing')
TRANSPORTS = ('cookie', 'bearer')
READABLE = {'alice': {'alice', 'legacy'}, 'admin': {'alice', 'bob', 'legacy'}}
MANAGEABLE = {'alice': {'alice'}, 'admin': {'alice', 'bob', 'legacy'}}
NOT_FOUND = {'error': 'History entry not found'}


class _Base(unittest.TestCase):
    res: dict = {}

    def assertNoSectionErrors(self, prefix=''):
        errors = {k: v for k, v in self.res['errors'].items() if k.startswith(prefix)}
        self.assertEqual(errors, {}, '\n'.join(errors.values()))


class TestEntryRoutesMatrix(_Base):
    """GET, DELETE, reupload and retry on one entry, for every actor and owner."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            for transport, make in TRANSPORTS.items():
                for actor in ('alice', 'admin'):
                    client, headers = make(actor)
                    key = f'{transport}|{actor}'

                    with section(key + '|get'):
                        for target, hid in fresh().items():
                            r = client.get(f'/api/history/{hid}', headers=headers)
                            body = r.get_json()
                            out[f'{key}|get|{target}'] = {
                                'status': r.status_code,
                                'body': body if r.status_code != 200 else None,
                                'can_manage': body.get('can_manage'),
                                'has_owner': 'user_id' in body,
                                'cc': r.headers.get('Cache-Control'),
                            }

                    with section(key + '|delete'):
                        for target, hid in fresh().items():
                            r = client.delete(f'/api/history/{hid}', headers=headers)
                            out[f'{key}|delete|{target}'] = {
                                'status': r.status_code,
                                'body': r.get_json() if r.status_code != 200 else None,
                                'still_there': history_url(hid) is not None,
                            }

                    with section(key + '|reupload'):
                        for target, hid in fresh().items():
                            uploads, images = len(calls['upload']), len(calls['image'])
                            r = client.post(f'/api/history/{hid}/reupload',
                                            json={'target': 'mealie'}, headers=headers)
                            out[f'{key}|reupload|{target}'] = {
                                'status': r.status_code,
                                'body': r.get_json() if r.status_code != 200 else None,
                                'uploads': len(calls['upload']) - uploads,
                                'images': len(calls['image']) - images,
                            }

                    for mode in ('id', 'id+url'):
                        with section(f'{key}|retry {mode}'):
                            for target, hid in fresh('failed').items():
                                starts = len(calls['start'])
                                jobs = scalar('SELECT COUNT(*) FROM recipe_jobs')
                                payload = {'history_id': hid}
                                if mode == 'id+url':
                                    payload['url'] = 'https://example.com/explicit'
                                expected_url = payload.get('url') or history_url(hid)
                                r = client.post('/api/jobs/retry', json=payload, headers=headers)
                                body = r.get_json()
                                rec = {
                                    'status': r.status_code,
                                    'starts': len(calls['start']) - starts,
                                    'new_jobs': scalar('SELECT COUNT(*) FROM recipe_jobs') - jobs,
                                    'links': scalar('SELECT COUNT(*) FROM recipe_jobs '
                                                    'WHERE retry_from_history_id = ?', hid),
                                }
                                if r.status_code == 200:
                                    row = database.get_job(body['job_id'])
                                    rec.update(
                                        owner=row['user_id'],
                                        priority=row['queue_priority'],
                                        linked=row['retry_from_history_id'] == hid,
                                        auto_start=body.get('auto_start'),
                                        url_ok=body.get('url') == expected_url == row['url'],
                                        keys=sorted(body),
                                    )
                                else:
                                    rec['body'] = body
                                out[f'{key}|retry {mode}|{target}'] = rec
            emit(**out)
        """)

    def cases(self):
        for transport in TRANSPORTS:
            for actor in ACTORS:
                for target in TARGETS:
                    yield transport, actor, target

    def test_no_section_failed(self):
        self.assertNoSectionErrors()

    def test_get_reads_own_and_legacy_only(self):
        for transport, actor, target in self.cases():
            with self.subTest(transport=transport, actor=actor, target=target):
                rec = self.res[f'{transport}|{actor}|get|{target}']
                if target in READABLE[actor]:
                    self.assertEqual(rec['status'], 200)
                    self.assertIs(rec['can_manage'], target in MANAGEABLE[actor])
                    self.assertFalse(rec['has_owner'])
                else:
                    self.assertEqual((rec['status'], rec['body']), (404, NOT_FOUND))
                self.assertEqual(rec['cc'], 'private, no-store')

    def test_delete_needs_write_access(self):
        for transport, actor, target in self.cases():
            with self.subTest(transport=transport, actor=actor, target=target):
                rec = self.res[f'{transport}|{actor}|delete|{target}']
                if target in MANAGEABLE[actor]:
                    self.assertEqual(rec['status'], 200)
                    self.assertFalse(rec['still_there'])
                else:
                    self.assertEqual((rec['status'], rec['body']), (404, NOT_FOUND))
                    if target != 'missing':
                        self.assertTrue(rec['still_there'])

    def test_reupload_denied_before_any_image_or_export_work(self):
        for transport, actor, target in self.cases():
            with self.subTest(transport=transport, actor=actor, target=target):
                rec = self.res[f'{transport}|{actor}|reupload|{target}']
                if target in MANAGEABLE[actor]:
                    self.assertEqual((rec['status'], rec['uploads'], rec['images']), (200, 1, 1))
                else:
                    self.assertEqual((rec['status'], rec['body']), (404, NOT_FOUND))
                    self.assertEqual((rec['uploads'], rec['images']), (0, 0))

    def test_retry_by_history_id_needs_write_access(self):
        for mode in ('id', 'id+url'):
            for transport, actor, target in self.cases():
                with self.subTest(mode=mode, transport=transport, actor=actor, target=target):
                    rec = self.res[f'{transport}|{actor}|retry {mode}|{target}']
                    if target in MANAGEABLE[actor]:
                        self.assertEqual(rec['status'], 200)
                        self.assertEqual((rec['starts'], rec['new_jobs'], rec['links']), (1, 1, 1))
                        # The caller owns the new job, also an admin retrying
                        # someone else's entry.
                        self.assertEqual(rec['owner'], actor)
                        self.assertEqual(rec['priority'], 1)
                        self.assertTrue(rec['linked'])
                        self.assertIs(rec['auto_start'], True)
                        self.assertTrue(rec['url_ok'])
                        self.assertIn('job_id', rec['keys'])
                    else:
                        self.assertEqual((rec['status'], rec['body']), (404, NOT_FOUND))
                        self.assertEqual((rec['starts'], rec['new_jobs'], rec['links']), (0, 0, 0))


class TestListings(_Base):
    """GET /api/history and GET /api/recipes: scoped items, totals across pages, can_manage."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            ids = {
                'alice': [entry('alice', title='Alice soup') for _ in range(3)]
                         + [entry('alice', 'failed')],
                'bob': [entry('bob', title='Bob soup') for _ in range(2)],
                'legacy': [entry(None, title='Old soup') for _ in range(2)],
            }
            jobs = {'alice': job('alice'), 'bob': job('bob'), 'legacy': job(None)}

            # An ownerless job whose history row belongs to bob: alice cannot
            # see that row, so for her the job is not folded into it.
            hidden_twin = job(None)
            bob_twin = entry('bob')
            with database.get_db() as conn:
                conn.execute('UPDATE recipe_history SET job_id = ? WHERE id = ?',
                             (hidden_twin, bob_twin))
                conn.commit()
            ids['bob'].append(bob_twin)
            jobs['hidden_twin'] = hidden_twin
            out['ids'] = ids
            out['jobs'] = jobs

            def pages(client, headers, path, query=''):
                seen, totals, offset = [], set(), 0
                while True:
                    r = client.get(f'{path}?limit=2&offset={offset}{query}', headers=headers)
                    assert r.status_code == 200, (path, r.status_code, r.data)
                    body = r.get_json()
                    totals.add(body['total'])
                    seen.extend(body['items'])
                    offset += 2
                    if offset >= body['total'] or not body['items']:
                        return {
                            'items': [{
                                'source': i.get('source_type', 'history'),
                                'id': i['id'], 'job_id': i['job_id'],
                                'status': i['status'],
                                'can_manage': i.get('can_manage'),
                                'has_owner': 'user_id' in i,
                            } for i in seen],
                            'totals': sorted(totals),
                            'cc': r.headers.get('Cache-Control'),
                        }

            for transport, make in TRANSPORTS.items():
                for actor in ('alice', 'bob', 'admin'):
                    client, headers = make(actor)
                    key = f'{transport}|{actor}'
                    with section(key):
                        out[key + '|history'] = pages(client, headers, '/api/history')
                        out[key + '|history success'] = pages(
                            client, headers, '/api/history', '&status=success')
                        out[key + '|history search'] = pages(
                            client, headers, '/api/history', '&search=Alice')
                        out[key + '|recipes'] = pages(client, headers, '/api/recipes')
                        out[key + '|recipes success'] = pages(
                            client, headers, '/api/recipes', '&status=success')
                        out[key + '|recipes cancelled'] = pages(
                            client, headers, '/api/recipes', '&status=cancelled')
                        # These built invalid SQL before the listing was rebuilt.
                        out[key + '|recipes failed'] = pages(
                            client, headers, '/api/recipes', '&status=failed')
                        out[key + '|recipes search'] = pages(
                            client, headers, '/api/recipes', '&search=Alice')
            emit(**out)
        """)

    def expected_history(self, actor, variant=''):
        ids = self.res['ids']
        owners = {'alice': ['alice', 'legacy'], 'bob': ['bob', 'legacy'],
                  'admin': ['alice', 'bob', 'legacy']}[actor]
        visible = {hid for owner in owners for hid in ids[owner]}
        if variant == 'success':
            visible.discard(ids['alice'][3])
        elif variant == 'search':
            visible &= set(ids['alice'][:3])
        return visible

    def expected_jobs(self, actor):
        jobs = self.res['jobs']
        if actor == 'admin':
            return {jobs['alice'], jobs['bob'], jobs['legacy']}
        # Ownerless jobs stay visible to everyone, as before.
        visible = {jobs[actor], jobs['legacy']}
        if actor == 'alice':
            visible.add(jobs['hidden_twin'])
        return visible

    def test_no_section_failed(self):
        self.assertNoSectionErrors()

    def test_history_is_scoped_with_totals_matching_every_page(self):
        for transport in TRANSPORTS:
            for actor in ('alice', 'bob', 'admin'):
                for variant in ('', 'success', 'search'):
                    with self.subTest(transport=transport, actor=actor, variant=variant):
                        got = self.res[f'{transport}|{actor}|history {variant}'.strip()]
                        hids = [i['id'] for i in got['items']]
                        self.assertEqual(len(hids), len(set(hids)))
                        self.assertEqual(set(hids), self.expected_history(actor, variant))
                        self.assertEqual(got['totals'], [len(hids)])
                        self.assertEqual(got['cc'], 'private, no-store')

    def test_recipes_scopes_both_halves_and_their_counts(self):
        for transport in TRANSPORTS:
            for actor in ('alice', 'bob', 'admin'):
                with self.subTest(transport=transport, actor=actor):
                    got = self.res[f'{transport}|{actor}|recipes']
                    history = [i['id'] for i in got['items'] if i['source'] == 'history']
                    jobs = [i['job_id'] for i in got['items'] if i['source'] == 'job']
                    self.assertEqual(set(history), self.expected_history(actor))
                    self.assertEqual(set(jobs), self.expected_jobs(actor))
                    self.assertEqual(len(history) + len(jobs), len(got['items']))
                    self.assertEqual(got['totals'], [len(got['items'])])
                    self.assertEqual(got['cc'], 'private, no-store')

    def test_recipes_failed_and_search_stay_scoped_and_counted(self):
        for transport in TRANSPORTS:
            for actor in ('alice', 'bob', 'admin'):
                for variant in ('failed', 'search'):
                    with self.subTest(transport=transport, actor=actor, variant=variant):
                        got = self.res[f'{transport}|{actor}|recipes {variant}']
                        history = {i['id'] for i in got['items'] if i['source'] == 'history'}
                        jobs = {i['job_id'] for i in got['items'] if i['source'] == 'job'}
                        self.assertLessEqual(history, self.expected_history(actor))
                        self.assertLessEqual(jobs, self.expected_jobs(actor))
                        self.assertEqual(got['totals'], [len(got['items'])])
                        if variant == 'failed':
                            self.assertTrue(all(i['status'] == 'failed' for i in got['items']))
                        else:
                            self.assertEqual(history, self.expected_history(actor, 'search'))

    def test_recipes_status_filters_stay_consistent_with_the_count(self):
        for transport in TRANSPORTS:
            for actor in ('alice', 'admin'):
                with self.subTest(transport=transport, actor=actor):
                    ok = self.res[f'{transport}|{actor}|recipes success']
                    self.assertEqual({i['id'] for i in ok['items']},
                                     self.expected_history(actor, 'success'))
                    self.assertEqual(ok['totals'], [len(ok['items'])])
                    cancelled = self.res[f'{transport}|{actor}|recipes cancelled']
                    self.assertEqual({i['job_id'] for i in cancelled['items']},
                                     self.expected_jobs(actor))
                    self.assertEqual(cancelled['totals'], [len(cancelled['items'])])

    def test_can_manage_and_no_stored_owner(self):
        ids = self.res['ids']
        for transport in TRANSPORTS:
            for actor in ('alice', 'bob', 'admin'):
                for variant in ('history', 'recipes'):
                    with self.subTest(transport=transport, actor=actor, variant=variant):
                        for item in self.res[f'{transport}|{actor}|{variant}']['items']:
                            self.assertFalse(item['has_owner'])
                            if item['source'] == 'job':
                                self.assertIs(item['can_manage'], True)
                            elif item['id'] in ids['legacy']:
                                self.assertIs(item['can_manage'], actor == 'admin')
                            else:
                                self.assertIs(item['can_manage'], True)


class TestBulkDelete(_Base):
    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            for transport, make in TRANSPORTS.items():
                for actor in ('alice', 'admin'):
                    client, headers = make(actor)
                    key = f'{transport}|{actor}'
                    with section(key):
                        a1, a2 = entry('alice'), entry('alice')
                        b1, legacy = entry('bob'), entry(None)
                        aj, bj, nj = job('alice'), job('bob'), job(None)
                        r = client.post('/api/history/bulk-delete', headers=headers, json={
                            'history_ids': [a1, a1, a2, b1, legacy, MISSING,
                                            'junk', True, 1.5, -1, str(a2)],
                            'job_ids': [aj, aj, bj, 'nope', nj],
                        })
                        out[key] = {
                            'status': r.status_code,
                            'body': r.get_json(),
                            'left': {
                                'a1': history_url(a1) is not None,
                                'a2': history_url(a2) is not None,
                                'b1': history_url(b1) is not None,
                                'legacy': history_url(legacy) is not None,
                                'aj': database.get_job(aj) is not None,
                                'bj': database.get_job(bj) is not None,
                                'nj': database.get_job(nj) is not None,
                            },
                        }
                    with section(key + '|bad'):
                        out[key + '|not a list'] = client.post(
                            '/api/history/bulk-delete', headers=headers,
                            json={'history_ids': 5}).status_code
                        out[key + '|empty'] = client.post(
                            '/api/history/bulk-delete', headers=headers,
                            json={'history_ids': []}).status_code
            emit(**out)
        """)

    def test_no_section_failed(self):
        self.assertNoSectionErrors()

    def test_non_admin_counts_only_what_it_deleted(self):
        for transport in TRANSPORTS:
            with self.subTest(transport=transport):
                rec = self.res[f'{transport}|alice']
                self.assertEqual(rec['status'], 200)
                self.assertEqual(rec['body'], {
                    'status': 'deleted', 'deleted_count': 4,
                    'deleted_history': 2, 'deleted_jobs': 2,
                })
                self.assertEqual(rec['left'], {
                    'a1': False, 'a2': False, 'b1': True, 'legacy': True,
                    # Ownerless jobs keep their existing rule: anyone may delete them.
                    'aj': False, 'bj': True, 'nj': False,
                })

    def test_admin_deletes_any_entry(self):
        for transport in TRANSPORTS:
            with self.subTest(transport=transport):
                rec = self.res[f'{transport}|admin']
                self.assertEqual(rec['body'], {
                    'status': 'deleted', 'deleted_count': 7,
                    'deleted_history': 4, 'deleted_jobs': 3,
                })
                self.assertFalse(any(rec['left'].values()))

    def test_bad_requests(self):
        for transport in TRANSPORTS:
            for actor in ACTORS:
                with self.subTest(transport=transport, actor=actor):
                    self.assertEqual(self.res[f'{transport}|{actor}|not a list'], 400)
                    self.assertEqual(self.res[f'{transport}|{actor}|empty'], 400)


class TestDeleteTakesTheJob(_Base):
    """Deleting an entry removes its finished job, or Tasks lists the job again."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            def set_status(hid, status):
                with database.get_db() as conn:
                    conn.execute('UPDATE recipe_jobs SET status = ? WHERE id ='
                                 ' (SELECT job_id FROM recipe_history WHERE id = ?)',
                                 (status, hid))
                    conn.commit()

            def job_of(hid):
                return scalar('SELECT job_id FROM recipe_history WHERE id = ?', hid)

            def has_job(job_id):
                return scalar('SELECT COUNT(*) FROM recipe_jobs WHERE id = ?', job_id) == 1

            def recent(client, headers):
                body = client.get('/api/tasks?state=all', headers=headers).get_json()
                return {t['id'] for t in body['tasks']}

            for transport, make in TRANSPORTS.items():
                client, headers = make('alice')
                key = transport
                with section(key + '|single'):
                    res = {}
                    for status in ('failed', 'completed', 'cancelled', 'expired',
                                   'queued', 'running', 'awaiting_approval', 'uploading'):
                        hid = entry('alice', 'failed')
                        set_status(hid, status)
                        jid = job_of(hid)
                        r = client.delete(f'/api/history/{hid}', headers=headers)
                        res[status] = {
                            'status': r.status_code, 'body': r.get_json(),
                            'entry': history_url(hid) is not None, 'job': has_job(jid),
                            'listed': jid in recent(client, headers),
                        }
                    hid = entry('bob', 'failed')
                    jid = job_of(hid)
                    r = client.delete(f'/api/history/{hid}', headers=headers)
                    res['bob'] = {'status': r.status_code,
                                  'entry': history_url(hid) is not None, 'job': has_job(jid)}
                    # An entry pointing at someone else's job never takes that job.
                    mine, theirs = entry('alice', 'failed'), job('bob', 'failed')
                    with database.get_db() as conn:
                        conn.execute('UPDATE recipe_history SET job_id = ? WHERE id = ?',
                                     (theirs, mine))
                        conn.commit()
                    r = client.delete(f'/api/history/{mine}', headers=headers)
                    res['foreign_job'] = {'status': r.status_code,
                                          'entry': history_url(mine) is not None,
                                          'job': has_job(theirs)}
                    out[key + '|single'] = res
                with section(key + '|bulk'):
                    done, ok, run_ = entry('alice', 'failed'), entry('alice'), entry('alice', 'failed')
                    set_status(run_, 'running')
                    bob, legacy = entry('bob', 'failed'), entry(None, 'failed')
                    jobs = {n: job_of(h) for n, h in
                            (('done', done), ('ok', ok), ('run', run_), ('bob', bob),
                             ('legacy', legacy))}
                    r = client.post('/api/history/bulk-delete', headers=headers, json={
                        'history_ids': [done, ok, run_, bob, legacy]})
                    listed = recent(client, headers)
                    out[key + '|bulk'] = {
                        'body': r.get_json(),
                        'entries': {n: history_url(h) is not None for n, h in
                                    (('done', done), ('ok', ok), ('run', run_),
                                     ('bob', bob), ('legacy', legacy))},
                        'jobs': {n: has_job(j) for n, j in jobs.items()},
                        'listed': sorted(n for n, j in jobs.items() if j in listed),
                    }
            client, headers = cookie('admin')
            with section('admin'):
                bob, legacy = entry('bob', 'failed'), entry(None, 'failed')
                jobs = [job_of(bob), job_of(legacy)]
                r = client.post('/api/history/bulk-delete', headers=headers,
                                json={'history_ids': [bob, legacy]})
                out['admin'] = {'body': r.get_json(),
                                'jobs': [has_job(j) for j in jobs]}
            emit(**out)
        """)

    def test_no_section_failed(self):
        self.assertNoSectionErrors()

    def test_single_delete_takes_a_finished_job(self):
        for transport in TRANSPORTS:
            for status in ('failed', 'completed', 'cancelled', 'expired'):
                with self.subTest(transport=transport, status=status):
                    rec = self.res[f'{transport}|single'][status]
                    self.assertEqual(rec['status'], 200)
                    self.assertEqual(
                        (rec['entry'], rec['job'], rec['listed']), (False, False, False))

    def test_single_delete_refuses_while_the_job_is_active(self):
        for transport in TRANSPORTS:
            for status in ('queued', 'running', 'awaiting_approval', 'uploading'):
                with self.subTest(transport=transport, status=status):
                    rec = self.res[f'{transport}|single'][status]
                    self.assertEqual(rec['status'], 409)
                    self.assertEqual(rec['body']['code'], 'task_active')
                    self.assertEqual((rec['entry'], rec['job']), (True, True))

    def test_other_users_rows_are_untouched(self):
        for transport in TRANSPORTS:
            with self.subTest(transport=transport):
                res = self.res[f'{transport}|single']
                self.assertEqual(res['bob'], {'status': 404, 'entry': True, 'job': True})
                self.assertEqual(res['foreign_job'],
                                 {'status': 200, 'entry': False, 'job': True})

    def test_bulk_delete_takes_finished_jobs_and_skips_active_ones(self):
        for transport in TRANSPORTS:
            with self.subTest(transport=transport):
                rec = self.res[f'{transport}|bulk']
                self.assertEqual(rec['body'], {'status': 'deleted', 'deleted_count': 2,
                                               'deleted_history': 2, 'deleted_jobs': 0})
                self.assertEqual(rec['entries'], {'done': False, 'ok': False, 'run': True,
                                                  'bob': True, 'legacy': True})
                self.assertEqual(rec['jobs'], {'done': False, 'ok': False, 'run': True,
                                               'bob': True, 'legacy': True})
                # Alice's own task list shows only the job still running.
                self.assertIn('run', rec['listed'])
                self.assertNotIn('done', rec['listed'])
                self.assertNotIn('ok', rec['listed'])

    def test_admin_bulk_delete_takes_any_owners_finished_job(self):
        rec = self.res['admin']
        self.assertEqual(rec['body']['deleted_history'], 2)
        self.assertEqual(rec['jobs'], [False, False])


class TestRetryInput(_Base):
    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            BAD = {'text': 'abc', 'true': True, 'false': False, 'fraction': 1.5,
                   'float': 2.0, 'zero': 0, 'negative': -3, 'overflow': 2 ** 63,
                   'empty': '', 'list': [1], 'object': {'a': 1}, 'signed': '+4',
                   'unicode digits': '\\u0661'}
            for transport, make in TRANSPORTS.items():
                client, headers = make('alice')
                key = f'{transport}'
                with section(key):
                    own = entry('alice', 'failed')
                    for name, raw in BAD.items():
                        starts = len(calls['start'])
                        r = client.post('/api/jobs/retry', headers=headers,
                                        json={'history_id': raw, 'url': 'https://example.com/x'})
                        out[f'{key}|bad|{name}'] = (r.status_code, len(calls['start']) - starts)

                    def retry(payload):
                        starts = len(calls['start'])
                        r = client.post('/api/jobs/retry', headers=headers, json=payload)
                        body = r.get_json()
                        rec = {'status': r.status_code, 'starts': len(calls['start']) - starts}
                        if r.status_code == 200:
                            row = database.get_job(body['job_id'])
                            rec.update(owner=row['user_id'], link=row['retry_from_history_id'],
                                       priority=row['queue_priority'], url=body['url'],
                                       auto_start=body['auto_start'])
                        return rec

                    out[key + '|url only'] = retry({'url': 'https://example.com/plain'})
                    out[key + '|null id'] = retry({'url': 'https://example.com/plain',
                                                   'history_id': None})
                    out[key + '|nothing'] = retry({})
                    out[key + '|numeric string'] = dict(retry({'history_id': str(own)}), own=own)
                    out[key + '|max missing'] = retry({'history_id': 2 ** 63 - 1})
            emit(**out)
        """)

    def test_no_section_failed(self):
        self.assertNoSectionErrors()

    def test_junk_ids_are_rejected_without_starting_a_job(self):
        names = ('text', 'true', 'false', 'fraction', 'float', 'zero', 'negative',
                 'overflow', 'empty', 'list', 'object', 'signed', 'unicode digits')
        for transport in TRANSPORTS:
            for name in names:
                with self.subTest(transport=transport, value=name):
                    self.assertEqual(self.res[f'{transport}|bad|{name}'], [400, 0])

    def test_url_only_retry(self):
        for transport in TRANSPORTS:
            for case in ('url only', 'null id'):
                with self.subTest(transport=transport, case=case):
                    rec = self.res[f'{transport}|{case}']
                    self.assertEqual(rec['status'], 200)
                    self.assertEqual(rec['starts'], 1)
                    self.assertEqual(rec['owner'], 'alice')
                    self.assertIsNone(rec['link'])
                    self.assertEqual(rec['priority'], 1)
                    self.assertEqual(rec['url'], 'https://example.com/plain')
                    self.assertIs(rec['auto_start'], True)

    def test_other_cases(self):
        for transport in TRANSPORTS:
            with self.subTest(transport=transport):
                self.assertEqual(self.res[f'{transport}|nothing'], {'status': 400, 'starts': 0})
                numeric = self.res[f'{transport}|numeric string']
                self.assertEqual((numeric['status'], numeric['link']), (200, numeric['own']))
                self.assertEqual(self.res[f'{transport}|max missing'],
                                 {'status': 404, 'starts': 0})


class TestJobDetailTemplate(_Base):
    """The legacy server-rendered /jobs/<id> page; the SPA shell path is unchanged."""

    @classmethod
    def setUpClass(cls):
        cls.res = _run_app("""
            import os, tempfile
            jobs = {'alice': job('alice'), 'bob': job('bob'), 'legacy': job(None),
                    'missing': 'no-such-job'}
            spa = tempfile.mkdtemp()
            with open(os.path.join(spa, 'index.html'), 'w') as fh:
                fh.write('<html>spa shell</html>')
            for transport, make in TRANSPORTS.items():
                for actor in ('alice', 'admin'):
                    client, headers = make(actor)
                    key = f'{transport}|{actor}'
                    with section(key):
                        app_module.FRONTEND_DIST = os.path.join(spa, 'absent')
                        for target, job_id in jobs.items():
                            r = client.get(f'/jobs/{job_id}', headers=headers)
                            out[f'{key}|template|{target}'] = r.status_code
                        app_module.FRONTEND_DIST = spa
                        r = client.get(f"/jobs/{jobs['bob']}", headers=headers)
                        out[f'{key}|spa'] = [r.status_code, b'spa shell' in r.data]
            emit(**out)
        """)

    def test_no_section_failed(self):
        self.assertNoSectionErrors()

    def test_template_path_is_scoped(self):
        visible = {'alice': {'alice', 'legacy'}, 'admin': {'alice', 'bob', 'legacy'}}
        for transport in TRANSPORTS:
            for actor in ACTORS:
                for target in TARGETS:
                    with self.subTest(transport=transport, actor=actor, target=target):
                        status = self.res[f'{transport}|{actor}|template|{target}']
                        self.assertEqual(status, 200 if target in visible[actor] else 404)

    def test_spa_shell_is_unchanged(self):
        for transport in TRANSPORTS:
            for actor in ACTORS:
                with self.subTest(transport=transport, actor=actor):
                    self.assertEqual(self.res[f'{transport}|{actor}|spa'], [200, True])


class TestScopedHelpers(unittest.TestCase):
    """The database helpers on their own: missing identity, allowlist, visibility."""

    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent("""
            import traceback
            import database
            out = {'errors': {}}

            def make(owner, url, status='success'):
                job_id = database.create_job(url, user_id=owner)
                return job_id, database.create_history_entry(
                    job_id, url, None, None, None, None, None, status, user_id=owner)

            def ids(**scope):
                return sorted(h['id'] for h in database.get_history(limit=500, **scope))

            def run(name, fn):
                try:
                    out[name] = fn()
                except Exception:
                    out['errors'][name] = traceback.format_exc()

            def visible_after_job_purge():
                job_id, hid = make('alice', 'https://e.com/purge')
                database.delete_job(job_id)
                return {
                    'alice': hid in ids(user_id='alice', is_admin=False),
                    'alice_manages': database.get_history_entry(
                        hid, user_id='alice', is_admin=False, mode='write') is not None,
                    'bob': hid in ids(user_id='bob', is_admin=False),
                }
            run('purge', visible_after_job_purge)

            def missing_identity():
                _, hid = make(None, 'https://e.com/anon')
                database.create_job('https://e.com/anon-job', user_id=None)
                res = {}
                for label, uid in (('none', None), ('empty', '')):
                    for admin in (False, True):
                        scope = {'user_id': uid, 'is_admin': admin}
                        res[f'{label}|{admin}'] = {
                            'filter': list(database._history_owner_filter(
                                uid, admin, mode='read')),
                            'list': ids(**scope),
                            'count': database.get_history_count(**scope),
                            'entry': database.get_history_entry(hid, mode='read', **scope),
                            'delete': database.delete_history_entry(hid, **scope),
                            'bulk': database.delete_history_entries_bulk([hid], **scope),
                            'combined': len(database.get_combined_history_and_jobs(
                                limit=500, **scope)),
                            'combined_count': database.get_combined_history_and_jobs_count(
                                **scope),
                        }
                return res
            run('missing', missing_identity)

            def unknown_column_or_mode():
                res = {}
                for kw in ({'mode': 'read', 'column': 'id'}, {'mode': 'admin'}):
                    try:
                        database._history_owner_filter('alice', False, **kw)
                        res[str(kw)] = 'accepted'
                    except ValueError:
                        res[str(kw)] = 'rejected'
                return res
            run('allowlist', unknown_column_or_mode)

            def reused_username_sees_none_of_the_old_history():
                database.create_local_user('carol', 'x', is_admin=False)
                _, mine = make('carol', 'https://e.com/carol')
                _, legacy = make(None, 'https://e.com/legacy-c')
                database.delete_user('carol')
                database.create_local_user('carol', 'y', is_admin=False)
                visible = ids(user_id='carol', is_admin=False)
                return {'old': mine in visible, 'legacy': legacy in visible}
            run('reuse', reused_username_sees_none_of_the_old_history)

            def superseded_entries_take_their_finished_jobs():
                database.create_local_user('root', 'x', is_admin=True)

                def failed(owner, url, finish=True):
                    job_id = database.create_job(url, user_id=owner)
                    if finish:
                        database.fail_job(job_id, 'boom')
                    hid = database.create_history_entry(
                        job_id, url, None, None, None, None, None, 'failed',
                        error_message='boom', user_id=owner)
                    return job_id, hid

                def jobs_left(*job_ids):
                    with database.get_db() as conn:
                        return [conn.execute('SELECT COUNT(*) FROM recipe_jobs WHERE id = ?',
                                             (j,)).fetchone()[0] == 1 for j in job_ids]

                res = {}
                # A new failure for the URL replaces the old one, job and all.
                old, _ = failed('alice', 'https://e.com/s1')
                new, _ = failed('alice', 'https://e.com/s1', finish=False)
                res['refail'] = jobs_left(old, new)
                # A success removes the failure; a still-active old job stays.
                done, _ = failed('alice', 'https://e.com/s2')
                busy, _ = failed('alice', 'https://e.com/s2', finish=False)
                ok, _ = make('alice', 'https://e.com/s2')
                res['success'] = jobs_left(done, busy, ok)
                # An admin's retry takes the retried entry's job, whoever owns it.
                for owner in ('bob', None):
                    theirs, hid = failed(owner, f'https://e.com/s3-{owner}')
                    retry = database.create_job(f'https://e.com/s3-{owner}',
                                                retry_from_history_id=hid, user_id='root')
                    database.create_history_entry(
                        retry, f'https://e.com/s3-{owner}', None, None, None, None, None,
                        'success', user_id='root')
                    res[f'retry|{owner}'] = jobs_left(theirs, retry)
                return res
            run('superseded', superseded_entries_take_their_finished_jobs)
            emit(**out)
        """)))

    def test_no_case_failed(self):
        self.assertEqual(self.res['errors'], {}, '\n'.join(self.res['errors'].values()))

    def test_superseded_entries_take_only_their_finished_jobs(self):
        self.assertEqual(self.res['superseded'], {
            'refail': [False, True], 'success': [False, True, True],
            'retry|bob': [False, True], 'retry|None': [False, True]})

    def test_history_stays_with_its_owner_after_a_job_purge(self):
        self.assertEqual(self.res['purge'], {'alice': True, 'alice_manages': True, 'bob': False})

    def test_missing_identity_matches_nothing(self):
        for key, rec in self.res['missing'].items():
            with self.subTest(scope=key):
                self.assertEqual(rec, {
                    'filter': [' AND 0', []], 'list': [], 'count': 0, 'entry': None,
                    'delete': False, 'bulk': 0, 'combined': 0, 'combined_count': 0,
                })

    def test_owner_column_and_mode_come_from_an_allowlist(self):
        self.assertEqual(set(self.res['allowlist'].values()), {'rejected'})

    def test_reused_username_does_not_inherit_history(self):
        self.assertEqual(self.res['reuse'], {'old': False, 'legacy': True})


if __name__ == '__main__':
    unittest.main()
