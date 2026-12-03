#!/usr/bin/env python3
"""Serve the spike-built SPA from the real Flask app for the P1-0 prototypes.

P1-0 navigator spike only; never merged. Runs ui/app.py in this process with
AUTH_MODE=local and a disposable data directory, serves the given frontend
dist, seeds the spike account through /api/setup and two recipes through the
kitchen API, and prints the base URL. Mobile auth is on (a fresh
JWT_SECRET_KEY per run), so the driver signs the WebView in through the real
P0-9 handoff: /api/mobile/auth/login, /api/mobile/web-session, then a main-frame
load of /auth/app-session with X-PAR-Handoff: 1. Nothing here hands it a cookie.

    python3 mobile/spike/harness/serve.py --dist ui/frontend/dist --out /tmp/spike-server

Spike-only endpoints, all under /__spike/ (never routed into the SPA):

    GET    /__spike/fixture      {"recipeIds": [...], "user": "spike"}
    GET    /__spike/faults       armed fault rules
    POST   /__spike/faults       {"rules": [{"match": "/library/1", "scope": "document",
                                             "kind": "status", "status": 500, "times": 1}]}
    DELETE /__spike/faults       clear every rule
    POST   /__spike/samples      one sample object or a list; appended to <out>/samples.jsonl
    GET    /__spike/samples      {"count": n}
    GET    /__spike/ua/<nonce>   logs the request (and its User-Agent), then redirects to /
    GET    /__spike/requests?path=P  logged requests for path P (method, status, User-Agent)
    GET    /__spike/requests?last=N  the last N logged requests, any path
    GET    /__spike/probe        channel audit page (main frame plus two iframes)
    GET    /__spike/probe-frame  the iframe page, also served cross-origin on --probe-port

<out>/requests.jsonl logs method, path (no query), status, User-Agent,
Sec-Fetch-Site, X-PAR-Handoff and the redirect's path (no query) of every
request. Cookies, credentials and query strings are never written.
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import http.server
import json
import os
import secrets
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SPIKE_USER = 'spike'
# Not a secret: a throwaway account on a disposable local instance. Kept out of artifacts anyway.
SPIKE_PASSWORD = 'spike-password-0001'

# Same set tests/app_harness.py clears, so a developer's SSO settings cannot leak in.
STRIPPED_ENV = (
    'AUTH_MODE', 'AUTH_LOCAL_USERNAME',
    'OIDC_ISSUER_URL', 'OIDC_CLIENT_ID', 'OIDC_CLIENT_SECRET',
    'OIDC_USER_GROUP', 'OIDC_ADMIN_GROUP', 'OIDC_GROUPS_CLAIM',
    'OIDC_SCOPES', 'OIDC_PROVIDER_NAME', 'OIDC_REDIRECT_URI',
    'AUTHENTIK_ISSUER_URL', 'AUTHENTIK_CLIENT_ID', 'AUTHENTIK_CLIENT_SECRET',
    'AUTHENTIK_USER_GROUP', 'AUTHENTIK_ADMIN_GROUP', 'AUTHENTIK_REDIRECT_URI',
)

PROBE_SCRIPT = """
<script>
  // Each probe tries both channels. Native must accept only main-frame messages
  // from the exact allowed origin; it counts ids starting with "probe-".
  const where = window.top === window ? 'main' : (location.port === '%(port)s' ? 'frame-same-origin' : 'frame-cross-origin')
  const id = 'probe-' + where
  const envelope = {id, component: 'app', event: 'visitStarted', data: {path: '/__spike/probe', metadata: {url: location.href, v: 1}}}
  const tried = []
  try { if (window.ParBridge) { window.ParBridge.postMessage(JSON.stringify(envelope)); tried.push('par') } } catch (e) { tried.push('par-error') }
  try { if (window.TurboSessionChannel) { window.TurboSessionChannel.postMessage(JSON.stringify({name: 'log', args: [id]})); tried.push('turbo') } } catch (e) { tried.push('turbo-error') }
  document.body.insertAdjacentHTML('beforeend', '<p>' + id + ': ' + (tried.join(',') || 'no channel visible') + '</p>')
