"""Regression checks for the platform pins and the disposable QEMU harness."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_platform as platform_check
import iso_install_guest as guest
import iso_install_test as install
import iso_smoke_boot as smoke
import live_iso


class Platform(unittest.TestCase):
    regular = '  ref: v7.3.8-0-g' + 'a' * 40
    gaming = "  ogc-localversion: '-ogc1'\n  track: v7.3.*-ogc*\n  ref: v7.3.8-ogc2-0-g" + 'b' * 40

    def test_ogc_sync_only_changes_stamp(self):
        with self.assertRaisesRegex(ValueError, '--sync-ogc'):
            platform_check.check_kernel(self.regular, self.gaming)
        fixed = platform_check.check_kernel(self.regular, self.gaming, sync=True)
        self.assertEqual(fixed, self.gaming.replace('-ogc1', '-ogc2'))
        self.assertEqual(platform_check.check_kernel(self.regular, fixed), fixed)

    def test_ambiguous_or_non_release_pins_cannot_be_synced(self):
        for pin in (self.gaming + '\n' + self.gaming, self.gaming.replace('v7.3', 'v7.4'),
                    self.gaming.replace('-0-g', '-1-g'), self.gaming.replace('ogc2', 'rc1')):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                platform_check.check_kernel(self.regular, pin, sync=True)

    def test_hyperv_daemons_follow_the_regular_kernel(self):
        elements = platform_check.ROOT / 'elements'
        regular = (elements / 'core-deps/linux-fdsdk.bst').read_text()
        daemons = (elements / platform_check.HYPERV).read_text()
        platform_check.check_hyperv(regular, daemons)
        with self.assertRaisesRegex(ValueError, 'regular kernel source'):
            platform_check.check_hyperv(regular, daemons.replace('-0-g', '-1-g'))

    def test_nvidia_version_must_match_both_names(self):
        source = (platform_check.ROOT / 'elements/cosmic-deps-nvidia/nvidia-drivers.bst').read_text()
        platform_check.check_nvidia(source)
        for key in ('filename: ', 'url: ', 'nvidia-version: ', 'ref: '):
            with self.subTest(key=key), self.assertRaises(ValueError):
                platform_check.check_nvidia(source.replace('\n  ' + key, '\n  ' + key + 'x'))


class Media(unittest.TestCase):
    def test_just_default_arguments(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(live_iso, 'OUT', Path(tmp)), \
                patch.object(live_iso, 'run') as run, patch.object(live_iso.shutil, 'rmtree'):
            Path(tmp, 'cosmic-live.json').write_text('{}')
            with patch('builtins.print'):
                self.assertEqual(live_iso.main(['', '']), 0)
            self.assertEqual(run.call_args_list[0].args[0], ['just', 'bst', 'build', 'iso/live.bst'])

    def test_local_checkout_uses_the_same_sandbox_without_an_extra_copy(self):
        origin = 'ghcr.io/razorfinos-org/cosmic-nvidia-gaming:nightly'
        with tempfile.TemporaryDirectory() as tmp, patch.object(live_iso, 'OUT', Path(tmp)), \
                patch.object(live_iso, 'run') as run, patch('builtins.print'):
            (Path(tmp) / 'cosmic-live.json').write_text('{}')
            image = Path(tmp) / 'image'
            image.mkdir()
            (image / 'index.json').write_text(json.dumps({'manifests': [
                {'annotations': {'org.opencontainers.image.ref.name': origin}}]}))
            with patch.object(live_iso.shutil, 'rmtree'):
                self.assertEqual(live_iso.main(['--artifact', 'cosmic-nvidia', origin]), 0)
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ['just', 'bst', 'build', 'oci/cosmic-nvidia/image.bst', 'iso/tools.bst'],
                ['just', 'bst', 'artifact', 'checkout', '--deps', 'none', '--directory',
                 '/src/.build-iso/image', 'oci/cosmic-nvidia/image.bst'],
                live_iso.sandbox_command(origin),
            ])

    def test_wrong_gaming_axis_fails_before_iso_assembly(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(live_iso, 'OUT', Path(tmp)), \
                patch.object(live_iso, 'run') as run:
            image = Path(tmp) / 'image'
            image.mkdir()
            (image / 'index.json').write_text('{"manifests":[{"annotations":{'
                '"org.opencontainers.image.ref.name":"ghcr.io/razorfinos-org/cosmic:nightly"}}]}')
            with self.assertRaisesRegex(ValueError, 'advertises'):
                live_iso.build_from_image('cosmic', 'ghcr.io/razorfinos-org/cosmic-gaming:nightly', artifact=True)
            self.assertEqual(run.call_count, 2)

    def test_no_local_or_immutable_update_refs(self):
        for bad in ('oci:/tmp/image', 'docker://ghcr.io/org/repo:tag', 'repo@sha256:dead',
                    'ghcr.io/org/repo@sha256:bad', 'ghcr.io/org/repo', 'a/b:nightly;echo'):
            self.assertTrue(live_iso.origin_problem(bad))
        self.assertFalse(live_iso.origin_problem('ghcr.io/razorfinos-org/cosmic:nightly'))

    def test_only_one_blank_serial_tagged_target(self):
        size = install.DISK_SIZE
        row = ['vdb', f'2|{guest.SERIAL}||{size}', '', 'virtio', size, False, '']
        self.assertEqual(guest.test_disk([row], guest.SERIAL, '2'), row)
        blank = row.copy()
        blank[1] = f'2|||{size}'
        self.assertEqual(guest.test_disk([blank], guest.SERIAL, '2'), blank)
        for serial, seq in [('', '2'), ('wrong', '2'), (guest.SERIAL, '3')]:
            with self.assertRaises(RuntimeError):
                guest.test_disk([blank], serial, seq)
        self.assertIn('serial=' + guest.SERIAL, install.target_arguments(Path('disk'))[-1])
        for devices in ([], [row, row]):
            with self.assertRaises(RuntimeError):
                guest.test_disk(devices, guest.SERIAL, '2')
        for i, value in [(0, 'vda'), (1, '2|wrong||1'), (1, '||'), (2, 'other'),
                         (1, f'2|wrong||{size}'), (3, 'usb'), (4, 1), (5, True), (6, 'mounted')]:
            wrong = row.copy()
            wrong[i] = value
            with self.subTest(field=i), self.assertRaises(RuntimeError):
                guest.test_disk([wrong], guest.SERIAL, '2')

    def test_guest_requires_end_marker_and_fails_on_emergency(self):
        self.assertIsNone(install.result(guest.PASSED))
        self.assertEqual(install.result(f'{guest.PASSED} done\n{guest.END}'), (True, 'done'))
        self.assertFalse(install.result(f'{guest.FAILED}\n{guest.END}')[0])
        self.assertFalse(install.result(smoke.EMERGENCY)[0])

    def test_disk_requires_cleanup_not_live_desktop(self):
        key = 'systemd.extra-unit.cosmic-boot-check.service'
        self.assertIn('-u live ', smoke.CREDENTIALS[key])
        unit = smoke.installed_checks()[key]
        self.assertNotIn('-u live ', unit)
        self.assertIn('-u cosmic-initial-setup ', unit)
        self.assertIn('! getent passwd live', unit)
        self.assertIn('! -e /var/opt/cosmic-installer', unit)

    def test_origin_is_the_deployed_bootc_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            deploy = Path(tmp)
            with self.assertRaises(RuntimeError):
                guest.origin(deploy)
            (deploy / 'id').mkdir()
            ref = 'ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic-gaming:testing'
            (deploy / 'id/id.origin').write_text(f'[origin]\ncontainer-image-reference = {ref}\n')
            self.assertEqual(guest.origin(deploy), ref)
