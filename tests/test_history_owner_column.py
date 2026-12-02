"""recipe_history gets an owner: schema, backfill, write path and account deletion.

Each class forks via app_harness so it gets its own DATA_DIR, and so the
upgrade case can lay down an old-shape database before `database` is imported.
"""

import os
import sys
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app_harness import result as _result, run as _run  # noqa: E402

# recipe_history as init_db created it before the owner column existed.
_HISTORY_COLUMNS = ' '.join(line.strip() for line in """
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    url TEXT NOT NULL,
    video_title TEXT,
    recipe_name TEXT,
    recipe_data TEXT,
    thumbnail_path TEXT,
    thumbnail_data TEXT,
    status TEXT NOT NULL,
    error_message TEXT,
    output_target TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (job_id) REFERENCES recipe_jobs(id)
""".splitlines())


def _run_parts(*parts: str):
    # Dedented one by one: the parts are indented differently.
    return _run('\n'.join(textwrap.dedent(part) for part in parts))


_SCHEMA_PROBE = """
    def schema(path):
        conn = sqlite3.connect(path)
        cols = [list(r)[1:] for r in conn.execute('PRAGMA table_info(recipe_history)')]
        idx = sorted(r[1] for r in conn.execute('PRAGMA index_list(recipe_history)'))
        idx_cols = [r[2] for r in conn.execute(
            'PRAGMA index_info(idx_recipe_history_owner_url)')]
        conn.close()
        return {'cols': cols, 'idx': idx, 'idx_cols': idx_cols}
"""


