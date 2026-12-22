"""PR preview decisions. No registry, KVM, Podman or R2 access."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import iso_smoke_boot as smoke
import pr_test as pr

SHA = 'a' * 40
DIGEST = 'sha256:' + '1' * 64
IMAGE = f'{pr.REGISTRY}/cosmic-nvidia-gaming'
TAG = 'pr-70'


class Preview(unittest.TestCase):
    def test_live_media_inputs(self):
        for path in ('files/cosmic-installer/Cargo.toml', 'files/cosmic-installer/Cargo.lock',
                     'files/cosmic-installer/installer/view.rs', 'elements/iso/client.bst',
                     'patches/btrfs-progs/tool.patch', 'files/live-iso/installer/daemon.py',
                     'files/initramfs/run-module.sh', 'scripts/iso_smoke_boot.py', 'scripts/pr_test.py'):
            self.assertTrue(pr.iso_changed(['README.md', path]), path)
        self.assertFalse(pr.iso_changed(['docs/live-iso.md', 'elements/core/cosmic-files.bst', 'scripts/pr_test.py.bak']))

    @patch('pr_test.output')
    @patch('pr_test.capture')
    def test_only_current_revision_is_accepted(self, capture, output):
        args = argparse.Namespace(image=IMAGE, tag=TAG, head_sha=SHA)
        for labels in (None, {pr.REVISION: 'f' * 40}):
            capture.return_value = json.dumps({'Labels': labels, 'Digest': DIGEST})
            with self.assertRaises(ValueError):
                pr.resolve(args)
        output.assert_not_called()
        capture.return_value = json.dumps({'Labels': {pr.REVISION: SHA}, 'Digest': DIGEST})
        pr.resolve(args)
        output.assert_called_once_with('digest', DIGEST)

    def test_metadata_checks_both_digest_and_tracking_tag(self):
        origin = f'{IMAGE}:{TAG}'
        receipt = dict(manifest_digest=DIGEST, image_reference=origin, esp_mb=256)
        self.assertEqual(pr.metadata_problem(receipt, DIGEST, origin), '')
        for change in ({'image_reference': f'{IMAGE}:nightly'}, {'manifest_digest': 'stale'}, {'esp_mb': 257}):
            self.assertTrue(pr.metadata_problem(receipt | change, DIGEST, origin))

    def test_comment_only_advertises_recorded_variants_and_downloads(self):
        record = dict(sha=SHA, tag=TAG, digest=DIGEST)
        records = {'cosmic-nvidia-gaming': record}
        body = pr.comment_body(records, SHA, TAG)
        self.assertIn(f'bootc switch {IMAGE}:{TAG}', body)
        self.assertNotIn('cosmic:pr-70', body)
        self.assertNotIn('Live ISOs', body)
        record['iso'] = dict(name=pr.iso_name(IMAGE, TAG), size=4 << 30, sha256='b' * 64,
                             url='https://example.org/download', archive=True)
        self.assertIn('cosmic-nvidia-gaming-pr-70.iso (ZIP)', pr.comment_body(records, SHA, TAG))
        with self.assertRaises(ValueError):
            pr.comment_body(records, 'e' * 40, TAG)

    @patch.dict(os.environ, {}, clear=True)
    @patch('pr_test.append')
    @patch('pr_test.run')
    def test_actions_fallback_keeps_checksum_and_receipt_without_remote_writes(self, run, append):
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / pr.iso_name(IMAGE, TAG)
            iso.write_bytes(b'iso')
            receipt = Path(str(iso) + '.json')
            receipt.write_bytes(b'{}')
            note = Path(tmp) / 'note.json'
            pr.upload_iso(argparse.Namespace(iso=iso, rotate=False, note=note, skip_upload=False))
            run.assert_not_called()
            append.assert_any_call('GITHUB_OUTPUT', 'storage=actions')
            expected = ''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n' for p in (iso, receipt))
            self.assertEqual(Path(str(iso) + pr.CHECKSUM).read_text(), expected)
            self.assertEqual(json.loads(note.read_text())['url'], '')
            os.environ['R2_BUCKET'] = 'preview'
            with self.assertRaises(ValueError):
                pr.storage()

    def test_cleanup_rejects_channel_names(self):
        for tag in ('stable', 'pr-1.iso', 'nightly', 'pr-'):
            with self.assertRaises(ValueError):
                pr.delete_isos(argparse.Namespace(tag=tag))

    @patch('pr_test.build_iso')
    def test_build_iso_accepts_daily_filenames_but_not_paths(self, build):
        argv = ['pr_test.py', 'build-iso', '--image', IMAGE, '--tag', 'nightly', '--digest', DIGEST,
                '--logs', 'logs', '--out', 'out', '--name']
        for name in ('cosmic-nightly-x86_64.iso', 'cosmic-gaming-nightly-x86_64.iso'):
            with self.subTest(name=name), patch('sys.argv', argv + [name]):
                pr.main()
                self.assertEqual(build.call_args.args[0].name, name)
        build.reset_mock()
        for name in ('../cosmic.iso', '/tmp/cosmic.iso', 'cosmic.iso.json'):
            with self.subTest(name=name), patch('sys.argv', argv + [name]), patch('sys.stderr'):
                with self.assertRaises(SystemExit) as error:
                    pr.main()
                self.assertEqual(error.exception.code, 2)
        build.assert_not_called()

    def test_rotation_only_moves_the_requested_family_and_channel(self):
        latest = 'cosmic-nightly-x86_64.iso'
        backup = 'cosmic-nightly-x86_64-backup-1.iso'
        present = {latest, latest + pr.BUNDLE, backup, 'cosmic-stable-x86_64.iso', 'cosmic-pr-70.iso'}
        moves, deletes = pr.rotation_moves(present, latest)
        self.assertEqual(moves, [(backup, backup.replace('-1.iso', '-2.iso')),
                                 (latest + pr.BUNDLE, backup + pr.BUNDLE), (latest, backup)])
        self.assertFalse(deletes)

    @patch.dict(os.environ, {'GITHUB_ACTIONS': 'true', 'COSMIC_CI_KVM': '1'})
    @patch.object(Path, 'is_char_device', return_value=True)
    @patch('iso_smoke_boot.os.access', side_effect=[True, False])
    @patch('iso_smoke_boot.os.open', return_value=77)
    @patch('iso_smoke_boot.os.close')
    @patch('iso_smoke_boot.subprocess.run')
    def test_lost_acl_is_reacquired_for_second_vm(self, run, close, opened, access, device):
        smoke.prepare_kvm()
        smoke.prepare_kvm()
        self.assertEqual(opened.call_count, 2)
        run.assert_called_once_with(['sudo', '-n', 'setfacl', '-m', f'u:{os.getuid()}:rw', '/dev/kvm'], check=True)

    def boot(self, *attempts):
        with (tempfile.TemporaryDirectory() as tmp,
              patch('iso_smoke_boot.boot_once', side_effect=attempts) as once):
            log = Path(tmp) / 'cd.log'
            log.write_text('first')
            status = smoke.boot(Path('x.iso'), 'cd', 300, log)
            return status, once.call_count, sorted(path.name for path in Path(tmp).iterdir())

    def test_vm_that_hung_in_the_firmware_is_tried_once_more(self):
        started = f'{smoke.FIRMWARE_STARTED} Boot0002\n'
        silent = (1, '\x1b[2J\x1b[001;001H')
        self.assertEqual(self.boot(silent, (0, started)), (0, 2, ['cd-no-firmware.log']))
        self.assertEqual(self.boot(silent, silent)[:2], (1, 2))

    def test_image_that_started_and_failed_is_not_retried(self):
        started = f'{smoke.FIRMWARE_STARTED} Boot0002\n'
        self.assertEqual(self.boot((1, started)), (1, 1, ['cd.log']))
        self.assertEqual(self.boot((1, started + smoke.EMERGENCY))[:2], (1, 1))
