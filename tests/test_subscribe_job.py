"""subscribe_job must accept the payload the current UI actually sends.

The SPA emits the job id as a string. Older pages emit {"job_id": "..."}.
Calling .get on the string raised AttributeError and dropped the subscription
(issue #65).
"""

import sys
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app_harness import result as _result, run as _run  # noqa: E402


class SubscribeJobPayloadTests(unittest.TestCase):
    def test_string_and_object_payloads_both_subscribe(self):
        script = textwrap.dedent("""
            from app import app, socketio
            from database import create_job, create_local_user

            create_local_user('tester', 'hash', is_admin=True)
            job_id = create_job('https://example.com/watch', user_id='tester')

            client = app.test_client()
            with client.session_transaction() as session:
                session['user'] = 'tester'
                session['is_admin'] = True
            sio = socketio.test_client(app, flask_test_client=client)
            sio.get_received()

            sio.emit('subscribe_job', job_id)
            as_string = sio.get_received()

            sio.emit('unsubscribe_job', job_id)
            unsubscribed = sio.get_received()

            sio.emit('subscribe_job', {'job_id': job_id})
            as_object = sio.get_received()

            sio.emit('subscribe_job', 12)
            ignored = sio.get_received()

            def names(events):
                return [event['name'] for event in events]

            emit(
                connected=sio.is_connected(),
                job_id=job_id,
                as_string=names(as_string),
                string_job=(as_string[0].get('args') or [{}])[0].get('job_id') if as_string else None,
                unsubscribed=names(unsubscribed),
                as_object=names(as_object),
                ignored=names(ignored),
            )
        """)
        out = _result(_run(script))
        self.assertTrue(out['connected'], out)
        self.assertEqual(out['as_string'], ['subscribed'], out)
        self.assertEqual(out['string_job'], out['job_id'], out)
        self.assertEqual(out['unsubscribed'], ['unsubscribed'], out)
        self.assertEqual(out['as_object'], ['subscribed'], out)
        self.assertEqual(out['ignored'], [], out)

    def test_upload_handlers_ignore_non_object_payloads(self):
        script = textwrap.dedent("""
            from app import app, socketio
            from database import create_local_user

            create_local_user('tester', 'hash', is_admin=True)

            client = app.test_client()
            with client.session_transaction() as session:
                session['user'] = 'tester'
                session['is_admin'] = True
            sio = socketio.test_client(app, flask_test_client=client)
            sio.get_received()

            for event in ('confirm_upload', 'cancel_upload'):
                sio.emit(event, 'some-upload-id')
                sio.emit(event, 12)

            emit(
                connected=sio.is_connected(),
                received=[event['name'] for event in sio.get_received()],
            )
        """)
        out = _result(_run(script))
        self.assertTrue(out['connected'], out)
        self.assertEqual(out['received'], [], out)


class AdminWatcherRoleTests(unittest.TestCase):
    def test_a_demoted_admin_stops_getting_another_accounts_job_events(self):
        # PAR-053 review: the role is checked at subscribe time; an admin who
        # loses it must not keep receiving a foreign job's room events.
        script = textwrap.dedent("""
            from app import app, socketio
            from database import create_job, create_local_user, get_db

            create_local_user('owner', 'hash', is_admin=False)
            create_local_user('boss', 'hash', is_admin=True)
            create_local_user('other', 'hash', is_admin=True)
            job_id = create_job('https://example.com/watch', user_id='owner')

            def socket_for(name):
                client = app.test_client()
                with client.session_transaction() as session:
                    session['user'] = name
                sio = socketio.test_client(app, flask_test_client=client)
                sio.get_received()
                sio.emit('subscribe_job', job_id)
                sio.get_received()
                return sio

            owner, boss = socket_for('owner'), socket_for('boss')

            def got(sio):
                return [e['name'] for e in sio.get_received() if e['name'] == 'job_update']

            socketio.emit('job_update', {'job_id': job_id}, room=f'job_{job_id}')
            before = [got(owner), got(boss)]

            with get_db() as conn:
                conn.execute("UPDATE users SET is_admin = 0 WHERE username = 'boss'")
                conn.commit()
            socketio.emit('job_update', {'job_id': job_id}, room=f'job_{job_id}')
            after = [got(owner), got(boss)]

            emit(before=before, after=after, boss_connected=boss.is_connected())
        """)
        out = _result(_run(script))
        self.assertEqual(out['before'], [['job_update'], ['job_update']], out)
        self.assertEqual(out['after'], [['job_update'], []], out)
        self.assertTrue(out['boss_connected'], out)
