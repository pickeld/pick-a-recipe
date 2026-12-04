"""A provider saved without a model (the 2026-12-04 incident).

Settings stored the OpenRouter provider with model "" and every import failed
at the AI step for weeks. The runtime now falls back to the matching legacy
*_model setting, Settings refuses such a save, and health says so.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.datastructures import MultiDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())

import ai_providers  # noqa: E402
from ai_providers import (  # noqa: E402
    AiSession,
    ProviderConfigError,
    ProviderModelRequired,
    require_models,
    selected_provider,
)
from config import config  # noqa: E402

# The production record, verbatim apart from the key: id "gemini", but an
# OpenRouter endpoint.
INCIDENT = [{
    'id': 'gemini', 'name': 'OpenRouter', 'api_type': 'openai-compatible',
    'model': '', 'base_url': 'https://openrouter.ai/api/v1', 'api_key': 'sk-or',
}]
LEGACY = {
    'openrouter_model': 'openai/gpt-4o-mini',
    'gemini_model': 'gemini-2.5-flash',
    'openai_model': 'gpt-5-mini-2025-08-07',
}


def _settings(records, **extra):
    values = {'ai_providers': json.dumps(records), 'ai_extraction_model': '',
              **LEGACY, **extra}
    return patch.object(config, '_db_config', values)


def _record(**fields):
    return {'id': 'p', 'name': 'P', 'api_key': 'k', 'base_url': '', 'model': '',
            **fields}


class RuntimeFallbackTests(unittest.TestCase):
    def setUp(self):
        ai_providers._warned_fallbacks.clear()

    def test_the_incident_record_uses_the_openrouter_model_not_gemini(self):
        with _settings(INCIDENT):
            provider, model, key = ai_providers.model_choice(config)
        self.assertEqual(provider.id, 'gemini')
        self.assertEqual(model, 'openai/gpt-4o-mini')
        self.assertIsNone(key)

    def test_the_fallback_follows_the_api_type(self):
        cases = [
            (_record(api_type='openai'), 'gpt-5-mini-2025-08-07'),
            (_record(api_type='gemini', id='openrouter'), 'gemini-2.5-flash'),
        ]
        for record, expected in cases:
            with self.subTest(record=record), _settings([record]):
                self.assertEqual(selected_provider(config).model, expected)

    def test_other_servers_keep_the_clear_error(self):
        for record in (
            _record(api_type='openai-compatible', base_url='https://api.groq.com/openai/v1'),
            _record(api_type='anthropic'),
        ):
            with self.subTest(record=record), _settings([record]):
                self.assertEqual(selected_provider(config).model, '')
                with self.assertRaisesRegex(ProviderConfigError, 'no model name set'):
                    AiSession()

    def test_warns_once_per_provider(self):
        with _settings(INCIDENT), self.assertLogs(ai_providers.logger, 'WARNING') as logs:
            selected_provider(config)
            selected_provider(config)
        warned = [line for line in logs.output if 'no model name set' in line]
        self.assertEqual(len(warned), 1)
        self.assertIn('openrouter_model', warned[0])

    def test_nothing_is_written_back(self):
        with _settings(INCIDENT), patch('config.set_config_value') as write:
            session = AiSession()
            self.assertEqual(session.model, 'openai/gpt-4o-mini')
            self.assertEqual(session._run(lambda model: f'ok {model}'),
                             'ok openai/gpt-4o-mini')
            stored = ai_providers.load_providers(config)
        write.assert_not_called()
        self.assertEqual(stored[0].model, '')

    def test_the_extraction_override_is_the_model_in_use(self):
        # A blank provider with no legacy stand-in still works when the
        # override names the model, and the session reports that model.
        record = _record(api_type='openai-compatible', base_url='https://api.groq.com/openai/v1')
        with _settings([record], ai_extraction_model='llama-x'):
            session = AiSession()
        self.assertEqual(session.model, 'llama-x')

    def test_transcription_gets_the_fallback_and_its_own_model(self):
        with _settings(INCIDENT, transcription_mode='provider',
                       transcription_provider='gemini'):
            provider = ai_providers.transcription_provider(config)
        self.assertEqual(provider.model, 'openai/gpt-4o-mini')
        # Its own model satisfies the check even on a provider with none.
        record = _record(api_type='openai-compatible', base_url='https://api.groq.com/openai/v1')
        bare = ai_providers.AiProvider(**{k: v for k, v in record.items()})
        self.assertEqual(AiSession(bare, model='whisper-1').model, 'whisper-1')


class RequireModelsTests(unittest.TestCase):
    def test_drops_the_empty_template_row(self):
        kept = require_models([_record(api_type='openai', model='m'),
                               {'id': '', 'name': '', 'model': '', 'api_type': 'openai'}])
        self.assertEqual(len(kept), 1)

    def test_refuses_a_named_row_without_a_model(self):
        with self.assertRaises(ProviderModelRequired) as ctx:
            require_models(INCIDENT)
        self.assertEqual(ctx.exception.provider_name, 'OpenRouter')


class HealthTests(unittest.TestCase):
    def _check(self, records):
        import health
        with _settings(records), patch.object(config, 'reload'):
            return health.check_llm()

    def test_reports_the_fallback(self):
        result = self._check(INCIDENT)
        self.assertFalse(result['ok'])
        self.assertIn("'OpenRouter' has no model name set", result['detail'])
        self.assertIn("fallback model 'openai/gpt-4o-mini'", result['detail'])
        self.assertIn('Set a default model for OpenRouter', result['remediation'])

    def test_reports_the_extraction_override_not_the_fallback(self):
        import health
        with _settings(INCIDENT, ai_extraction_model='anthropic/claude-x'), \
                patch.object(config, 'reload'):
            notice = ai_providers.blank_model_notice(config)
            result = health.check_llm()
        self.assertEqual(notice['override_model'], 'anthropic/claude-x')
        self.assertIsNone(notice['fallback_model'])
        self.assertFalse(result['ok'])
        self.assertIn("override 'anthropic/claude-x'", result['detail'])
        self.assertNotIn('gpt-4o-mini', result['detail'])

    def test_reports_a_blank_model_without_fallback(self):
        result = self._check([_record(api_type='anthropic')])
        self.assertFalse(result['ok'])
        self.assertIn('every import fails', result['detail'])

    def test_a_set_model_is_healthy(self):
        result = self._check([_record(api_type='openai', model='gpt-5-mini')])
        self.assertTrue(result['ok'], result)


class SettingsSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['DATA_DIR'] = tempfile.mkdtemp()
        import config as config_module
        import database
        from app import app

        config_module.DATA_DIR = os.environ['DATA_DIR']
        app.config['TESTING'] = True
        database.init_db()
        database.create_local_user('blank-tester', 'hash', is_admin=True)
        # The role comes from the row in both auth modes; under OIDC it also
        # needs a recent check by the provider, which a real sign-in records.
        with database.get_db() as conn:
            conn.execute("UPDATE users SET role_checked_at = strftime('%s', 'now') "
                         "WHERE username = 'blank-tester'")
            conn.commit()
        cls.app = app

    def _client(self):
        client = self.app.test_client()
        # A browser posts the form with this server's Origin (_from_another_site).
        client.environ_base['HTTP_ORIGIN'] = 'http://localhost'
        with client.session_transaction() as session:
            session['user'] = 'blank-tester'
        return client

    def _stored(self):
        from database import load_config
        return load_config().get('ai_providers') or ''

    def test_json_save_refuses_a_blank_model_and_saves_nothing(self):
        client = self._client()
        before = self._stored()
        response = client.post('/api/config', json={
            'ai_providers': json.dumps(INCIDENT), 'recipe_lang': 'klingon'})
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertEqual(body['code'], 'provider_model_required')
        self.assertEqual(body['provider'], 'OpenRouter')
        self.assertEqual(self._stored(), before)
        from database import load_config
        self.assertNotEqual(load_config().get('recipe_lang'), 'klingon')

    def test_json_list_save_refuses_a_blank_model_and_saves_nothing(self):
        before = self._stored()
        response = self._client().post('/api/config', json={'ai_providers': INCIDENT})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()['code'], 'provider_model_required')
        self.assertEqual(self._stored(), before)

    def test_json_list_save_drops_the_template_row(self):
        rows = [_record(id='ol', name='OL', api_type='openai', model='gpt-5-mini'),
                {'id': '', 'name': '', 'api_type': 'openai', 'api_key': '',
                 'base_url': '', 'model': ''}]
        response = self._client().post('/api/config', json={'ai_providers': rows})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([p['id'] for p in json.loads(self._stored())], ['ol'])

    def test_json_save_drops_the_template_row(self):
        rows = [_record(id='oa', name='OA', api_type='openai', model='gpt-5-mini'),
                {'id': '', 'name': '', 'api_type': 'openai', 'api_key': '',
                 'base_url': '', 'model': ''}]
        response = self._client().post('/api/config', json={'ai_providers': json.dumps(rows)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([p['id'] for p in json.loads(self._stored())], ['oa'])

    def test_form_save_refuses_a_blank_model_and_saves_nothing(self):
        before = self._stored()
        pairs = [('provider_id[]', 'gemini'), ('provider_name[]', 'OpenRouter'),
                 ('provider_api_type[]', 'openai-compatible'),
                 ('provider_api_key[]', 'sk'),
                 ('provider_base_url[]', 'https://openrouter.ai/api/v1'),
                 ('provider_model[]', '')]
        response = self._client().post('/settings', data=MultiDict(pairs))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._stored(), before)

    def test_providers_api_carries_the_warning(self):
        with _settings(INCIDENT), patch.object(config, 'reload'):
            payload = self._client().get('/api/ai/providers').get_json()
        self.assertEqual(payload['model_warning']['provider'], 'OpenRouter')
        self.assertEqual(payload['model_warning']['fallback_model'], 'openai/gpt-4o-mini')

    def test_providers_api_has_no_warning_when_models_are_set(self):
        with _settings([_record(api_type='openai', model='m')]), \
                patch.object(config, 'reload'):
            payload = self._client().get('/api/ai/providers').get_json()
        self.assertIsNone(payload['model_warning'])


if __name__ == '__main__':
    unittest.main()
