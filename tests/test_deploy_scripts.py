"""scripts/deploy-needed.sh, registry-retry.sh and ci-changed.sh, used by the workflows.

Docker Hub limits pulls, so a CI run whose changes never reach an image must
not build one (deploy-needed.sh), and a rate-limit refusal is retried rather
than failing the deploy (registry-retry.sh).
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEEDED = os.path.join(ROOT, 'scripts', 'deploy-needed.sh')
RETRY = os.path.join(ROOT, 'scripts', 'registry-retry.sh')
CHANGED = os.path.join(ROOT, 'scripts', 'ci-changed.sh')


class DeployNeededTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'ci@example.invalid')
        self.git('config', 'user.name', 'ci')
        self.base = self.commit({'ui/app.py': 'v1', 'push-relay/relay.py': 'v1'})

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.repo, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for path, body in files.items():
            full = os.path.join(self.repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'w', encoding='utf-8') as handle:
                handle.write(body)
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'change')
        return self.git('rev-parse', 'HEAD')

    def needed(self, kind, last, target):
        result = subprocess.run(['bash', NEEDED, kind, last, target], cwd=self.repo,
                                check=True, capture_output=True, text=True)
        return result.stdout.strip()

    def test_app_skips_changes_outside_the_image(self):
        target = self.commit({
            'mobile/android/app/Main.kt': 'x',
            'docs/guide.txt': 'x',
            'ui/frontend/FRONTEND_SPEC.md': 'x',
            'contracts/fixtures/handshake.v1.json': '{}',
            '.github/workflows/release-android.yml': 'x',
            '.github/workflows/maestro.yml': 'x',
            'push-relay/relay.py': 'v2',
        })
        self.assertEqual(self.needed('app', self.base, target), 'false')

    def test_app_builds_for_any_other_change(self):
        for path in ('ui/app.py', 'contracts/parity.yaml', 'Dockerfile',
                     '.github/workflows/deploy.yml', 'mobile.txt'):
            with self.subTest(path=path):
                target = self.commit({path: f'changed {path}'})
                self.assertEqual(self.needed('app', self.base, target), 'true')

    def test_the_base_is_the_last_deployed_commit_not_the_previous_one(self):
        server = self.commit({'ui/app.py': 'v2'})
        target = self.commit({'mobile/x.kt': 'x'})
        self.assertEqual(self.needed('app', self.base, target), 'true')
        self.assertEqual(self.needed('app', server, target), 'false')

    def test_relay_builds_only_for_what_it_uses(self):
        app_only = self.commit({'ui/app.py': 'v2', 'mobile/x.kt': 'x'})
        self.assertEqual(self.needed('relay', self.base, app_only), 'false')
        for path in ('push-relay/relay.py', 'portainer/push-relay-stack.yml',
                     'scripts/portainer-deploy.sh', '.github/workflows/deploy-relay.yml'):
            with self.subTest(path=path):
                target = self.commit({path: f'changed {path}'})
                self.assertEqual(self.needed('relay', app_only, target), 'true')

    def test_in_doubt_it_builds(self):
        target = self.commit({'mobile/x.kt': 'x'})
        self.assertEqual(self.needed('app', '', target), 'true')
        self.assertEqual(self.needed('relay', '', target), 'true')
        self.assertEqual(self.needed('app', 'f' * 40, target), 'true')
        # Not an ancestor: the target is older than the recorded deploy (a rollback).
        self.assertEqual(self.needed('app', target, self.base), 'true')

    def test_an_already_deployed_commit_is_not_rebuilt(self):
        self.assertEqual(self.needed('app', self.base, self.base), 'false')
        self.assertEqual(self.needed('relay', self.base, self.base), 'false')


class RegistryRetryTests(unittest.TestCase):
    def run_retry(self, script):
        env = dict(os.environ, REGISTRY_RETRY_DELAY='0')
        with tempfile.TemporaryDirectory() as tmp:
            counter = os.path.join(tmp, 'n')
            body = f'n=$(( $(cat {counter} 2>/dev/null || echo 0) + 1 )); echo $n > {counter}; {script}'
            result = subprocess.run(['bash', RETRY, 'bash', '-c', body], env=env,
                                    capture_output=True, text=True)
            with open(counter, encoding='utf-8') as handle:
                return result, int(handle.read())

    def test_success_runs_once_and_keeps_stdout(self):
        result, tries = self.run_retry('echo out')
        self.assertEqual((result.returncode, tries, result.stdout), (0, 1, 'out\n'))

    def test_a_rate_limit_is_retried_until_it_passes(self):
        result, tries = self.run_retry(
            '[ $n -ge 2 ] && echo ok || { echo "toomanyrequests: You have reached your pull rate limit" >&2; exit 1; }')
        self.assertEqual((result.returncode, tries, result.stdout), (0, 2, 'ok\n'))

    def test_it_gives_up_after_three_tries(self):
        result, tries = self.run_retry('echo "unexpected status: 429 Too Many Requests" >&2; exit 7')
        self.assertEqual((result.returncode, tries), (7, 3))

    def test_stderr_is_passed_through_and_stdout_stays_clean(self):
        result, tries = self.run_retry('echo out; echo progress >&2')
        self.assertEqual((result.stdout, result.stderr, tries), ('out\n', 'progress\n', 1))

    def test_attempts_can_be_lowered_to_one_retry(self):
        env = dict(os.environ, REGISTRY_RETRY_DELAY='0', REGISTRY_RETRY_ATTEMPTS='2')
        result = subprocess.run(['bash', RETRY, 'bash', '-c', 'echo "429 Too Many Requests" >&2; exit 1'],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count('429 Too Many Requests'), 2)

    def test_other_failures_are_not_retried(self):
        result, tries = self.run_retry('echo "manifest unknown sha256:a429b" >&2; exit 3')
        self.assertEqual((result.returncode, tries), (3, 1))


class CiChangedTests(unittest.TestCase):
    """scripts/ci-changed.sh: CI builds images only when their inputs changed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'ci@example.invalid')
        self.git('config', 'user.name', 'ci')
        self.base = self.commit({'Dockerfile': 'v1', 'ui/app.py': 'v1'})

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.repo, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for path, body in files.items():
            full = os.path.join(self.repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, 'w', encoding='utf-8') as handle:
                handle.write(body)
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'c')
        return self.git('rev-parse', 'HEAD')

    def changed(self, event, *paths, **env):
        result = subprocess.run(['bash', CHANGED, *paths], cwd=self.repo, capture_output=True,
                                text=True, env=dict(os.environ, EVENT=event, **env))
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_a_push_compares_its_old_and_new_tips(self):
        head = self.commit({'ui/app.py': 'v2'})
        self.assertEqual(self.changed('push', 'Dockerfile', PUSH_BEFORE=self.base, SHA=head), 'false')
        self.assertEqual(self.changed('push', 'ui/', PUSH_BEFORE=self.base, SHA=head), 'true')

    def test_a_pull_request_compares_against_the_merge_base(self):
        self.git('checkout', '-q', '-b', 'topic')
        head = self.commit({'ui/app.py': 'v2'})
        self.git('checkout', '-q', 'main')
        main = self.commit({'Dockerfile': 'v2'})
        # The Dockerfile moved on main only: not this pull request's change.
        self.assertEqual(self.changed('pull_request', 'Dockerfile', PR_BASE=main, PR_HEAD=head), 'false')
        self.assertEqual(self.changed('pull_request', 'ui/', PR_BASE=main, PR_HEAD=head), 'true')

    def test_glob_pathspecs_match(self):
        head = self.commit({'requirements-dev.txt': 'x'})
        self.assertEqual(self.changed('push', 'requirements*.txt', PUSH_BEFORE=self.base, SHA=head), 'true')

    def test_in_doubt_it_builds(self):
        head = self.commit({'ui/app.py': 'v2'})
        self.assertEqual(self.changed('push', 'Dockerfile', PUSH_BEFORE='0' * 40, SHA=head), 'true')
        self.assertEqual(self.changed('push', 'Dockerfile', PUSH_BEFORE='f' * 40, SHA=head), 'true')
        self.assertEqual(self.changed('pull_request', 'Dockerfile', PR_HEAD=head), 'true')
        self.assertEqual(self.changed('schedule', 'Dockerfile', SHA=head), 'true')