class TestSchema(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.fresh = _run_parts("""
            import sqlite3
            import database
        """, _SCHEMA_PROBE, """
            first = schema(database.DB_FILE)
            database.init_db()
            emit(first=first, second=schema(database.DB_FILE))
        """)
        cls.upgraded = _run_parts("""
            import os, sqlite3
            path = os.path.join(os.environ['DATA_DIR'], 'pick-a-recipe.db')
            conn = sqlite3.connect(path)
            conn.executescript('''
                CREATE TABLE recipe_jobs (
                    id TEXT PRIMARY KEY, url TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending', progress INTEGER DEFAULT 0,
                    current_stage TEXT, stage_message TEXT, video_title TEXT,
                    error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, user_id TEXT);
                CREATE TABLE recipe_history (""" + _HISTORY_COLUMNS + """);
                INSERT INTO recipe_jobs (id, url, status, user_id) VALUES
                    ('ja', 'u-matched', 'completed', 'alice'),
                    ('jn', 'u-ownerless', 'completed', NULL),
                    ('jaf', 'u-dup', 'failed', 'alice'),
                    ('jbf', 'u-dup', 'failed', 'bob');
                INSERT INTO recipe_history (id, job_id, url, status) VALUES
                    (1, 'ja', 'u-matched', 'success'),
                    (2, 'gone', 'u-unmatched', 'success'),
                    (3, 'jn', 'u-ownerless', 'success'),
                    (4, NULL, 'u-nojob', 'failed'),
                    (10, 'jaf', 'u-dup', 'failed'),
                    (11, 'jaf', 'u-dup', 'failed'),
                    (12, 'jbf', 'u-dup', 'failed'),
                    (13, NULL, 'u-dup', 'failed'),
                    (14, NULL, 'u-dup', 'failed'),
                    (20, 'jaf', 'u-dup2', 'failed'),
                    (21, 'jaf', 'u-dup2', 'success'),
                    (30, 'ja', 'u-mixed', 'success'),
                    (31, 'jbf', 'u-mixed', 'failed'),
                    (40, 'jaf', 'u-later', 'success'),
                    (41, 'jaf', 'u-later', 'failed');
            ''')
            conn.commit()
            conn.close()

            import database
        """, _SCHEMA_PROBE, """
            def owners():
                with database.get_db() as c:
                    return {str(r[0]): r[1] for r in c.execute(
                        'SELECT id, user_id FROM recipe_history ORDER BY id')}

            first = owners()
            # A later boot must not adopt rows left ownerless on purpose, even
            # once a job with that id and an owner turns up.
            with database.get_db() as c:
                c.execute("INSERT INTO recipe_jobs (id, url, status, user_id) "
                          "VALUES ('gone', 'u-unmatched', 'completed', 'mallory')")
                c.execute("UPDATE recipe_jobs SET user_id = 'mallory' WHERE id = 'jn'")
                c.commit()
            # Rows the write path keeps (a later failure, another owner's
            # failure) must survive a later boot: the cleanup ran once.
            with database.get_db() as c:
                c.execute("INSERT INTO recipe_history (id, url, status, user_id) "
                          "VALUES (50, 'u-dup2', 'failed', 'alice')")
                c.commit()
            database.init_db()
            second = owners()
            emit(first=first, second={k: v for k, v in second.items() if k != '50'},
                 post_boot_kept=second.get('50'), schema=schema(database.DB_FILE))
        """)

    def test_fresh_database_gets_the_owner_column_and_index(self):
        out = _result(self.fresh)
        names = [c[0] for c in out['first']['cols']]
        self.assertEqual(names.count('user_id'), 1)
        self.assertIn('idx_recipe_history_owner_url', out['first']['idx'])
        self.assertEqual(out['first']['idx_cols'], ['user_id', 'url'])
        self.assertEqual(out['second'], out['first'])

    def test_upgraded_database_ends_up_identical_to_a_fresh_one(self):
        self.assertEqual(_result(self.upgraded)['schema'], _result(self.fresh)['first'])

    def test_backfill_and_one_time_cleanup(self):
        first = _result(self.upgraded)['first']
        self.assertEqual(first['1'], 'alice')      # matched
        self.assertIsNone(first['2'])              # job gone
        self.assertIsNone(first['3'])              # job had no owner
        self.assertIsNone(first['4'])              # no job at all
        # Newest failure per owner and URL survives; ownerless rows are kept.
        self.assertNotIn('10', first)
        self.assertEqual(first['11'], 'alice')
        self.assertEqual(first['12'], 'bob')
        self.assertIsNone(first['13'])
        self.assertIsNone(first['14'])
        # The same owner's success supersedes their failure.
        self.assertNotIn('20', first)
        self.assertEqual(first['21'], 'alice')
        # Another owner's success never removes bob's failure.
        self.assertEqual(first['31'], 'bob')
        # A failure after the same owner's success is kept, as at write time.
        self.assertEqual((first['40'], first['41']), ('alice', 'alice'))

    def test_repeated_startup_never_reassigns_ownerless_rows(self):
        out = _result(self.upgraded)
        self.assertEqual(out['second'], out['first'])

    def test_repeated_startup_does_not_rerun_the_cleanup(self):
        self.assertEqual(_result(self.upgraded)['post_boot_kept'], 'alice')


class TestOwnerWritePath(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent("""
            import traceback
            import database, job_manager
            out = {'errors': {}}

            def make(owner, url, status):
                job_id = database.create_job(url, user_id=owner)
                return job_id, database.create_history_entry(
                    job_id, url, None, None, None, None, None, status, user_id=owner)

            def owner_of(hid):
                with database.get_db() as conn:
                    row = conn.execute('SELECT user_id FROM recipe_history WHERE id = ?',
                                       (hid,)).fetchone()
                return ['present', row[0]] if row else ['gone', None]

            def all_ids():
                with database.get_db() as conn:
                    return {r[0] for r in conn.execute('SELECT id FROM recipe_history')}

            def run(name, fn):
                try:
                    out[name] = fn()
                except Exception:
                    out['errors'][name] = traceback.format_exc()

            def job_manager_records_the_owner():
                job_manager.notify_user = lambda *a, **k: None
                class _Socket:
                    def emit(self, *a, **k):
                        pass
                jm = job_manager.JobManager(_Socket())
                done = database.create_job('https://e.com/jm-ok', user_id='alice')
                jm.complete_job(done, {'name': 'Soup'}, None, 'mealie')
                failed = database.create_job('https://e.com/jm-fail', user_id='bob')
                jm.fail_job(failed, 'boom')
                legacy = database.create_job('https://e.com/jm-legacy', user_id=None)
                jm.fail_job(legacy, 'boom')
                with database.get_db() as conn:
                    return {r[0]: r[1] for r in conn.execute(
                        'SELECT job_id, user_id FROM recipe_history WHERE job_id IN (?, ?, ?)',
                        (done, failed, legacy))} == {done: 'alice', failed: 'bob', legacy: None}
            run('job_manager', job_manager_records_the_owner)

            def survives_job_purge():
                job_id, hid = make('alice', 'https://e.com/purge', 'success')
                database.delete_job(job_id)
                return owner_of(hid)
            run('purge', survives_job_purge)

            def cleanup_across_owners():
                url = 'https://e.com/shared'
                _, a_fail = make('alice', url, 'failed')
                _, b_fail = make('bob', url, 'failed')
                _, n_fail = make(None, url, 'failed')
                _, n_fail2 = make(None, url, 'failed')
                _, a_fail2 = make('alice', url, 'failed')
                after_retry = all_ids()
                _, a_ok = make('alice', url, 'success')
                after_success = all_ids()
                return {
                    'retry_replaced_only_alices': a_fail not in after_retry
                        and {b_fail, n_fail, n_fail2, a_fail2} <= after_retry,
                    'success_kept_others': a_fail2 not in after_success
                        and {b_fail, n_fail, n_fail2, a_ok} <= after_success,
                }
            run('cleanup', cleanup_across_owners)

            def deleted_or_reassigned_job_writes_nothing():
                url = 'https://e.com/raced'
                _, earlier = make('alice', url, 'failed')
                job_id = database.create_job(url, user_id='alice')
                database.delete_job(job_id)
                hid = database.create_history_entry(
                    job_id, url, None, None, None, None, None, 'failed', user_id='alice')
                alices = database.create_job(url, user_id='alice')
                hid2 = database.create_history_entry(
                    alices, url, None, None, None, None, None, 'failed', user_id='bob')
                return {'hid': hid, 'hid2': hid2, 'earlier_kept': earlier in all_ids()}
            run('raced', deleted_or_reassigned_job_writes_nothing)

            def account_deletion_then_reuse():
                database.create_local_user('carol', 'x', is_admin=False)
                _, mine = make('carol', 'https://e.com/carol', 'success')
                _, mine_failed = make('carol', 'https://e.com/carol2', 'failed')
                purged_job, purged = make('carol', 'https://e.com/carol3', 'success')
                with database.get_db() as conn:
                    conn.execute('DELETE FROM recipe_jobs WHERE id = ?', (purged_job,))
                    conn.commit()
                _, legacy = make(None, 'https://e.com/legacy-c', 'success')
                _, bobs = make('bob', 'https://e.com/bob-c', 'success')
                database.delete_user('carol')
                after = all_ids()
                database.create_local_user('carol', 'y', is_admin=False)
                with database.get_db() as conn:
                    owned = conn.execute(
                        "SELECT COUNT(*) FROM recipe_history WHERE user_id = 'carol'"
                    ).fetchone()[0]
                return {
                    'own_gone': not ({mine, mine_failed, purged} & after),
                    'legacy_kept': legacy in after,
                    'bobs_kept': bobs in after,
                    'owned_by_new_carol': owned,
                }
            run('reuse', account_deletion_then_reuse)
            emit(**out)
        """)))

    def test_no_case_failed(self):
        self.assertEqual(self.res['errors'], {}, '\n'.join(self.res['errors'].values()))

    def test_completed_and_failed_jobs_record_their_owner(self):
        self.assertIs(self.res['job_manager'], True)

    def test_history_survives_a_job_purge(self):
        self.assertEqual(self.res['purge'], ['present', 'alice'])

    def test_failure_cleanup_is_per_owner_and_spares_ownerless_rows(self):
        self.assertEqual(self.res['cleanup'], {
            'retry_replaced_only_alices': True, 'success_kept_others': True,
        })

    def test_no_row_for_a_deleted_or_reassigned_job(self):
        self.assertEqual(self.res['raced'], {'hid': None, 'hid2': None, 'earlier_kept': True})

    def test_account_deletion_removes_only_its_history(self):
        self.assertEqual(self.res['reuse'], {
            'own_gone': True, 'legacy_kept': True, 'bobs_kept': True,
            'owned_by_new_carol': 0,
        })


