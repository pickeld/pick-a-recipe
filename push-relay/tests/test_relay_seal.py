import pytest

from relay_kit import APNS_TOKEN, APP_ID, FCM_TOKEN, ORIGIN, seal_keys
from security import KeyRing, Registration, b64url_decode

DEVICE = Registration('fcm', FCM_TOKEN, APP_ID, None, bytes(range(16)))


def test_seal_round_trips_and_is_deterministic():
    ring = KeyRing(seal_keys('k1'))
    sealed = ring.seal(DEVICE, ORIGIN)
    assert sealed.startswith('1k1.') and ring.seal(DEVICE, ORIGIN) == sealed
    assert ring.open(sealed, ORIGIN) == DEVICE
    apns = Registration('apns', APNS_TOKEN, APP_ID, 'sandbox', bytes(16))
    assert ring.open(ring.seal(apns, ORIGIN), ORIGIN) == apns


def test_rotation_seals_with_the_first_key_and_opens_with_all():
    k1 = seal_keys('k1')
    old = KeyRing(k1).seal(DEVICE, ORIGIN)
    rotated = KeyRing(seal_keys('k2') + ',' + k1)
    assert rotated.seal(DEVICE, ORIGIN).startswith('1k2.')
    assert rotated.open(old, ORIGIN) == DEVICE
    assert KeyRing(seal_keys('k2')).open(old, ORIGIN) is None


def test_forged_or_unknown_ids_do_not_open():
    ring = KeyRing(seal_keys('k1'))
    sealed = ring.seal(DEVICE, ORIGIN)
    flipped = sealed[:-3] + ('A' if sealed[-3] != 'A' else 'B') + sealed[-2:]
    for bad in (flipped, sealed.replace('1k1.', '1k9.', 1), '2' + sealed[1:], '1k1', 'junk', '', 'x' * 3000,
                sealed[:-1] + '!', sealed + '.'):
        assert ring.open(bad, ORIGIN) is None, bad


def test_an_id_relabelled_to_another_kid_with_the_same_key_does_not_open():
    key = seal_keys('k1').split(':', 1)[1]
    ring = KeyRing(f'k1:{key},k2:{key}')
    sealed = ring.seal(DEVICE, ORIGIN)
    assert ring.open(sealed, ORIGIN) == DEVICE
    assert ring.open(sealed.replace('1k1.', '1k2.', 1), ORIGIN) is None


def test_another_origin_with_the_same_key_does_not_open():
    keys = seal_keys('k1')
    sealed = KeyRing(keys).seal(DEVICE, 'https://other-relay.example')
    assert KeyRing(keys).open(sealed, ORIGIN) is None


def test_ids_have_one_length_whatever_the_token_length():
    ring = KeyRing(seal_keys('k1'))
    devices = [
        Registration('fcm', 'a' * 32, 'a', None, bytes(16)),
        Registration('fcm', 'a' * 512, 'a' * 128, None, bytes(16)),
        Registration('apns', 'ab' * 100, APP_ID, 'production', bytes(16)),
    ]
    sealed = [ring.seal(d, ORIGIN) for d in devices]
    assert len({len(s) for s in sealed}) == 1
    assert [ring.open(s, ORIGIN) for s in sealed] == devices


def _sealed_with_spare_bits(ring):
    """A sealed ID whose last base64url character carries unused bits."""
    for extra in range(3):
        device = Registration('fcm', FCM_TOKEN + 'x' * extra, APP_ID, None, bytes(16))
        sealed = ring.seal(device, ORIGIN)
        if len(b64url_decode(sealed.split('.', 1)[1])) % 3:
            return sealed, device
    raise AssertionError('no sealed length leaves spare bits')


def test_only_the_canonical_spelling_opens():
    ring = KeyRing(seal_keys('k1'))
    sealed, device = _sealed_with_spare_bits(ring)
    assert ring.open(sealed, ORIGIN) == device
    raw = b64url_decode(sealed.split('.', 1)[1])
    alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
    aliases = [sealed[:-1] + c for c in alphabet if c != sealed[-1]]
    same_bytes = [a for a in aliases if b64url_decode(a.split('.', 1)[1]) == raw]
    assert same_bytes
    for alias in [*aliases, sealed + '=', sealed + '==']:
        assert ring.open(alias, ORIGIN) is None, alias


@pytest.mark.parametrize('spec', ['', 'k1:' + 'A' * 20, 'k1', seal_keys('k1', 'k1'), seal_keys('k.1')])
def test_invalid_key_rings(spec):
    with pytest.raises(ValueError):
        KeyRing(spec)