GHCR = 'ghcr.io/pickeld/base/'
MIRROR = os.path.join(ROOT, '.github', 'workflows', 'mirror-base-images.yml')


def mirrored_copies():
    """The image:tag copies mirror-base-images.yml makes under ghcr.io/pickeld/base/."""
    import re
    with open(MIRROR, encoding='utf-8') as handle:
        body = handle.read()
    block = re.search(r'IMAGES: \|\n((?:\s+\S+=\S+\n)+)', body).group(1)
    return {line.split('=', 1)[1] for line in block.split()}


class NoSharedRegistryPullsTests(unittest.TestCase):
    """Pull only our own GHCR copies (mirror-base-images.yml).

    Docker Hub's pull limit, then mirror.gcr.io's per-minute quota shared by
    every GitHub runner, failed CI and deploys on 2026-12-03. There is no
    fallback on purpose: a tag missing from GHCR fails the build with a clear
    "not found" rather than quietly pulling from a shared registry.
    """

    def test_every_base_image_is_a_mirrored_copy(self):
        import glob
        import re
        copies = mirrored_copies()
        dockerfiles = glob.glob(os.path.join(ROOT, '**', 'Dockerfile*'), recursive=True)
        dockerfiles = [path for path in dockerfiles if 'node_modules' not in path]
        self.assertTrue(dockerfiles)
        for path in dockerfiles:
            with open(path, encoding='utf-8') as handle:
                for line in handle:
                    match = re.match(r'\s*FROM\s+(?:--\S+\s+)*(\S+)', line, re.IGNORECASE)
                    if match and match.group(1).lower() != 'scratch':
                        image = match.group(1)
                        with self.subTest(path=os.path.relpath(path, ROOT), image=image):
                            self.assertTrue(image.startswith(GHCR))
                            self.assertIn(image[len(GHCR):], copies)

    def test_every_buildx_builder_uses_the_mirrored_buildkit(self):
        self.assertIn('buildkit:buildx-stable-1', mirrored_copies())
        image = f'image={GHCR}buildkit:buildx-stable-1'
        for path in ('.github/workflows/ci.yml', '.github/workflows/deploy.yml',
                     '.github/workflows/deploy-relay.yml', 'build-and-push.sh'):
            with self.subTest(path=path):
                with open(os.path.join(ROOT, path), encoding='utf-8') as handle:
                    body = handle.read()
                builders = body.count('setup-buildx-action') + body.count('docker buildx create')
                self.assertGreater(builders, 0)
                self.assertEqual(body.count(image), builders)

    def test_no_workflow_names_a_shared_registry(self):
        import glob
        for path in glob.glob(os.path.join(ROOT, '.github', 'workflows', '*.yml')):
            with open(path, encoding='utf-8') as handle:
                body = handle.read()
            with self.subTest(workflow=os.path.basename(path)):
                self.assertNotIn('mirror.gcr.io/', body)

    def test_jobs_that_pull_log_in_to_ghcr(self):
        for name in ('ci.yml', 'deploy.yml', 'deploy-relay.yml'):
            with self.subTest(workflow=name):
                with open(os.path.join(ROOT, '.github', 'workflows', name), encoding='utf-8') as handle:
                    body = handle.read()
                self.assertIn('registry: ghcr.io', body)
                self.assertIn('packages: read', body)