</script>
"""


def probe_page(port: int, probe_port: int, host: str) -> bytes:
    frames = (
        f'<iframe title="probe-frame-same-origin" src="/__spike/probe-frame"></iframe>'
        f'<iframe title="probe-frame-cross-origin" src="http://{host}:{probe_port}/__spike/probe-frame"></iframe>'
    )
    body = f'<!doctype html><title>par.probe</title><body><h1>par.probe</h1>{frames}{PROBE_SCRIPT % {"port": port}}</body>'
    return body.encode()


def probe_frame_page(port: int) -> bytes:
    return f'<!doctype html><title>par.probe.frame</title><body>{PROBE_SCRIPT % {"port": port}}</body>'.encode()


class Faults:
    """One-shot or counted failures for documents and API calls, armed over HTTP."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rules: list[dict] = []

    def arm(self, rules: list[dict]) -> list[dict]:
        cleaned = []
        for rule in rules:
            kind = rule.get('kind', 'status')
            scope = rule.get('scope', 'any')
            if kind not in ('status', 'drop') or scope not in ('document', 'api', 'any') or not str(rule.get('match', '')).startswith('/'):
                raise ValueError(f'bad fault rule: {rule!r}')
            cleaned.append({
                'match': rule['match'], 'scope': scope, 'kind': kind,
                'status': int(rule.get('status', 500)), 'times': int(rule.get('times', 1)), 'hits': 0,
            })
        with self._lock:
            self._rules.extend(cleaned)
            return list(self._rules)

    def clear(self) -> None:
        with self._lock:
            self._rules.clear()

    def listed(self) -> list[dict]:
        with self._lock:
            return [dict(rule) for rule in self._rules]

    def take(self, method: str, path: str, accept: str) -> dict | None:
        is_api = path.startswith('/api/')
        is_document = method == 'GET' and not is_api and 'text/html' in accept
        with self._lock:
            for rule in self._rules:
                if rule['hits'] >= rule['times'] or not path.startswith(rule['match']):
                    continue
                if (rule['scope'] == 'api' and not is_api) or (rule['scope'] == 'document' and not is_document):
                    continue
                rule['hits'] += 1
                return dict(rule)
        return None


