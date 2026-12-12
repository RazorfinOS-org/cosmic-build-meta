"""PR builds can read the public mirrors, but must not become cache writers."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

import pr_cache


class BuildConfig(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name)
        action = pr_cache.ROOT / '.github/actions/generate-bst-ci-config/action.yml'
        self.script = textwrap.dedent(action.read_text().split('      run: |\n', 1)[1])

    def generate(self, event='pull_request', **env):
        return subprocess.run(['bash', '-c', self.script], cwd=self.workspace,
                              env=dict(PATH=os.environ['PATH'], GITHUB_EVENT_NAME=event, **env),
                              text=True, capture_output=True)

    def test_public_artifact_and_source_reads_only(self):
        result = self.generate(ENABLE_REMOTE_EXECUTION='false', ENABLE_PUSH='false')
        self.assertEqual(result.returncode, 0, result.stderr)
        config = (self.workspace / 'buildstream-ci.conf').read_text()
        self.assertEqual(config.count('https://cache.projectbluefin.io:11001'), 2)
        self.assertEqual(config.count('https://cache.freedesktop-sdk.io:11001'), 2)
        self.assertEqual(config.count('push: false'), 4)
        self.assertEqual(config.count('override-project-caches: true'), 2)
        for forbidden in ('11002', 'push: true', 'auth:', 'remote-execution:', 'storage-service:'):
            self.assertNotIn(forbidden, config)
        self.assertFalse(list(self.workspace.glob('client.*')))
        self.assertIn('builders: 1', config)
        self.assertIn('max-jobs: 4', config)

    def test_privileged_pr_configuration_is_rejected_before_writing_files(self):
        for option in ('ENABLE_PUSH', 'ENABLE_REMOTE_EXECUTION', 'CASD_CLIENT_KEY', 'CASD_CLIENT_CERT'):
            with self.subTest(option=option):
                self.assertNotEqual(self.generate(**{option: 'true'}).returncode, 0)
                self.assertFalse(list(self.workspace.iterdir()))

    def test_main_execution_requires_both_credentials_and_never_logs_them(self):
        opts = dict(ENABLE_REMOTE_EXECUTION='true', ENABLE_PUSH='true', CASD_CLIENT_CERT='fake-cert')
        self.assertNotEqual(self.generate('push', **opts).returncode, 0)
        result = self.generate('push', **opts, CASD_CLIENT_KEY='fake-key')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('remote-execution:', result.stdout)
        self.assertEqual(result.stdout.count('push: true'), 3)
        self.assertNotIn('fake-', result.stdout + result.stderr)
        for file in ('client.key', 'client.crt'):
            self.assertEqual((self.workspace / file).stat().st_mode & 0o777, 0o600)


class BuildGate(unittest.TestCase):
    def test_required_check_fails_closed(self):
        workflow = (pr_cache.ROOT / '.github/workflows/build.yml').read_text()
        script = textwrap.dedent(workflow.split('  build-ok:\n', 1)[1].split('        run: |\n', 1)[1])
        base = dict(GITHUB_EVENT_NAME='pull_request', VALIDATE='success', FILTER='success',
                    BUILD='true', PREPARE='success', PR='success', STAGE='skipped',
                    MEDIA='skipped', PUBLISH='skipped')
        docs = dict(BUILD='false', PREPARE='skipped', PR='skipped')
        main = dict(GITHUB_EVENT_NAME='push', PREPARE='skipped', PR='skipped',
                    STAGE='success', MEDIA='success', PUBLISH='success')
        def passed(changes):
            return subprocess.run(['bash', '-c', script], env=base | changes).returncode == 0
        for good in ({}, docs, main):
            self.assertTrue(passed(good))
            for job in ('FILTER', 'VALIDATE'):
                self.assertFalse(passed(good | {job: 'failure'}))
        for job in ('PREPARE', 'PR'):
            self.assertFalse(passed({job: 'skipped'}))
        for job in ('STAGE', 'MEDIA', 'PUBLISH'):
            self.assertFalse(passed(main | {job: 'cancelled'}))
        self.assertFalse(passed(docs | {'BUILD': ''}))


class Transfers(unittest.TestCase):
    def test_only_skip_confirmed_public_hits(self):
        with patch.object(pr_cache, 'bst', return_value=' available a\nnot cached b\n   cached c\n'):
            self.assertEqual(pr_cache.missing(['a', 'b', 'c']), ['b', 'c'])
        for report in ('', 'available b', 'failed a'):
            with patch.object(pr_cache, 'bst', return_value=report), self.assertRaises(RuntimeError):
                pr_cache.missing(['a'])

    def test_avoid_sdk_and_stack_exports(self):
        with patch.object(pr_cache, 'bst', return_value='freedesktop-sdk.bst:components/bash.bst\n'
                          'core/cosmic-bg.bst\ncore/public-stacks/cosmic-session.bst\n'):
            self.assertEqual(pr_cache.targets('session'), ['core/cosmic-bg.bst'])

    def test_no_imports_in_publish_context(self):
        with patch.object(sys, 'argv', ['pr_cache.py', 'import', 'tools']), \
                patch.object(pr_cache, 'transfer') as transfer, contextlib.redirect_stderr(io.StringIO()):
            for env in ({'GITHUB_EVENT_NAME': 'push'}, {'CASD_CLIENT_KEY': 'fake'}):
                with patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit):
                    pr_cache.main()
            transfer.assert_not_called()

    def test_unexpected_target_not_passed_to_buildstream(self):
        def unpack(*args, **kwargs):
            destination = Path(args[0][-1])
            (destination / 'elements').write_text('oci/cosmic/image.bst\n')
        with tempfile.TemporaryDirectory() as tmp, patch.object(pr_cache, 'BUILD', Path(tmp)), \
                patch.object(subprocess, 'run', side_effect=unpack), patch.object(pr_cache, 'bst') as bst:
            with self.assertRaisesRegex(RuntimeError, 'Unexpected elements'):
                pr_cache.transfer('tools', export=False)
            bst.assert_not_called()
