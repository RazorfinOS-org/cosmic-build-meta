"""Exercise the workflow gate and generated BST config without contacting a CAS."""
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Config(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        action = ROOT / '.github/actions/generate-bst-ci-config/action.yml'
        self.script = textwrap.dedent(action.read_text().split('      run: |\n', 1)[1])

    def generate(self, remote, **options):
        flag = str(remote).lower()
        env = dict(PATH=os.environ['PATH'], ENABLE_REMOTE_EXECUTION=flag, ENABLE_PUSH=flag,
                   GITHUB_ENV=str(self.root / 'env'), REMOTE_JOBS='16', CASD_SOCKET=str(self.root / 'casd.sock'),
                   CASD_CLIENT_CERT='sample-certificate', CASD_CLIENT_KEY='sample-private-key')
        return subprocess.run(['bash', '-c', self.script], cwd=self.root, text=True, capture_output=True,
                              env=env | options)

    def config(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        config = (self.root / 'buildstream-ci.conf').read_text()
        self.assertNotIn('sample-', config + result.stdout + result.stderr)
        return config

    def test_authenticated_build_has_one_storage_service_and_three_write_queues(self):
        config = self.config(self.generate(True))
        self.assertEqual(config.count('storage-service:'), 1)
        self.assertEqual(config.count('push: true'), 3)
        self.assertIn('remote-execution:', config)
        self.assertIn('max-jobs: 16', config)
        self.assertIn('builders: 2', config)
        self.assertIn('fetchers: 32', config)
        for name in ('client.crt', 'client.key'):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o600)

    def test_missing_credentials_do_not_fall_back_to_local_builds(self):
        for options in ({'CASD_CLIENT_CERT': ''}, {'CASD_CLIENT_KEY': ''}, {'REMOTE_JOBS': '0'},
                        {'ENABLE_PUSH': 'false'}):
            with self.subTest(options=options):
                self.assertNotEqual(self.generate(True, **options).returncode, 0)
                self.assertFalse((self.root / 'buildstream-ci.conf').exists())

    def test_build_can_use_socket_without_copying_a_key(self):
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(self.root / 'casd.sock'))
            config = self.config(self.generate(True, CASD_CLIENT_KEY='', CASD_CLIENT_CERT=''))
        self.assertIn('url: unix:', config)
        self.assertIn('keepalive-time: 360', config)
        self.assertIn('BST_PODMAN_EXTRA_ARGS=', (self.root / 'env').read_text())
        self.assertFalse((self.root / 'client.key').exists())

    def test_consumer_never_gets_socket_or_remote_execution(self):
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(self.root / 'casd.sock'))
            config = self.config(self.generate(False))
        self.assertIn('https://cache.projectbluefin.io:11002', config)
        for term in ('push: true', 'remote-execution:', 'storage-service:', 'unix:'):
            self.assertNotIn(term, config)
        self.assertFalse((self.root / 'env').exists())


class Publication(unittest.TestCase):
    def test_sbom_creates_output_directory_on_clean_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'Justfile').write_bytes((ROOT / 'Justfile').read_bytes())
            # Stand in for the container writing to the bind-mounted checkout.
            podman = root / 'podman'
            podman.write_text("#!/bin/sh\necho '{\"packages\":[{}]}' > build/cosmic.spdx.json\n")
            podman.chmod(0o755)
            env = dict(HOME=tmp, PATH=f"{tmp}:{os.environ['PATH']}", GIT_DIR=str(ROOT / '.git'))
            subprocess.run(['just', 'sbom', 'cosmic'], cwd=root, env=env, check=True, stdout=subprocess.PIPE)


class Gate(unittest.TestCase):
    def test_only_a_requested_same_repository_build_is_required(self):
        workflow = (ROOT / '.github/workflows/build.yml').read_text()
        script = textwrap.dedent(workflow.split('  build-ok:\n', 1)[1].split('        run: |\n', 1)[1])
        base = dict(GITHUB_EVENT_NAME='pull_request', VALIDATE='success', LABELED='true', SAME_REPO='true',
                    CHECK='success', CURRENT='true', BUILD='success')

        def passed(**options):
            return subprocess.run(['bash', '-c', script], env=base | options).returncode == 0

        self.assertTrue(passed())
        self.assertTrue(passed(CURRENT='false', BUILD='skipped'))
        self.assertTrue(passed(LABELED='false', SAME_REPO='false', CHECK='skipped', BUILD='skipped'))
        self.assertFalse(passed(LABELED='false', VALIDATE='failure'))
        for case in ({'SAME_REPO': 'false'}, {'CURRENT': ''}, {'CHECK': 'failure'}, {'BUILD': 'failure'},
                     {'BUILD': 'skipped'}, {'BUILD': 'cancelled'}, {'VALIDATE': 'skipped'}):
            with self.subTest(options=case):
                self.assertFalse(passed(**case))