class SpikeMiddleware:
    def __init__(self, app, *, out: Path, fixture: dict, faults: Faults, port: int, probe_port: int, probe_host: str):
        self.app = app
        self.out = out
        self.fixture = fixture
        self.faults = faults
        self.port = port
        self.probe_port = probe_port
        self.probe_host = probe_host
        self._log_lock = threading.Lock()

    def __call__(self, environ, start_response):
        method = environ.get('REQUEST_METHOD', 'GET')
        path = environ.get('PATH_INFO', '/')
        status_seen: list[str] = []
        location_seen: list[str] = []

        def logging_start_response(status, headers, exc_info=None):
            status_seen.append(status)
            location_seen.extend(value for name, value in headers if name.lower() == 'location')
            return start_response(status, headers, exc_info)

        try:
            if path.startswith('/__spike/'):
                return self.spike(environ, method, path, logging_start_response)
            rule = self.faults.take(method, path, environ.get('HTTP_ACCEPT', ''))
            if rule and rule['kind'] == 'drop':
                logging_start_response('500 Dropped', [('Content-Length', '0')])
                connection = environ.get('werkzeug.socket')
                if connection is not None:
                    try:
                        connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                return []
            if rule:
                body = json.dumps({'error': f'spike fault {rule["status"]}'}).encode()
                return self.respond(logging_start_response, rule['status'], body, 'application/json')
            return self.app(environ, logging_start_response)
        finally:
            self.log({
                'at': time.time(), 'method': method, 'path': path,
                'status': status_seen[0].split(' ', 1)[0] if status_seen else None,
                'user_agent': environ.get('HTTP_USER_AGENT', ''),
                'accept_html': 'text/html' in environ.get('HTTP_ACCEPT', ''),
                'sec_fetch_site': environ.get('HTTP_SEC_FETCH_SITE'),
                'par_handoff': environ.get('HTTP_X_PAR_HANDOFF'),
                'location': urllib.parse.urlsplit(location_seen[-1]).path if location_seen else None,
            })

    def log(self, entry: dict) -> None:
        with self._log_lock, open(self.out / 'requests.jsonl', 'a', encoding='utf-8') as handle:
            handle.write(json.dumps(entry) + '\n')

    @staticmethod
    def respond(start_response, status: int, body: bytes, content_type: str):
        reason = http.server.BaseHTTPRequestHandler.responses.get(status, ('',))[0]
        start_response(f'{status} {reason}', [
            ('Content-Type', content_type), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
        ])
        return [body]

    def json(self, start_response, payload, status: int = 200):
        return self.respond(start_response, status, json.dumps(payload).encode(), 'application/json')

    def body(self, environ) -> object:
        length = int(environ.get('CONTENT_LENGTH') or 0)
        raw = environ['wsgi.input'].read(length) if length else b''
        return json.loads(raw or b'null')

    def spike(self, environ, method: str, path: str, start_response):
        if path == '/__spike/fixture' and method == 'GET':
            return self.json(start_response, self.fixture)
        if path == '/__spike/faults':
            if method == 'GET':
                return self.json(start_response, {'rules': self.faults.listed()})
            if method == 'DELETE':
                self.faults.clear()
                return self.json(start_response, {'rules': []})
            if method == 'POST':
                try:
                    payload = self.body(environ)
                    rules = payload.get('rules') if isinstance(payload, dict) else None
                    if not isinstance(rules, list):
                        raise ValueError('expected {"rules": [...]}')
                    return self.json(start_response, {'rules': self.faults.arm(rules)})
                except ValueError as error:
                    return self.json(start_response, {'error': str(error)}, 400)
        if path == '/__spike/samples':
            if method == 'GET':
                samples = self.out / 'samples.jsonl'
                count = sum(1 for _ in open(samples, encoding='utf-8')) if samples.exists() else 0
                return self.json(start_response, {'count': count})
            if method == 'POST':
                try:
                    payload = self.body(environ)
                except ValueError as error:
                    return self.json(start_response, {'error': str(error)}, 400)
                items = payload if isinstance(payload, list) else [payload]
                if not all(isinstance(item, dict) and item.get('schema') == 'par-spike-sample/1' for item in items):
                    return self.json(start_response, {'error': 'expected par-spike-sample/1 objects'}, 400)
                with self._log_lock, open(self.out / 'samples.jsonl', 'a', encoding='utf-8') as handle:
                    for item in items:
                        handle.write(json.dumps(item, sort_keys=True) + '\n')
                return self.json(start_response, {'accepted': len(items)})
        if path.startswith('/__spike/ua/') and method == 'GET':
            # The UA audit's first document request: logged like any request, then on to the app.
            start_response('302 Found', [('Location', '/'), ('Content-Length', '0'), ('Cache-Control', 'no-store')])
            return []
        if path == '/__spike/requests' and method == 'GET':
            query = urllib.parse.parse_qs(environ.get('QUERY_STRING', ''))
            log = self.out / 'requests.jsonl'
            entries = [json.loads(line) for line in open(log, encoding='utf-8')] if log.exists() else []
            if 'last' in query:
                last = max(1, min(int(query['last'][0]) if query['last'][0].isdigit() else 40, 500))
                return self.json(start_response, {'requests': entries[-last:]})
            wanted = query.get('path', [''])[0]
            return self.json(start_response, {'requests': [e for e in entries if e['path'] == wanted]})
        if path == '/__spike/probe' and method == 'GET':
            return self.respond(start_response, 200, probe_page(self.port, self.probe_port, self.probe_host), 'text/html; charset=utf-8')
        if path == '/__spike/probe-frame' and method == 'GET':
            return self.respond(start_response, 200, probe_frame_page(self.port), 'text/html; charset=utf-8')
        return self.json(start_response, {'error': 'not found'}, 404)


def serve_probe_frames(host: str, probe_port: int, port: int) -> http.server.ThreadingHTTPServer:
    """A second origin for the cross-origin iframe in the channel audit."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            body = probe_frame_page(port) if self.path.split('?')[0] == '/__spike/probe-frame' else b'not found'
            self.send_response(200 if body != b'not found' else 404)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer((host, probe_port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def recipe_payload(name: str, steps: int, ingredients: int) -> dict:
    return {
        'name': name,
        'description': 'Seeded for the P1-0 navigator spike. Long enough to scroll.',
        'servings': 4,
        'tags': ['spike'],
        'ingredients': [f'{i + 1} cup ingredient number {i + 1}' for i in range(ingredients)],
        'steps': [f'Step {i + 1}: stir, wait, and check the pan before moving on to the next step.' for i in range(steps)],
    }


def http_json(opener, method: str, url: str, payload: object | None = None) -> tuple[int, object]:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={
        'Content-Type': 'application/json', 'Accept': 'application/json',
    })
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b'null')
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b'null')


def seed(base: str) -> list[str]:
    """Creates the spike account through /api/setup and two recipes with its session."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    status, body = http_json(opener, 'POST', f'{base}/api/setup', {
        'username': SPIKE_USER, 'password': SPIKE_PASSWORD, 'confirm_password': SPIKE_PASSWORD,
    })
    if status != 200:
        raise RuntimeError(f'/api/setup returned {status}: {body}')
    ids = []
    for name, steps, ingredients in (('Spike shakshuka', 40, 18), ('Spike lentil soup', 30, 14)):
        status, body = http_json(opener, 'POST', f'{base}/api/kitchen/recipes', recipe_payload(name, steps, ingredients))
        if status != 201 or not isinstance(body, dict):
            raise RuntimeError(f'creating {name!r} returned {status}: {body}')
        ids.append(str(body['id']))
    return ids


