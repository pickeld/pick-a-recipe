"""POST /settings changes only the checkboxes the form sent (PAR-052)."""

import os
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from unittest.mock import patch

from werkzeug.datastructures import MultiDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

os.environ.setdefault('DATA_DIR', tempfile.mkdtemp())

CHECKBOXES = ('tandoor_enabled', 'mealie_enabled', 'nutrition_lookup_enabled',
              'creator_comments_enabled', 'confirm_before_upload')


class _Inputs(HTMLParser):
    """The <input> elements for CHECKBOXES, in document order."""

    def __init__(self):
        super().__init__()
        self.inputs = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('name') in CHECKBOXES:
            self.inputs.append(attrs)


def _inputs_of(html):
    parser = _Inputs()
    parser.feed(html)
    return parser.inputs


def _submit(html, checked):
    """What a browser posts for these fields when `checked` boxes are ticked."""
    inputs = _inputs_of(html)
    data = []
    for field in inputs:
        name = field['name']
        if field.get('type') == 'checkbox':
            if name in checked:
                data.append((name, field.get('value') or 'on'))
        else:
            data.append((name, field.get('value') or ''))
    return inputs, MultiDict(data)


class SettingsPartialPostTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.environ['DATA_DIR'] = tempfile.mkdtemp()
        import config as config_module
        import database
        from app import app

        config_module.DATA_DIR = os.environ['DATA_DIR']
        app.config['TESTING'] = True
        database.init_db()
        database.create_local_user('settings-admin', 'hash', is_admin=True)
        database.create_local_user('settings-user', 'hash', is_admin=False)
        # The role comes from the row in both auth modes; under OIDC it also
        # needs a recent check by the provider, which a real sign-in records.
        with database.get_db() as conn:
            conn.execute("UPDATE users SET role_checked_at = strftime('%s', 'now')")
            conn.commit()
        cls.app = app

    def _client(self, username='settings-admin'):
        client = self.app.test_client()
        # A browser posts the form with this server's Origin (_from_another_site).
        client.environ_base['HTTP_ORIGIN'] = 'http://localhost'
        with client.session_transaction() as session:
            session['user'] = username
        return client

    def _store(self, **values):
        import app as server
        config = server.load_config()
        config.update(values)
        server._persist_config(config)

    def _stored(self):
        import app as server
        config = server.load_config()
        return {key: config.get(key) for key in CHECKBOXES}

    def _template(self, client):
        import app as server
        missing = os.path.join(tempfile.mkdtemp(), 'no-frontend')
        with patch.object(server, 'FRONTEND_DIST', missing):
            return client.get('/settings').get_data(as_text=True)

    def test_a_partial_post_keeps_the_stored_checkboxes(self):
        everything_on = {key: 'true' for key in CHECKBOXES}
        self._store(**everything_on)
        response = self._client().post('/settings', data={'recipe_lang': 'he'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self._stored(), everything_on)

    def test_the_real_form_round_trips_checked_and_unchecked(self):
        client = self._client()
        for checked in (set(CHECKBOXES), set(),
                        {'mealie_enabled', 'confirm_before_upload'},
                        {'tandoor_enabled', 'nutrition_lookup_enabled'}):
            with self.subTest(checked=sorted(checked)):
                inputs, data = _submit(self._template(client), checked)
                # Every checkbox has its hidden "false" right before it.
                self.assertEqual(len(inputs), 2 * len(CHECKBOXES))
                for hidden, box in zip(inputs[::2], inputs[1::2]):
                    self.assertEqual((hidden['type'], hidden['value']), ('hidden', 'false'))
                    self.assertEqual((box['type'], box['name']), ('checkbox', hidden['name']))
                self.assertEqual(client.post('/settings', data=data).status_code, 302)
                expected = {key: 'true' if key in checked else 'false' for key in CHECKBOXES}
                self.assertEqual(self._stored(), expected)
                # And the page shows them that way on the next visit.
                shown = {field['name'] for field in _inputs_of(self._template(client))
                         if field.get('type') == 'checkbox' and 'checked' in field}
                self.assertEqual(shown, checked)

    def test_a_checkbox_sent_without_the_hidden_field_still_saves(self):
        self._store(mealie_enabled='false')
        self._client().post('/settings', data={'mealie_enabled': 'on'})
        self.assertEqual(self._stored()['mealie_enabled'], 'true')

    def test_non_admins_are_refused(self):
        self._store(**{key: 'true' for key in CHECKBOXES})
        response = self._client('settings-user').post(
            '/settings', data={key: 'false' for key in CHECKBOXES})
        self.assertEqual(response.status_code, 403)
        anonymous = self.app.test_client().post('/settings', data={'mealie_enabled': 'false'})
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn('/login', anonymous.headers['Location'])
        self.assertEqual(self._stored(), {key: 'true' for key in CHECKBOXES})

    def test_api_config_also_keeps_keys_it_was_not_sent(self):
        self._store(**{key: 'true' for key in CHECKBOXES})
        response = self._client().post('/api/config', json={'recipe_lang': 'en'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._stored(), {key: 'true' for key in CHECKBOXES})

    # POST /settings refuses a form another site could send with the cookie.

    def _admin(self, **headers):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session['user'] = 'settings-admin'
            session['is_admin'] = True
        return client.post('/settings', data={'recipe_lang': 'he'}, headers=headers)

    def test_a_post_from_another_site_is_refused(self):
        for headers in ({'Sec-Fetch-Site': 'same-site'},
                        {'Sec-Fetch-Site': 'cross-site'},
                        {},
                        {'Origin': 'null'},
                        {'Origin': 'http://evil.localhost'}):
            with self.subTest(headers=headers):
                self.assertEqual(self._admin(**headers).status_code, 403)

    def test_a_post_from_this_site_is_accepted(self):
        for headers in ({'Sec-Fetch-Site': 'same-origin'},
                        {'Origin': 'http://localhost'}):
            with self.subTest(headers=headers):
                self.assertEqual(self._admin(**headers).status_code, 302)


if __name__ == '__main__':
    unittest.main()