LAST_DEPLOYED = os.path.join(ROOT, 'scripts', 'last-deployed-sha.sh')
FAKE_GH = r"""#!/usr/bin/env python3
import json, os, re, sys, zipfile, io
url = sys.argv[2]
pages = json.load(open(os.environ['FAKE_PAGES']))
m = re.search(r'/runs\?.*page=(\d+)', url)
if m:
    runs = pages[int(m.group(1)) - 1] if int(m.group(1)) <= len(pages) else []
    print(json.dumps({'workflow_runs': [
        {'id': r, 'event': 'workflow_run', 'head_repository': {'id': 1}, 'repository': {'id': 1}}
        for r in runs]}))
elif '/artifacts?name=' in url:
    run = int(url.split('/runs/')[1].split('/')[0])
    with open(os.environ['FAKE_LOG'], 'a') as log:
        log.write(f'{run}\n')
    if run == int(os.environ['FAKE_RECORD_RUN']):
        print(42)  # gh api --jq prints the selected id
elif url.endswith('/zip'):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('deployed-sha', os.environ['FAKE_SHA'] + '\n')
    sys.stdout.buffer.write(buf.getvalue())
"""


@unittest.skipUnless(shutil.which('jq') and shutil.which('unzip'), 'needs jq and unzip, as on the runners')
class LastDeployedShaTests(unittest.TestCase):
    """The record survives a long streak of runs that skipped the deploy (#229 review)."""

    def find(self, pages, record_run, max_pages=None):
        with tempfile.TemporaryDirectory() as tmp:
            gh = os.path.join(tmp, 'gh')
            with open(gh, 'w', encoding='utf-8') as handle:
                handle.write(FAKE_GH)
            os.chmod(gh, 0o755)
            with open(os.path.join(tmp, 'pages.json'), 'w', encoding='utf-8') as handle:
                json.dump(pages, handle)
            env = dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH'],
                       GITHUB_REPOSITORY='o/r', FAKE_PAGES=os.path.join(tmp, 'pages.json'),
                       FAKE_LOG=os.path.join(tmp, 'log'), FAKE_RECORD_RUN=str(record_run),
                       FAKE_SHA='a' * 40)
            if max_pages:
                env['LAST_DEPLOYED_MAX_PAGES'] = str(max_pages)
            result = subprocess.run(['bash', LAST_DEPLOYED, 'deploy.yml', 'app-deployed-sha'],
                                    env=env, capture_output=True, text=True)
            checked = open(env['FAKE_LOG']).read().split() if os.path.exists(env['FAKE_LOG']) else []
            return result.stdout.strip(), len(checked)

    def test_a_record_past_the_first_page_is_found(self):
        pages = [list(range(1, 101)), [101, 102]]
        self.assertEqual(self.find(pages, 101), ('a' * 40, 101))

    def test_it_stops_at_the_first_record(self):
        self.assertEqual(self.find([list(range(1, 101))], 3), ('a' * 40, 3))

    def test_no_record_within_the_page_limit_prints_nothing(self):
        pages = [list(range(1, 101)), [101]]
        self.assertEqual(self.find(pages, 101, max_pages=1), ('', 100))
        self.assertEqual(self.find([[1, 2]], 99), ('', 2))

class ReleaseGradleRetryTests(unittest.TestCase):
    """Maven Central's 429 failed two release builds (2026-12-03); Gradle does not retry it."""

    def test_every_release_gradle_build_retries_a_rate_limit(self):
        import re
        for name in ('release-apk.yml', 'release-play.yml'):
            with self.subTest(workflow=name):
                with open(os.path.join(ROOT, '.github', 'workflows', name), encoding='utf-8') as handle:
                    body = handle.read()
                calls = re.findall(r'^\s*(?:\S+=\S+\s+)*(\S*registry-retry\.sh\s+\\\n\s*)?\./gradlew\b', body, re.M)
                self.assertTrue(calls)
                self.assertTrue(all(calls), 'a ./gradlew call without registry-retry.sh')

if __name__ == '__main__':
    unittest.main()
