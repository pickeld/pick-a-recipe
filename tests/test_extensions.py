"""The extension loader: opt-in, ordered, and loud when misconfigured."""

import os
import sys
import textwrap

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'ui'))

import extensions  # noqa: E402
from extensions import ExtensionError, Hooks, configured_modules, load_extensions  # noqa: E402

from app_harness import result, run  # noqa: E402


def test_configured_modules_trims_and_dedupes():
    assert configured_modules(' a.b, ,c ,a.b,') == ['a.b', 'c']
    assert configured_modules('') == []


def test_configured_modules_reads_environment(monkeypatch):
    monkeypatch.delenv(extensions.ENV_VAR, raising=False)
    assert configured_modules() == []
    monkeypatch.setenv(extensions.ENV_VAR, 'one,two')
    assert configured_modules() == ['one', 'two']


def test_hooks_are_noops_until_registered():
    registry = Hooks()
    registry.emit('nothing', value=1)
    assert registry.first('nothing', value=1) is None
    assert not registry.has('nothing')


def test_emit_runs_every_callback_in_order():
    registry, seen = Hooks(), []
    registry.on('evt', lambda **kw: seen.append(('a', kw['n'])))
    registry.on('evt', lambda **kw: seen.append(('b', kw['n'])))
    registry.emit('evt', n=3)
    assert seen == [('a', 3), ('b', 3)]


def test_first_stops_at_the_first_answer():
    registry, calls = Hooks(), []
    registry.on('gate', lambda **kw: calls.append('allow') or None)
    registry.on('gate', lambda **kw: calls.append('deny') or {'error': 'no'})
    registry.on('gate', lambda **kw: calls.append('late'))
    assert registry.first('gate') == {'error': 'no'}
    assert calls == ['allow', 'deny']


def test_on_rejects_a_non_callable():
    with pytest.raises(TypeError):
        Hooks().on('evt', 'not callable')


@pytest.fixture
def ext_package(tmp_path, monkeypatch):
    """A throwaway importable package, removed from sys.modules afterwards."""
    monkeypatch.syspath_prepend(str(tmp_path))
    created = []

    def make(name, body):
        (tmp_path / f'{name}.py').write_text(textwrap.dedent(body))
        created.append(name)

    yield make
    for name in created:
        sys.modules.pop(name, None)


def test_load_calls_init_app_with_app_and_hooks(ext_package):
    ext_package('par_ext_ok', '''
        def init_app(app, hooks):
            app.config['EXT_SEEN'] = hooks
    ''')
    app, registry = type('A', (), {'config': {}})(), Hooks()
    assert load_extensions(app, registry, ['par_ext_ok']) == ['par_ext_ok']
    assert app.config['EXT_SEEN'] is registry


def test_load_keeps_configured_order(ext_package):
    for name in ('par_ext_1', 'par_ext_2'):
        ext_package(name, f'''
            def init_app(app, hooks):
                app.order.append({name!r})
        ''')
    app = type('A', (), {'order': []})()
    load_extensions(app, Hooks(), ['par_ext_2', 'par_ext_1'])
    assert app.order == ['par_ext_2', 'par_ext_1']


def test_load_fails_on_a_missing_module():
    with pytest.raises(ExtensionError, match='cannot import'):
        load_extensions(object(), Hooks(), ['par_ext_does_not_exist'])


def test_load_fails_on_a_module_without_init_app(ext_package):
    ext_package('par_ext_bare', 'X = 1\n')
    with pytest.raises(ExtensionError, match='no init_app'):
        load_extensions(object(), Hooks(), ['par_ext_bare'])


def test_load_fails_when_the_module_itself_raises(ext_package):
    ext_package('par_ext_boom', 'raise ValueError("bad config")\n')
    with pytest.raises(ExtensionError, match='bad config'):
        load_extensions(object(), Hooks(), ['par_ext_boom'])


def test_app_without_extensions_has_no_extra_routes():
    proc = run('''
        import app as ui_app
        emit(routes=sorted(str(r) for r in ui_app.app.url_map.iter_rules()),
             catch_all_last=str(list(ui_app.app.url_map.iter_rules())[-1]))
    ''')
    out = result(proc)
    assert not any('par-ext' in r for r in out['routes'])


