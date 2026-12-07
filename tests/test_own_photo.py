"""The user's own photo as an image choice when approving an import.

POST /api/pending-uploads/<id>/image adds it beside the video frames; the
upload then uses it like any other choice.
"""

import sys
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app_harness import result as _result, run as _run  # noqa: E402


_SETUP = textwrap.dedent("""
    import io, os, tempfile
    from PIL import Image
    from app import app
    from database import create_local_user, get_pending_upload, add_pending_upload_candidate
    from job_manager import RUNNING, QUEUED, get_job_manager

    create_local_user('owner', 'hash', is_admin=False)
    create_local_user('other', 'hash', is_admin=False)

    def client_for(user):
        client = app.test_client()
        with client.session_transaction() as session:
            session['user'] = user
            session['is_admin'] = False
        return client

    def png(size=(40, 30)):
        out = io.BytesIO()
        Image.new('RGB', size, (200, 80, 40)).save(out, format='PNG')
        return out.getvalue()

    def frame():
        fd, path = tempfile.mkstemp(suffix='.jpg')
        with os.fdopen(fd, 'wb') as fh:
            Image.new('RGB', (8, 8)).save(fh, format='JPEG')
        return path

    def pending(user, image_path=None, candidates=()):
        jm = get_job_manager()
        job_id = jm.create_new_job('https://example.com/v', user_id=user)
        jm.transition(job_id, RUNNING, expected_old=QUEUED)
        return jm.open_approval(job_id, {'name': 'Soup'}, image_path, list(candidates), 'mealie')

    def send(client, upload_id, data, name='photo.png'):
        return client.post(f'/api/pending-uploads/{upload_id}/image',
                           data={'image': (io.BytesIO(data), name)},
                           content_type='multipart/form-data')
""")


class OwnPhotoTests(unittest.TestCase):
    def test_photo_joins_the_choices_and_is_what_the_upload_uses(self):
        out = _result(_run(_SETUP + textwrap.dedent("""
            owner = client_for('owner')
            upload_id = pending('owner', candidates=[frame(), frame()])
            resp = send(owner, upload_id, png())
            body = resp.get_json()
            stored = get_pending_upload(upload_id)['image_candidates']
            listed = owner.get(f'/api/pending-uploads/{upload_id}').get_json()['candidate_images']
            with open(stored[2], 'rb') as fh:
                head = fh.read(3)
            from config import DATA_DIR
            job_dir = os.path.join(DATA_DIR, 'artifacts', get_pending_upload(upload_id)['job_id'])
            emit(in_job_dir=os.path.dirname(stored[2]) == job_dir, status=resp.status_code, index=body['index'], is_best=body['is_best'],
                 path_ok=stored[2] == body['path'], count=len(stored),
                 listed=[c['index'] for c in listed], jpeg=head == b'\\xff\\xd8\\xff')
        """)))
        self.assertEqual(out['status'], 201, out)
        self.assertEqual(out['index'], 2)
        self.assertFalse(out['is_best'])
        self.assertTrue(out['path_ok'])
        self.assertEqual(out['count'], 3)
        self.assertEqual(out['listed'], [0, 1, 2])
        self.assertTrue(out['jpeg'], 'stored re-encoded as JPEG')
        self.assertTrue(out['in_job_dir'], 'kept and pruned with the job, like the frames')

    def test_a_single_page_image_stays_choice_zero(self):
        out = _result(_run(_SETUP + textwrap.dedent("""
            page_image = frame()
            upload_id = pending('owner', image_path=page_image)
            resp = send(client_for('owner'), upload_id, png())
            stored = get_pending_upload(upload_id)['image_candidates']
            row = get_pending_upload(upload_id)
            emit(index=resp.get_json()['index'], first_is_page=stored[0] == row['image_path'],
                 count=len(stored))
        """)))
        self.assertEqual(out['index'], 1)
        self.assertTrue(out['first_is_page'])
        self.assertEqual(out['count'], 2)

    def test_refuses_non_images_missing_files_and_other_peoples_uploads(self):
        out = _result(_run(_SETUP + textwrap.dedent("""
            owner = client_for('owner')
            upload_id = pending('owner', candidates=[frame()])
            not_image = send(owner, upload_id, b'<html>not a photo</html>', 'x.png')
            missing = owner.post(f'/api/pending-uploads/{upload_id}/image', data={},
                                 content_type='multipart/form-data')
            foreign = send(client_for('other'), upload_id, png())
            unknown = send(owner, 'no-such-upload', png())
            emit(not_image=not_image.status_code, missing=missing.status_code,
                 foreign=foreign.status_code, unknown=unknown.status_code,
                 codes=[r.get_json().get('code') for r in (not_image, missing, foreign, unknown)],
                 count=len(get_pending_upload(upload_id)['image_candidates']))
        """)))
        self.assertEqual(out['not_image'], 400, out)
        self.assertEqual(out['missing'], 400, out)
        self.assertEqual(out['foreign'], 404, out)
        self.assertEqual(out['unknown'], 404, out)
        self.assertEqual(out['codes'], ['invalid_image', 'no_image', 'upload_not_pending', 'upload_not_pending'])
        self.assertEqual(out['count'], 1, 'nothing was added')

    def test_no_photos_after_approval_or_past_the_cap(self):
        out = _result(_run(_SETUP + textwrap.dedent("""
            from database import MAX_IMAGE_CANDIDATES
            owner = client_for('owner')
            full = pending('owner', candidates=[frame() for _ in range(MAX_IMAGE_CANDIDATES)])
            over_cap = send(owner, full, png())
            done = pending('owner', candidates=[frame()])
            get_job_manager()._resume_func = None
            owner.post(f'/api/pending-uploads/{done}/confirm', json={})
            after_confirm = send(owner, done, png())
            emit(over_cap=over_cap.status_code, after_confirm=after_confirm.status_code,
                 codes=[over_cap.get_json()['code'], after_confirm.get_json()['code']],
                 direct=add_pending_upload_candidate(done, '/tmp/x.jpg'))
        """)))
        self.assertEqual(out['over_cap'], 409, out)
        self.assertEqual(out['after_confirm'], 404, out)
        self.assertEqual(out['codes'], ['too_many_photos', 'upload_not_pending'])
        self.assertIsNone(out['direct'])

    def test_a_confirm_between_the_check_and_the_insert_answers_not_pending(self):
        out = _result(_run(_SETUP + textwrap.dedent("""
            import app as app_module
            import database
            owner = client_for('owner')
            upload_id = pending('owner', candidates=[frame()])
            real = app_module.add_pending_upload_candidate
            def confirm_first(uid, path):
                database.confirm_pending_upload(uid)
                return real(uid, path)
            app_module.add_pending_upload_candidate = confirm_first
            resp = send(owner, upload_id, png())
            from config import DATA_DIR
            job_dir = os.path.join(DATA_DIR, 'artifacts', get_pending_upload(upload_id)['job_id'])
            left = [n for n in os.listdir(job_dir) if n.startswith('own-')] if os.path.isdir(job_dir) else []
            emit(status=resp.status_code, code=resp.get_json()['code'], left=left)
        """)))
        self.assertEqual(out['status'], 404, out)
        self.assertEqual(out['code'], 'upload_not_pending')
        self.assertEqual(out['left'], [], 'the unused photo is removed')


if __name__ == '__main__':
    unittest.main()
