"""Release gate tests. All registry and signing operations are fakes."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import channel


SHA = 'f' * 40
OLD = {image: 'sha256:' + str(i) * 64 for i, image in enumerate(channel.IMAGES)}
NEW = {image: 'sha256:' + str(i + 4) * 64 for i, image in enumerate(channel.IMAGES)}


class Channel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = self.root / 'channel.json'
        self.tags = OLD.copy()
        self.verify = self.enterContext(patch.object(channel, 'verify'))
        self.resolve = self.enterContext(patch.object(channel, 'resolve', side_effect=self.lookup))
        self.tag = self.enterContext(patch.object(channel, 'tag', side_effect=self.write))

    def lookup(self, image, destination, **kwargs):
        return self.tags.get(image)

    def write(self, image, digest, destination):
        self.assertTrue(self.journal.exists())
        self.tags[image] = digest

    def promote(self, **kwargs):
        channel.promote(NEW, SHA, 'stable', self.journal, **kwargs)

    def test_no_tag_writes_until_whole_set_verified(self):
        self.verify.side_effect = [None] * 7 + [RuntimeError('bad signature')]
        with self.assertRaisesRegex(RuntimeError, 'signature'):
            self.promote()
        self.tag.assert_not_called()
        self.assertFalse(self.journal.exists())

    def test_receipt_records_before_and_after_and_replay_is_idle(self):
        self.promote()
        self.assertEqual(self.tags, NEW)
        self.assertEqual(json.loads(self.journal.read_text()),
                         {'before': OLD, 'after': NEW, 'channel': 'stable', 'sha': SHA})
        for image in channel.IMAGES:
            self.verify.assert_any_call(image, NEW[image], SHA)
            self.verify.assert_any_call(image, OLD[image])
        self.tag.reset_mock()
        self.promote()
        self.tag.assert_not_called()

    def test_write_succeeded_but_readback_failed(self):
        def flaky(image, digest, destination):
            self.write(image, digest, destination)
            if image == 'cosmic-gaming' and digest == NEW[image]:
                raise RuntimeError('timeout')
        self.tag.side_effect = flaky
        with self.assertRaisesRegex(RuntimeError, 'timeout'):
            self.promote()
        self.assertEqual(self.tags, OLD)
        self.assertEqual(self.tag.call_count, 6)

    def test_concurrent_change_is_not_overwritten(self):
        def race(image, digest, destination):
            self.write(image, digest, destination)
            self.tags['cosmic-nvidia'] = 'sha256:' + 'a' * 64
        self.tag.side_effect = race
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.promote()
        self.assertEqual(self.tags['cosmic'], OLD['cosmic'])
        self.assertNotEqual(self.tags['cosmic-nvidia'], OLD['cosmic-nvidia'])
        self.assertNotEqual(self.tags['cosmic-nvidia'], NEW['cosmic-nvidia'])

    def test_partial_bootstrap_refused(self):
        del self.tags['cosmic']
        with self.assertRaisesRegex(RuntimeError, 'partially'):
            self.promote(bootstrap=True)
        self.tag.assert_not_called()
        self.tags.clear()
        self.promote(bootstrap=True)
        self.assertEqual(self.tags, NEW)

    def test_incomplete_set_refused(self):
        with self.assertRaises(ValueError):
            channel.promote({}, SHA, 'nightly', self.journal)
        self.tag.assert_not_called()

    def test_testing_requires_exact_main_publish_receipt(self):
        run = dict(path='.github/workflows/publish.yml', event='workflow_run', head_branch='main',
                   head_sha=SHA, head_repository={'full_name': channel.REPO}, conclusion='success')
        receipt = dict(channel='nightly', sha=SHA, after=NEW)
        for change in ({'event': 'pull_request'}, {'path': '.github/workflows/build.yml'},
                       {'head_sha': 'b' * 40}, {'conclusion': 'failure'}):
            with self.assertRaises(ValueError):
                channel.select('testing', run | change, receipt, self.root / 'invalid')
        self.assertEqual(channel.select('testing', run, receipt, self.root / 'ok'), SHA)

    def test_stable_and_rollback_require_the_correct_successful_run(self):
        run = {'path': '.github/workflows/promote.yml', 'head_branch': 'main',
               'head_repository': {'full_name': channel.REPO}, 'conclusion': 'success',
               'event': 'workflow_dispatch'}
        receipt = {'channel': 'testing', 'sha': SHA, 'after': NEW}
        target = self.root / 'receipts'
        for bad in ({'conclusion': 'failure'}, {'event': 'pull_request'}, {'head_branch': 'other'},
                    {'path': '.github/workflows/build.yml'}, {'head_repository': {'full_name': 'fork'}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                channel.select('stable', {**run, **bad}, receipt, target)
        with self.assertRaises(ValueError):
            channel.select('rollback', run, receipt, target)
        self.assertEqual(channel.select('stable', run, receipt, target), SHA)
        self.assertEqual(channel.receipts(target, SHA), NEW)
        with self.assertRaises(ValueError):
            channel.receipts(target, 'b' * 40)
        prior = {**receipt, 'channel': 'stable', 'after': OLD}
        channel.select('rollback', run, prior, self.root / 'rollback')
        self.assertEqual(channel.receipts(self.root / 'rollback', SHA), OLD)


class Registry(unittest.TestCase):
    @patch('channel.subprocess.run')
    def test_missing_tag_is_not_a_network_error(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, stderr=b'connection refused')
        with self.assertRaisesRegex(RuntimeError, 'connection refused'):
            channel.resolve('cosmic', 'testing', allow_missing=True)
        run.return_value.stderr = b'manifest unknown'
        self.assertIsNone(channel.resolve('cosmic', 'testing', allow_missing=True))
        with self.assertRaises(RuntimeError):
            channel.resolve('cosmic', 'testing')

    @patch('channel.subprocess.run')
    def test_only_existing_tags_allow_the_old_main_signer(self, run):
        run.side_effect = lambda cmd, **kw: subprocess.CompletedProcess(cmd, int(channel.IDENTITY in cmd))
        with self.assertRaises(RuntimeError):
            channel.verify('cosmic', NEW['cosmic'], SHA)
        self.assertTrue(all(channel.LEGACY_IDENTITY not in call.args[0] for call in run.call_args_list))
        channel.verify('cosmic', OLD['cosmic'])
        self.assertIn(channel.LEGACY_IDENTITY, run.call_args.args[0])

    @patch('channel.subprocess.run')
    def test_verify_matches_signature_and_source_commit(self, run):
        run.return_value = subprocess.CompletedProcess([], 0)
        channel.verify('cosmic', NEW['cosmic'], SHA)
        signature, provenance = [call.args[0] for call in run.call_args_list]
        self.assertIn(channel.IDENTITY, signature)
        self.assertIn(channel.ISSUER, signature)
        self.assertIn(channel.IDENTITY, provenance)
        self.assertIn(SHA, provenance)
        self.assertIn('oci://' + signature[-1], provenance)
        self.assertTrue(run.call_args.kwargs['check'])
