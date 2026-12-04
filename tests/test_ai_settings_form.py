"""The settings page's side of the AI provider registry.

The plain-HTML settings form posts one parallel list per column rather than
JSON, and those lists are the only way a browser without the SPA bundle can
configure providers at all - so the rebuild deserves its own coverage.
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


def _row(name, api_type, key='', base_url='', model='', provider_id=''):
    return [
        ('provider_id[]', provider_id),
        ('provider_name[]', name),
        ('provider_api_type[]', api_type),
        ('provider_api_key[]', key),
        ('provider_base_url[]', base_url),
        ('provider_model[]', model),
    ]


class ProvidersFromFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import _providers_from_form
        cls.rebuild = staticmethod(_providers_from_form)

    def _rebuild(self, *rows):
        pairs = [pair for row in rows for pair in row]
        return json.loads(self.rebuild(MultiDict(pairs)))

    def test_rebuilds_rows_in_order(self):
        result = self._rebuild(
            _row('OpenAI', 'openai', key='sk-a', model='gpt-5-mini',
                 provider_id='openai'),
            _row('Local Ollama', 'openai-compatible',
                 base_url='http://localhost:11434/v1', model='llama3.2-vision'),
        )
        self.assertEqual([p['id'] for p in result], ['openai', 'local-ollama'])
        self.assertEqual(result[1]['base_url'], 'http://localhost:11434/v1')
        # A local gateway issues no key, and must not be rejected for it.
        self.assertEqual(result[1]['api_key'], '')

    def test_an_untouched_blank_row_is_dropped(self):
        """The page keeps a template row around; saving must not store it."""
        result = self._rebuild(
            _row('OpenAI', 'openai', key='sk-a', model='gpt-5-mini'),
            _row('', 'openai'),
        )
        self.assertEqual(len(result), 1)

    def test_ids_are_derived_from_names_and_stay_unique(self):
        result = self._rebuild(
            _row('My Gateway', 'openai-compatible',
                 base_url='https://a.test/v1', model='m1'),
            _row('My Gateway', 'openai-compatible',
                 base_url='https://b.test/v1', model='m2'),
        )
        self.assertEqual(len(result), 2)
        self.assertNotEqual(result[0]['id'], result[1]['id'])


class SettingsRoundTripTests(unittest.TestCase):
    """Saving the form has to produce a registry the rest of the app can read."""

    @classmethod
    def setUpClass(cls):
        os.environ['DATA_DIR'] = tempfile.mkdtemp()
        import config as config_module
        import database
        from app import app

        config_module.DATA_DIR = os.environ['DATA_DIR']
        app.config['TESTING'] = True
        database.init_db()
        database.create_local_user('tester', 'hash', is_admin=True)
        # The role comes from the row in both auth modes; under OIDC it also
        # needs a recent check by the provider, which a real sign-in records.
        with database.get_db() as conn:
            conn.execute("UPDATE users SET role_checked_at = strftime('%s', 'now') "
                         "WHERE username = 'tester'")
            conn.commit()
        cls.app = app
        cls.database = database

    def _client(self):
        client = self.app.test_client()
        # A browser posts the form with this server's Origin (_from_another_site).
        client.environ_base['HTTP_ORIGIN'] = 'http://localhost'
        with client.session_transaction() as session:
            session['user'] = 'tester'
        return client

    def _legacy_settings_html(self, client):
        """The HTML form, even when a built SPA would otherwise be served."""
        import app as server

        missing = os.path.join(tempfile.mkdtemp(), 'no-frontend')
        with patch.object(server, 'FRONTEND_DIST', missing):
            return client.get('/settings').get_data(as_text=True)

    def test_saved_providers_are_what_extraction_then_uses(self):
        import ai_providers
        from config import config

        client = self._client()
        response = client.post('/settings', data=MultiDict(
            _row('OpenAI', 'openai', key='sk-a', model='gpt-5-mini',
                 provider_id='openai')
            + _row('Gateway', 'openai-compatible', key='sk-g',
                   base_url='https://gateway.test/v1', model='some/model')
            + [
                ('ai_extraction_provider', 'gateway'),
                ('transcription_mode', 'provider'),
                ('transcription_provider', 'openai'),
                ('transcription_model', 'whisper-1'),
            ]
        ))
        self.assertEqual(response.status_code, 302)

        config.reload()
        self.assertEqual(ai_providers.selected_provider().id, 'gateway')
        self.assertEqual(
            ai_providers.selected_provider().base_url, 'https://gateway.test/v1')
        self.assertEqual(ai_providers.transcription_provider().id, 'openai')

    def test_a_transcription_provider_that_vanished_falls_back_to_whisper(self):
        """Losing the provider must not lose the audio."""
        import ai_providers
        from config import config

        client = self._client()
        client.post('/settings', data=MultiDict(
            _row('OpenAI', 'openai', key='sk-a', model='gpt-5-mini',
                 provider_id='openai')
            + [
                ('ai_extraction_provider', 'openai'),
                ('transcription_mode', 'provider'),
                ('transcription_provider', 'deleted-gateway'),
                ('transcription_model', 'whisper-1'),
            ]
        ))
        config.reload()
        self.assertIsNone(ai_providers.transcription_provider())

    def test_speech_to_text_can_be_switched_off(self):
        """Off must stick, and must not select a provider that would transcribe."""
        import ai_providers
        from config import config

        client = self._client()
        response = client.post('/settings', data=MultiDict(
            _row('Gemini', 'gemini', key='gk', model='gemini-2.5-flash',
                 provider_id='gemini')
            + [
                ('ai_extraction_provider', 'gemini'),
                ('transcription_mode', 'off'),
            ]
        ))
        self.assertEqual(response.status_code, 302)

        config.reload()
        self.assertEqual(config.TRANSCRIPTION_MODE, 'off')
        self.assertIsNone(ai_providers.transcription_provider())

        body = self._legacy_settings_html(client)
        self.assertIn('Off (on-screen text only)', body)
        self.assertIn('value="off" selected', body)

    def test_the_settings_page_renders_the_new_sections(self):
        body = self._legacy_settings_html(self._client())
        self.assertIn('AI Providers', body)
        self.assertIn('AI Extraction', body)
        self.assertIn('Speech to Text', body)
        self.assertIn('provider_api_type[]', body)

    def test_api_save_is_what_a_refresh_reads_back(self):
        """A renamed provider must survive a refresh of the settings page.

        The page reads the provider list from the running process, not straight
        from SQLite. A save that only wrote the database used to show the old
        name again.
        """
        import ai_providers

        client = self._client()
        saved = client.post('/api/config', json={
            'ai_providers': json.dumps([{
                'id': 'gemini',
                'name': 'Renamed Gemini',
                'api_type': 'gemini',
                'api_key': 'gk',
                'base_url': '',
                'model': 'gemini-3.6-flash',
            }]),
        })
        self.assertEqual(saved.status_code, 200)

        listed = client.get('/api/ai/providers').get_json()
        names = [provider['name'] for provider in listed['providers']]
        self.assertIn('Renamed Gemini', names)
        loaded = next(
            provider for provider in ai_providers.load_providers()
            if provider.id == 'gemini'
        )
        self.assertEqual(loaded.name, 'Renamed Gemini')

        # A blank password field is not a request to delete the key.
        kept = client.post('/api/config', json={
            'ai_providers': json.dumps([{
                'id': 'gemini',
                'name': 'Renamed Gemini',
                'api_type': 'gemini',
                'api_key': '',
                'base_url': '',
                'model': 'gemini-3.6-flash',
            }]),
        })
        self.assertEqual(kept.status_code, 200)
        after = next(
            provider for provider in ai_providers.load_providers()
            if provider.id == 'gemini'
        )
        self.assertEqual(after.api_key, 'gk')
        self.assertEqual(after.name, 'Renamed Gemini')

    def test_the_api_serves_the_registry_and_the_dialects(self):
        payload = self._client().get('/api/ai/providers').get_json()
        self.assertTrue(payload['providers'])
        self.assertIn('openai-compatible', payload['api_types'])
        self.assertTrue(payload['api_types']['openai-compatible']['needs_base_url'])
        gemini = payload['api_types']['gemini']
        self.assertIn('aistudio.google.com/apikey', gemini['key_url'])
        self.assertIn('Gemini Pro', gemini['key_hint'])

    def test_a_refresh_of_settings_serves_the_app_when_it_is_built(self):
        """Opening Settings and refreshing it must be the same page.

        The in-app link never leaves the bundle. A refresh used to hit this
        route and render the old template, which is a different layout.
        """
        import app as app_module

        dist = tempfile.mkdtemp()
        with open(os.path.join(dist, 'index.html'), 'w', encoding='utf-8') as handle:
            handle.write('<!doctype html><div id="root">spa-settings</div>')
        previous = app_module.FRONTEND_DIST
        app_module.FRONTEND_DIST = dist
        try:
            response = self._client().get('/settings')
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'spa-settings', response.data)
            self.assertNotIn(b'provider_api_type[]', response.data)

            saved = self._client().post('/settings', data=MultiDict(
                _row('OpenAI', 'openai', key='sk-a', model='gpt-5-mini',
                     provider_id='openai')
                + [('ai_extraction_provider', 'openai')]
            ))
            self.assertEqual(saved.status_code, 302)
        finally:
            app_module.FRONTEND_DIST = previous


if __name__ == '__main__':
    unittest.main()
