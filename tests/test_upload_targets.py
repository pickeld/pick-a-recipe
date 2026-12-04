"""Upload targets with no URL or token are refused up front, and not offered.

Device QA: re-uploading to an unconfigured Mealie reached `requests` with an
empty base URL and answered 500 "Invalid URL '/api/recipes': No scheme
supplied". Now every path that picks a target checks it first:

- POST /api/history/<id>/reupload answers 400
  {"code": "target_not_configured", "target": ...} before any image or HTTP work;
- the pipeline and approval-resume uploads (upload_recipe_to_targets) report a
  readable failure for an enabled-but-unconfigured target;
- GET /api/me lists the targets that can be sent to (`upload_targets`).

Configured targets still upload, with the exporter's HTTP mocked.
"""

import os
import sys
import textwrap
import unittest

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

from app_harness import result as _result, run as _run  # noqa: E402

_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_SCRIPT = """
    import database, passwords
    import config as config_module
    import mealie, tandoor
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    PASSWORD = 'a properly long passphrase'
    database.claim_first_local_admin('admin', passwords.hash_password(PASSWORD))
    client = app.test_client()
    assert client.post('/auth/local/login',
                       json={'username': 'admin', 'password': PASSWORD}).status_code == 200

    http = []
    def fake(name):
        def create(self, recipe):
            http.append((name, 'create', self.base_url))
            return {'id': 7, 'slug': 'soup'}
        def image(self, rid, path):
            http.append((name, 'image', self.base_url))
            return True
        return create, image
    mealie.Mealie.create_recipe, mealie.Mealie.upload_image = fake('mealie')
    tandoor.Tandoor.create_recipe, tandoor.Tandoor.upload_image = fake('tandoor')

    images = []
    _resolve = app_module._resolve_history_image
    def _image(item):
        images.append(item['id'])
        return _resolve(item)
    app_module._resolve_history_image = _image

    job_id = database.create_job('https://example.com/v/1', user_id='admin')
    database.complete_job(job_id)
    hid = database.create_history_entry(
        job_id, 'https://example.com/v/1', 'Video', 'Soup', {'name': 'Soup'},
        None, None, 'success', output_target='Library', user_id='admin')

    def reupload(target):
        before_http, before_images = len(http), len(images)
        r = client.post(f'/api/history/{hid}/reupload', json={'target': target})
        return {'status': r.status_code, 'body': r.get_json(),
                'http': http[before_http:], 'images': len(images) - before_images}

    out = {}
    out['me_none'] = client.get('/api/me').get_json().get('upload_targets')
    out['mealie_none'] = reupload('mealie')
    out['tandoor_none'] = reupload('tandoor')

    # Host without a token is still not configured.
    config_module.set_config_value('mealie_host', 'http://mealie.test')
    out['mealie_no_token'] = reupload('mealie')

    config_module.set_config_value('mealie_api_key', 'mealie-token')
    out['me_mealie'] = client.get('/api/me').get_json().get('upload_targets')
    out['mealie_ok'] = reupload('mealie')
    out['tandoor_still_none'] = reupload('tandoor')

    config_module.set_config_value('tandoor_host', 'http://tandoor.test')
    config_module.set_config_value('tandoor_api_key', 'tandoor-token')
    out['me_all'] = client.get('/api/me').get_json().get('upload_targets')
    out['tandoor_ok'] = reupload('tandoor')
    emit(**out)
"""


class TestReuploadTargets(unittest.TestCase):
    res: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.res = _result(_run(textwrap.dedent(_SCRIPT), **_ENV))

    def assertRefused(self, rec, target):
        self.assertEqual(rec['status'], 400, rec)
        self.assertEqual(rec['body']['code'], 'target_not_configured')
        self.assertEqual(rec['body']['target'], target)
        self.assertNotIn('Invalid URL', rec['body']['error'])
        # Refused before any image resolution or exporter call.
        self.assertEqual((rec['http'], rec['images']), ([], 0))

    def test_unconfigured_targets_are_refused_with_a_stable_code(self):
        self.assertRefused(self.res['mealie_none'], 'mealie')
        self.assertRefused(self.res['tandoor_none'], 'tandoor')
        self.assertRefused(self.res['mealie_no_token'], 'mealie')
        self.assertRefused(self.res['tandoor_still_none'], 'tandoor')

    def test_configured_targets_still_upload(self):
        mealie_ok = self.res['mealie_ok']
        self.assertEqual(mealie_ok['status'], 200, mealie_ok)
        self.assertEqual(mealie_ok['body']['target'], 'mealie')
        self.assertEqual(mealie_ok['http'], [['mealie', 'create', 'http://mealie.test']])
        tandoor_ok = self.res['tandoor_ok']
        self.assertEqual(tandoor_ok['status'], 200, tandoor_ok)
        self.assertEqual(tandoor_ok['http'], [['tandoor', 'create', 'http://tandoor.test']])

    def test_me_lists_only_configured_targets(self):
        self.assertEqual(self.res['me_none'], ['library'])
        self.assertEqual(self.res['me_mealie'], ['library', 'mealie'])
        self.assertEqual(self.res['me_all'], ['library', 'tandoor', 'mealie'])


# ----- pipeline / approval-resume path: upload_recipe_to_targets -----

class _FakeConfig:
    LIBRARY_ENABLED = False
    TANDOOR_ENABLED = False
    MEALIE_ENABLED = True
    MEALIE_HOST = ''
    MEALIE_API_KEY = ''
    TANDOOR_HOST = ''
    TANDOOR_API_KEY = ''


@pytest.fixture
def fake_config(monkeypatch):
    import config as config_module
    import mealie
    import tandoor
    cfg = _FakeConfig()
    for module in (config_module, mealie, tandoor):
        monkeypatch.setattr(module, 'config', cfg)
    return cfg


def test_enabled_but_unconfigured_target_fails_readably(fake_config, monkeypatch):
    import mealie
    import uploaders

    def boom(self, recipe):  # pragma: no cover - must not be reached
        raise AssertionError('reached the exporter')
    monkeypatch.setattr(mealie.Mealie, 'create_recipe', boom)

    final, failures = uploaders.upload_recipe_to_targets({'name': 'Soup'}, None)
    assert final == 'Mealie'
    assert failures == [('mealie', 'Mealie is not set up: add its URL and API token in Settings')]


def test_upload_to_target_raises_target_not_configured(fake_config):
    import uploaders

    with pytest.raises(uploaders.TargetNotConfigured) as caught:
        uploaders.upload_to_target('tandoor', {'name': 'Soup'}, None)
    assert (caught.value.code, caught.value.target) == ('target_not_configured', 'tandoor')


def test_configured_enabled_target_uploads(fake_config, monkeypatch):
    import mealie
    import uploaders

    fake_config.MEALIE_HOST = 'http://mealie.test'
    fake_config.MEALIE_API_KEY = 'token'
    sent = []
    monkeypatch.setattr(mealie.Mealie, 'create_recipe',
                        lambda self, recipe: sent.append(self.base_url) or {'slug': 'soup'})

    final, failures = uploaders.upload_recipe_to_targets({'name': 'Soup'}, None)
    assert (final, failures, sent) == ('Mealie', [], ['http://mealie.test'])


def test_configured_targets_list(fake_config):
    import uploaders

    assert uploaders.get_configured_targets() == ['library']
    fake_config.TANDOOR_HOST, fake_config.TANDOOR_API_KEY = 'http://t.test', '  '
    assert uploaders.get_configured_targets() == ['library']
    fake_config.TANDOOR_API_KEY = 'token'
    assert uploaders.get_configured_targets() == ['library', 'tandoor']