def test_extension_route_beats_the_spa_catch_all(tmp_path):
    (tmp_path / 'par_ext_route.py').write_text(textwrap.dedent('''
        from flask import jsonify

        def init_app(app, hooks):
            @app.route('/ext/ping')
            def ping():
                return jsonify({'ok': True})
    '''))
    proc = run('''
        import app as ui_app
        resp = ui_app.app.test_client().get('/ext/ping')
        emit(status=resp.status_code, body=resp.get_json())
    ''', PAR_EXTENSIONS='par_ext_route', PYTHONPATH=str(tmp_path))
    out = result(proc)
    assert out == {'status': 200, 'body': {'ok': True}}


def test_extension_can_sign_a_browser_in(tmp_path):
    (tmp_path / 'par_ext_signin.py').write_text(textwrap.dedent('''
        from flask import jsonify

        def init_app(app, hooks):
            @app.route('/ext/signin', methods=['POST'])
            def signin():
                user = app.extensions['par'].sign_in(
                    'email:someone@example.com', username='u_abc123',
                    email='Someone@Example.com')
                return jsonify({'username': user['username']})
    '''))
    proc = run('''
        import app as ui_app
        client = ui_app.app.test_client()
        before = client.get('/api/me').status_code
        signed = client.post('/ext/signin').get_json()
        me = client.get('/api/me')
        emit(before=before, signed=signed, status=me.status_code,
             me=me.get_json() and {k: me.get_json().get(k) for k in ('user', 'is_admin')})
    ''', PAR_EXTENSIONS='par_ext_signin', PYTHONPATH=str(tmp_path), AUTH_MODE='oidc')
    out = result(proc)
    assert out['before'] == 401
    assert out['signed'] == {'username': 'u_abc123'}
    assert out['status'] == 200
    assert out['me'] == {'user': 'u_abc123', 'is_admin': False}


def test_an_extension_can_sign_the_operator_in_as_admin_and_only_when_it_says_so(tmp_path):
    (tmp_path / 'par_ext_admin.py').write_text(textwrap.dedent('''
        from flask import jsonify, request

        def init_app(app, hooks):
            @app.route('/ext/signin', methods=['POST'])
            def signin():
                admin = request.json.get('admin', False)
                app.extensions['par'].sign_in('email:' + request.json['who'], username=request.json['who'],
                                              is_admin=admin)
                return jsonify({})
    '''))
    proc = run('''
        import app as ui_app
        def me(body):
            client = ui_app.app.test_client()
            client.post('/ext/signin', json=body)
            return client.get('/api/me').get_json()['is_admin']
        emit(plain=me({'who': 'someone'}), admin=me({'who': 'owner', 'admin': True}))
    ''', PAR_EXTENSIONS='par_ext_admin', PYTHONPATH=str(tmp_path), AUTH_MODE='oidc')
    assert result(proc) == {'plain': False, 'admin': True}


def test_app_refuses_to_start_when_an_extension_is_missing():
    proc = run('import app', PAR_EXTENSIONS='par_ext_does_not_exist')
    assert proc.returncode != 0
    assert 'PAR_EXTENSIONS' in proc.stderr


def test_auth_status_reports_email_auth_only_when_an_extension_turns_it_on(tmp_path):
    (tmp_path / 'par_ext_email.py').write_text(textwrap.dedent('''
        def init_app(app, hooks):
            app.extensions['par'].features['email_auth'] = True
    '''))
    off = result(run('''
        import app as ui_app
        emit(value=ui_app.app.test_client().get('/api/auth/status').get_json()['email_auth'])
    '''))
    on = result(run('''
        import app as ui_app
        emit(value=ui_app.app.test_client().get('/api/auth/status').get_json()['email_auth'])
    ''', PAR_EXTENSIONS='par_ext_email', PYTHONPATH=str(tmp_path)))
    assert (off['value'], on['value']) == (False, True)
