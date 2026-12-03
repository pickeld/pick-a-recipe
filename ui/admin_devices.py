"""Admin endpoints for listing and ending an account's app sign-ins.

Both auth modes: under OIDC the identity provider owns accounts, but app
sign-ins are issued and revoked by this server. Revoking a family takes effect
on the device's next API request, since Bearer checks require a live tip; its
Socket.IO connections close as soon as the revocation commits.
"""

import re

from flask import Blueprint, Flask, Response

import database
import mobile_auth
import mobile_devices

_FAMILY_ID = re.compile(r'[A-Za-z0-9_-]{24}')


def init_app(app: Flask, *, admin_required, current_identity, private_json,
             auth_log) -> None:
    bp = Blueprint('admin_devices', __name__)

    # Usernames may contain '/' (OIDC names come from the identity provider,
    # and local names only reject whitespace and control characters), hence
    # <path:>. Known limits: a name starting with '/' cannot be matched, and
    # proxies that refuse encoded slashes (Apache's default) break slashed names.
    @bp.get('/api/users/<path:username>/devices')
    @admin_required
    def api_list_devices(username: str):
        user = database.get_user(username)
        if user is None:
            return private_json({'error': 'No such account.'}, 404)
        if not mobile_auth.mobile_auth_enabled():
            return private_json({'devices': []})
        # A cookie identity has no family, so only a Bearer caller sees current.
        mine = (current_identity() or {}).get('family_id')
        devices = mobile_devices.list_families(user['username'], user['id'])
        for device in devices:
            device['current'] = mine is not None and device['id'] == mine
        return private_json({'devices': devices})

    @bp.delete('/api/users/<path:username>/devices/<family_id>')
    @admin_required
    def api_revoke_device(username: str, family_id: str):
        user = database.get_user(username) if _FAMILY_ID.fullmatch(family_id) else None
        actor = (current_identity() or {}).get('username')
        changed = (None if user is None else mobile_devices.revoke_family(
            family_id, username=user['username'], user_id=user['id']))
        if changed is None:
            return private_json({'error': 'No such device.'}, 404)
        if changed:
            auth_log.info('app sign-in revoked: %s… for %r by %r',
                          family_id[:8], user['username'], actor)
        return Response(status=204)

    app.register_blueprint(bp)
