"""scripts/deploy-needed.sh and scripts/registry-retry.sh, used by the deploy workflows.

Docker Hub limits pulls, so a CI run whose changes never reach an image must
not build one (deploy-needed.sh), and a rate-limit refusal is retried rather
than failing the deploy (registry-retry.sh).
"""

import os
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEEDED = os.path.join(ROOT, 'scripts', 'deploy-needed.sh')
RETRY = os.path.join(ROOT, 'scripts', 'registry-retry.sh')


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
            'mobile/android-next/app/Main.kt': 'x',
            'docs/guide.txt': 'x',
            'ui/frontend/FRONTEND_SPEC.md': 'x',
            'contracts/fixtures/handshake.v1.json': '{}',
            '.github/workflows/release-android.yml': 'x',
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

    def test_other_failures_are_not_retried(self):
        result, tries = self.run_retry('echo "manifest unknown sha256:a429b" >&2; exit 3')
        self.assertEqual((result.returncode, tries), (3, 1))


class NoDockerHubPullsTests(unittest.TestCase):
    """Docker Hub's pull limit failed the deploys (2026-12-03): pull only from mirror.gcr.io.

    There is no fallback on purpose: a tag the mirror lacks fails the build
    with a clear "not found" rather than quietly pulling from Docker Hub.
    """

    def test_every_base_image_comes_from_the_mirror(self):
        import glob
        import re
        dockerfiles = glob.glob(os.path.join(ROOT, '**', 'Dockerfile*'), recursive=True)
        dockerfiles = [path for path in dockerfiles if 'node_modules' not in path]
        self.assertTrue(dockerfiles)
        for path in dockerfiles:
            with open(path, encoding='utf-8') as handle:
                for line in handle:
                    match = re.match(r'\s*FROM\s+(?:--\S+\s+)*(\S+)', line, re.IGNORECASE)
                    if match and match.group(1).lower() != 'scratch':
                        with self.subTest(path=os.path.relpath(path, ROOT), image=match.group(1)):
                            self.assertTrue(match.group(1).startswith('mirror.gcr.io/'))

    def test_every_buildx_builder_uses_the_mirrored_buildkit(self):
        image = 'image=mirror.gcr.io/moby/buildkit:buildx-stable-1'
        for name in ('ci.yml', 'deploy.yml', 'deploy-relay.yml'):
            with self.subTest(workflow=name):
                with open(os.path.join(ROOT, '.github', 'workflows', name), encoding='utf-8') as handle:
                    body = handle.read()
                builders = body.count('setup-buildx-action') + body.count('docker buildx create')
                self.assertGreater(builders, 0)
                self.assertEqual(body.count(image), builders)


if __name__ == '__main__':
    unittest.main()