def wait_for(url: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, socket.timeout):
            time.sleep(0.2)
    raise RuntimeError(f'{url} did not answer within {seconds:.0f} s')


def dist_digest(dist: Path) -> str:
    digest = hashlib.sha256()
    for file in sorted(p for p in dist.rglob('*') if p.is_file()):
        digest.update(file.relative_to(dist).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--dist', type=Path, default=REPO / 'ui' / 'frontend' / 'dist', help='a VITE_PAR_SPIKE=1 build')
    parser.add_argument('--host', default='127.0.0.1', help='bind address; the emulator reaches the host loopback as 10.0.2.2')
    parser.add_argument('--port', type=int, default=5006)
    parser.add_argument('--probe-port', type=int, default=5007, help='second origin for the channel audit iframe')
    parser.add_argument('--probe-host', default='10.0.2.2', help='host the app uses to reach --probe-port')
    parser.add_argument('--out', type=Path, default=None, help='where fixture.json, samples.jsonl and requests.jsonl go')
    parser.add_argument('--data-dir', type=Path, default=None, help='defaults to a fresh temporary directory')
    args = parser.parse_args()

    dist = args.dist.resolve()
    if not (dist / 'index.html').is_file():
        print(f'serve.py: {dist}/index.html not found; build with VITE_PAR_SPIKE=1 first', file=sys.stderr)
        return 2
    out = (args.out or Path(tempfile.mkdtemp(prefix='par-spike-out-'))).resolve()
    out.mkdir(parents=True, exist_ok=True)
    data_dir = (args.data_dir or Path(tempfile.mkdtemp(prefix='par-spike-data-'))).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    for key in STRIPPED_ENV:
        os.environ.pop(key, None)
    os.environ.update({
        'AUTH_MODE': 'local',
        'DATA_DIR': str(data_dir),
        # A fresh key per run, so the app never writes ui/.flask_secret_key.
        'FLASK_SECRET_KEY': secrets.token_hex(32),
        'SESSION_COOKIE_SECURE': 'false',
        # Turns on /api/mobile/* for the P0-9 handoff; fresh per run, like the Flask key.
        'JWT_SECRET_KEY': secrets.token_hex(32),
    })
    sys.path[:0] = [str(REPO), str(REPO / 'ui')]
    os.chdir(REPO)
    import app as par_app  # noqa: E402 - must follow the environment above
    import nutrition  # noqa: E402

    # Offline and repeatable: seeding would otherwise ask Open Food Facts about every ingredient.
    nutrition._lookup_enabled = lambda: False
    par_app.FRONTEND_DIST = str(dist)
    fixture: dict = {'recipeIds': [], 'user': SPIKE_USER}
    faults = Faults()
    par_app.app.wsgi_app = SpikeMiddleware(
        par_app.app.wsgi_app, out=out, fixture=fixture, faults=faults,
        port=args.port, probe_port=args.probe_port, probe_host=args.probe_host,
    )

    server = threading.Thread(
        target=par_app.socketio.run, args=(par_app.app,),
        kwargs={'host': args.host, 'port': args.port, 'allow_unsafe_werkzeug': True, 'use_reloader': False, 'log_output': False},
        daemon=True,
    )
    server.start()
    base = f'http://{"127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host}:{args.port}'
    wait_for(f'{base}/healthz', 60)
    fixture['recipeIds'] = seed(base)
    serve_probe_frames(args.host, args.probe_port, args.port)

    (out / 'fixture.json').write_text(json.dumps({
        'base_url': base,
        'android_base_url': f'http://10.0.2.2:{args.port}',
        'user': SPIKE_USER,
        'recipe_ids': fixture['recipeIds'],
        'data_dir': str(data_dir),
        'dist': str(dist),
        'dist_sha256': dist_digest(dist),
        'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    }, indent=2) + '\n')
    print(f'PAR_SPIKE_BASE_URL={base}', flush=True)
    print(f'PAR_SPIKE_OUT={out}', flush=True)

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    while not stop.is_set() and server.is_alive():
        stop.wait(1)
    return 0


if __name__ == '__main__':
    sys.exit(main())