if __name__ == '__main__':
    unittest.main()


class TestRetrySupersedesItsSource(unittest.TestCase):
    """A successful retry removes the failed entry it was retried from.

    That is what lets an admin's retry clear another user's failure or a
    legacy ownerless one; a non-admin's job never removes someone else's row,
    even through a link written before history was scoped.
    """

    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run_parts("""
            import database, passwords
            database.claim_first_local_admin('boss', passwords.hash_password('a properly long passphrase'))
            database.create_local_user('alice', passwords.hash_password('a properly long passphrase'), is_admin=False)
            database.create_local_user('bob', passwords.hash_password('a properly long passphrase'), is_admin=False)

            def failed(owner, url):
                job = database.create_job(url, user_id=owner)
                return database.create_history_entry(
                    job, url, None, None, None, None, None, 'failed', 'boom', user_id=owner)

            def legacy(url):
                with database.get_db() as conn:
                    cur = conn.execute(
                        "INSERT INTO recipe_history (url, status) VALUES (?, 'failed')", (url,))
                    conn.commit()
                    return cur.lastrowid

            def retry(owner, source, url, status='success'):
                job = database.create_job(url, retry_from_history_id=source, user_id=owner)
                return database.create_history_entry(
                    job, url, None, 'R', None, None, None, status,
                    'again' if status == 'failed' else None, user_id=owner)

            def exists(hid):
                with database.get_db() as conn:
                    return conn.execute(
                        'SELECT 1 FROM recipe_history WHERE id = ?', (hid,)).fetchone() is not None

            bob_row = failed('bob', 'u-bob')
            retry('boss', bob_row, 'u-bob')
            legacy_row = legacy('u-legacy')
            retry('boss', legacy_row, 'u-legacy')
            bob_row2 = failed('bob', 'u-bob2')
            retry('alice', bob_row2, 'u-bob2')
            bob_row3 = failed('bob', 'u-bob3')
            retry('boss', bob_row3, 'u-bob3', status='failed')
            emit(admin_clears_other=not exists(bob_row),
                 admin_clears_legacy=not exists(legacy_row),
                 non_admin_link_kept=exists(bob_row2),
                 failed_retry_kept=exists(bob_row3))
        """))

    def test_admin_retry_clears_another_users_failure(self):
        self.assertTrue(self.res['admin_clears_other'])

    def test_admin_retry_clears_a_legacy_failure(self):
        self.assertTrue(self.res['admin_clears_legacy'])

    def test_non_admin_job_never_removes_someone_elses_row(self):
        self.assertTrue(self.res['non_admin_link_kept'])

    def test_a_failed_retry_leaves_the_source(self):
        self.assertTrue(self.res['failed_retry_kept'])
