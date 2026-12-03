"""Seed an empty Pick-a-Recipe server for the Maestro flows.

Creates the first (admin) account through first-run setup, then one recipe
with a timed step and one shopping item, as that account. Standard library
only, so it runs before or without the app's own dependencies.

    python mobile/maestro/ci/seed.py [--server http://localhost:5006]

The defaults match common/strings.js. They are throwaway test credentials:
never seed a real server with them.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

USERNAME = 'maestro'
PASSWORD = 'maestro-smoke-pass'
RECIPE = {
    'name': 'Maestro soup',
    'servings': 2,
    'ingredients': ['1 onion'],
    # "3 minutes" gives the first step a timer chip (kitchen/timers.py).
    'steps': ['Simmer the onion for 3 minutes.', 'Serve.'],
}
SHOPPING_ITEM = 'Maestro lemons'


def wait_for(opener, server: str, seconds: float) -> None:
    """Until the handshake answers 200: the app's own first request."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with opener.open(f'{server}/api/app/handshake', timeout=5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f'server at {server} did not answer within {seconds:.0f} s')
        time.sleep(1)


def post(opener, url: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method='POST',
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
    )
    try:
        with opener.open(req, timeout=30) as resp:
            return json.loads(resp.read() or b'{}')
    except urllib.error.HTTPError as err:
        raise SystemExit(f'POST {url}: {err.code} {err.read()[:300]!r}') from None


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--server', default='http://localhost:5006')
    parser.add_argument('--wait', type=float, default=120, help='seconds to wait for the server')
    args = parser.parse_args(argv)
    server = args.server.rstrip('/')

    # The setup call signs this client in; the cookie carries that session.
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    wait_for(opener, server, args.wait)
    post(opener, f'{server}/api/setup',
         {'username': USERNAME, 'password': PASSWORD, 'confirm_password': PASSWORD})
    recipe = post(opener, f'{server}/api/kitchen/recipes', RECIPE)
    timers = [t for s in recipe.get('steps') or [] if isinstance(s, dict) for t in s.get('timers') or []]
    if not timers:
        print('warning: the seeded recipe has no step timer; 07-cook-timer will fail', file=sys.stderr)
    post(opener, f'{server}/api/kitchen/shopping/items', {'food': SHOPPING_ITEM})
    print(f'seeded {server}: user {USERNAME}, recipe {recipe.get("id")}, item {SHOPPING_ITEM!r}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
