"""Tenant context: separate kitchen data per tenant, and failing closed."""

import contextvars
import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'ui'))

import tenancy  # noqa: E402
from app_harness import result, run  # noqa: E402
from kitchen import db, images, recipes  # noqa: E402

def _png() -> bytes:
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), (200, 30, 30)).save(buf, 'PNG')
    return buf.getvalue()


PNG = _png()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_FILE', str(tmp_path / 'default.db'))
    monkeypatch.setattr(db, 'IMAGES_DIR', str(tmp_path / 'images'))
    monkeypatch.setattr(images, 'IMAGES_DIR', str(tmp_path / 'images'))
    monkeypatch.setattr(db, '_initialized_for', None)
    monkeypatch.setattr(tenancy, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(tenancy, '_strict', False)
    db.migrate()
    return tmp_path


def _recipe(name):
    return {'name': name, 'recipeYield': '2', 'recipeIngredient': ['1 egg'],
            'recipeInstructions': [{'@type': 'HowToStep', 'text': 'Cook it.'}]}


def _names():
    return sorted(r['name'] for r in recipes.list_recipes()['items'])


# ----- the context -----

@pytest.mark.parametrize('bad', ['', '../x', 'a/b', 'a.b', 'a b', 'x' * 65, '..', 'é', None, 7])
def test_ids_that_could_leave_the_tenants_folder_are_refused(bad):
    assert not tenancy.valid_id(bad)
    if bad is not None:
        with pytest.raises(ValueError):
            with tenancy.use(bad):
                pass
        with pytest.raises(ValueError):
            tenancy.enter(bad)


def test_default_when_nothing_is_set_and_use_nests_and_restores(home):
    assert tenancy.current() is None
    with tenancy.use('a'):
        assert tenancy.current() == 'a'
        with tenancy.use('b'):
            assert tenancy.current() == 'b'
        with tenancy.use(None):
            assert tenancy.current() is None
        assert tenancy.current() == 'a'
    assert tenancy.current() is None


def test_enter_and_leave_pair_up(home):
    token = tenancy.enter('a')
    assert tenancy.current() == 'a'
    tenancy.leave(token)
    assert tenancy.current() is None


def test_strict_mode_fails_closed_until_a_tenant_or_the_default_is_chosen(home, monkeypatch):
    monkeypatch.setattr(tenancy, '_strict', True)
    with pytest.raises(tenancy.TenantRequired):
        tenancy.current()
    with pytest.raises(tenancy.TenantRequired):
        with db.connect():
            pass
    with tenancy.use(None):
        with db.connect():
            pass
    with tenancy.use('a'):
        assert tenancy.current() == 'a'


def test_a_new_thread_does_not_inherit_the_tenant_and_strict_mode_catches_it(home, monkeypatch):
    monkeypatch.setattr(tenancy, '_strict', True)
    seen = {}

    def work():
        try:
            tenancy.current()
            seen['ok'] = True
        except tenancy.TenantRequired:
            seen['ok'] = False

    with tenancy.use('a'):
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        assert seen == {'ok': False}
        carried = threading.Thread(target=contextvars.copy_context().run, args=(work,))
        seen.clear()
        carried.start()
        carried.join()
        assert seen == {'ok': True}


# ----- the kitchen follows the tenant -----

def test_recipes_are_private_to_their_tenant(home):
    recipes.save_from_schema(_recipe('Operator soup'), source_kind='manual')
    with tenancy.use('alice'):
        db.migrate()
        recipes.save_from_schema(_recipe('Alice cake'), source_kind='manual')
        assert _names() == ['Alice cake']
    with tenancy.use('bob'):
        db.migrate()
        assert _names() == []
        recipes.save_from_schema(_recipe('Bob pie'), source_kind='manual')
        assert _names() == ['Bob pie']
    assert _names() == ['Operator soup']
    with tenancy.use('alice'):
        assert _names() == ['Alice cake']


def test_each_tenant_gets_its_own_database_and_images_folder(home):
    with tenancy.use('alice'):
        db.migrate()
        name = images.store_image_bytes(PNG)
        assert images.image_path(name) == os.path.realpath(home / 'tenants' / 'alice' / 'images' / name)
    assert os.path.isfile(home / 'tenants' / 'alice' / 'kitchen.db')
    # Another tenant, and the default data, cannot reach it even by file name.
    with tenancy.use('bob'):
        db.migrate()
        assert images.image_path(name) is None
    assert images.image_path(name) is None
    assert not os.path.exists(home / 'images' / name)


def test_a_tenant_database_is_migrated_once_per_file(home):
    with tenancy.use('alice'):
        db.migrate()
        with db.connect() as conn:
            assert db.current_version(conn) == len(db.MIGRATIONS)
        db.migrate()
    assert len(db._initialized_for) == 2  # the default file and alice's


def test_read_only_connections_follow_the_tenant(home):
    with tenancy.use('alice'):
        db.migrate()
        recipes.save_from_schema(_recipe('Alice cake'), source_kind='manual')
        with db.connect_readonly() as conn:
            assert conn.execute('SELECT COUNT(*) FROM recipes').fetchone()[0] == 1
    with db.connect_readonly() as conn:
        assert conn.execute('SELECT COUNT(*) FROM recipes').fetchone()[0] == 0


# ----- the app -----

_ENV = {
    'AUTH_MODE': 'local',
    'KITCHEN_BACKFILL': 'false',
    'JWT_SECRET_KEY': 'test-only-signing-key-of-adequate-length-0123456789',
}

_SETUP = """
    import database, mobile_auth, passwords, extensions, tenancy
    import app as app_module
    from app import app

    app.config['TESTING'] = True
    database.claim_first_local_admin('admin', passwords.hash_password('a properly long passphrase'))
    database.create_local_user('alice', passwords.hash_password('another long passphrase'))
    database.create_local_user('bob', passwords.hash_password('yet another long passphrase'))
    def bearer(name):
        user = database.get_user(name)
        return {'Authorization': 'Bearer ' + mobile_auth.start_family(name, user_id=user['id'])['access_token']}
    admin, alice, bob = bearer('admin'), bearer('alice'), bearer('bob')
    client = app.test_client()
    def names(headers):
        reply = client.get('/api/kitchen/recipes', headers=headers)
        return reply.status_code, sorted(r['name'] for r in (reply.get_json() or {}).get('items', []))
    def save(headers, name):
        return client.post('/api/kitchen/recipes', headers=headers,
                           json={'name': name, 'servings': 2, 'ingredients': ['1 egg'], 'steps': ['Cook it.']}).status_code
"""


def test_without_a_tenant_extension_the_app_behaves_as_before():
    proc = run(_SETUP + """
    emit(strict=tenancy.is_strict(), saved=save(alice, 'Alice cake'), bob=names(bob), admin=names(admin))
    """, **_ENV)
    out = result(proc)
    assert out['strict'] is False
    assert out['saved'] == 201
    assert out['bob'] == [200, ['Alice cake']] and out['admin'] == [200, ['Alice cake']]  # one shared library


def test_with_a_tenant_extension_each_account_has_its_own_library():
    proc = run(_SETUP + """
    extensions.hooks.on('tenant.resolve', lambda username: None if username == 'admin' else 't_' + username)
    tenancy.set_strict(True)
    out = {'strict': tenancy.is_strict()}
    out['alice_saved'] = save(alice, 'Alice cake')
    out['bob_saved'] = save(bob, 'Bob pie')
    out['admin_saved'] = save(admin, 'Operator soup')
    out['alice'] = names(alice)
    out['bob'] = names(bob)
    out['admin'] = names(admin)
    import os
    out['dirs'] = sorted(os.listdir(os.path.join(tenancy.DATA_DIR, 'tenants')))
    emit(**out)
    """, **_ENV)
    out = result(proc)
    assert out['strict'] is True
    assert [out['alice_saved'], out['bob_saved'], out['admin_saved']] == [201, 201, 201]
    assert out['alice'] == [200, ['Alice cake']]
    assert out['bob'] == [200, ['Bob pie']]
    assert out['admin'] == [200, ['Operator soup']]
    assert out['dirs'] == ['t_alice', 't_bob']


def test_public_share_routes_have_no_tenant_and_answer_not_found():
    proc = run(_SETUP + """
    extensions.hooks.on('tenant.resolve', lambda username: 't_' + username)
    tenancy.set_strict(True)
    share = client.get('/api/public/share/anything')
    page = client.get('/s/anything')
    emit(share=[share.status_code, share.get_json()], page=page.status_code)
    """, **_ENV)
    out = result(proc)
    assert out['share'] == [404, {'error': 'Not found'}] and out['page'] == 404


def test_background_jobs_run_in_their_owners_tenant():
    proc = run(_SETUP + """
    extensions.hooks.on('tenant.resolve', lambda username: 't_' + username)
    tenancy.set_strict(True)
    job_id = database.create_job('https://example.com/v', user_id='alice')
    seen = []
    app_module._process_video_job = lambda job_id, jm: seen.append(tenancy.current())
    app_module._resume_upload_job = lambda job_id, jm: seen.append(tenancy.current())
    app_module.process_video_job(job_id, None)
    app_module.resume_upload_job(job_id, None)
    outside = None
    try:
        tenancy.current()
    except tenancy.TenantRequired:
        outside = 'closed'
    emit(seen=seen, outside=outside)
    """, **_ENV)
    out = result(proc)
    assert out == {'seen': ['t_alice', 't_alice'], 'outside': 'closed'}
