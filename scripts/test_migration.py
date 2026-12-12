"""Exercise the real migration state transitions without running any system command."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, mock_open, patch

INSTALLER = Path(__file__).resolve().parents[1] / 'files/live-iso/installer'


def load_daemon():
    # The separate protocol test uses a real private bus. Here the decorators
    # are transparent and every command or device access must be a test double.
    def decorator(*args, **kwargs):
        return lambda method: method

    service = SimpleNamespace(Object=object, signal=decorator, method=decorator)
    dbus = SimpleNamespace(DBusException=Exception, service=service, mainloop=Mock())
    modules = {'dbus': dbus, 'dbus.service': service, 'dbus.mainloop': dbus.mainloop,
               'dbus.mainloop.glib': Mock(), 'gi.repository': SimpleNamespace(GLib=Mock()),
               'strength': Mock()}
    spec = importlib.util.spec_from_file_location('installer_daemon', INSTALLER / 'daemon.py')
    module = importlib.util.module_from_spec(spec)
    # The installer directory is a BuildStream local source. Bytecode here
    # would change the ISO cache key between build and checkout.
    with patch.dict(sys.modules, modules), patch.object(sys, 'dont_write_bytecode', True), \
            patch.object(sys, 'path', [str(INSTALLER), *sys.path]):
        spec.loader.exec_module(module)
    return module


daemon = load_daemon()


class BootArguments(unittest.TestCase):
    variant = ['modprobe.blacklist=nouveau', 'initcall_blacklist=simpledrm_platform_driver_init']
    live = ('ro root=LABEL=cosmic-live rootfstype=btrfs cosmic.live systemd.firstboot=no '
            'systemd.mask=boot.automount modprobe.blacklist=nouveau systemd.debug_shell=ttyS1 '
            'quiet nomodeset composefs.digest=?v1-sha512-12:abc').split()

    def test_mesa_switch_removes_nvidia_and_live_flags(self):
        args = daemon.installed_arguments(self.live, self.variant, True, False)
        self.assertEqual(args, ['rw', 'quiet', 'composefs.digest=v1-sha512-12:abc'])

    def test_encrypted_nvidia_boot_restores_variant_defaults_once(self):
        args = daemon.installed_arguments(self.live, self.variant, False, True)
        self.assertEqual(args, ['rw', 'quiet', *self.variant, daemon.UNLOCK_WAITS,
                                'composefs.digest=v1-sha512-12:abc'])


class Migration(unittest.TestCase):
    def setUp(self):
        self.service = daemon.Installer.__new__(daemon.Installer)
        self.service._target_identity = ('vdb', '15|fixture||100')
        self.events = Mock()
        self.events.commands.Popen.return_value.poll.return_value = 0
        self.events.commands.Popen.return_value.returncode = 0
        self.service._hand_over = self.events.handover
        self.service._progress = Mock()
        self.before = {'/dev/zram0': 128, '/dev/vda2': 1024}
        self.after = {'/dev/vdb2': 1152}
        self.devices = Mock(side_effect=[self.before, self.after])
        self.enterContext(patch.multiple(daemon, run=self.events.run, quiet=self.events.quiet,
                                         fs_devices=self.devices, subprocess=self.events.commands,
                                         log=Mock(), open=mock_open(read_data='15\n'), create=True))

    def test_setup_runs_after_target_add_before_seed_removal(self):
        self.assertEqual(self.service._migrate_devices('/dev/vdb2'), ['/dev/vda2'])
        self.assertEqual(self.events.mock_calls[:4], [
            call.run('btrfs', 'device', 'add', '-f', '/dev/vdb2', '/var'),
            call.handover(),
            call.run('btrfs', 'device', 'remove', '/dev/zram0', '/var'),
            call.commands.Popen(['btrfs', 'device', 'remove', '/dev/vda2', '/var'],
                                stdout=self.events.commands.PIPE, stderr=self.events.commands.PIPE, text=True)])
        self.events.run.assert_called_with('btrfs', 'filesystem', 'label', '/var', 'root')

    def test_greetd_failure_does_not_strand_filesystem_on_two_devices(self):
        self.events.handover.side_effect = RuntimeError('greetd failed')
        self.assertEqual(self.service._migrate_devices('/dev/vdb2'), ['/dev/vda2'])
        self.assertIn('Account setup did not start', self.service._message)

    def test_no_handoff_on_target_add_failure(self):
        self.events.run.side_effect = RuntimeError('failed to add')
        with self.assertRaisesRegex(RuntimeError, 'failed to add'):
            self.service._migrate_devices('/dev/vdb2')
        self.events.handover.assert_not_called()
        self.events.commands.Popen.assert_not_called()

    def test_reused_device_or_changed_layout_aborts_before_add(self):
        self.service._target_identity = ('vdb', '16|fixture||100')
        with self.assertRaisesRegex(RuntimeError, 'Target disk changed'):
            self.service._migrate_devices('/dev/vdb2')
        with self.assertRaisesRegex(RuntimeError, 'live filesystem changed'):
            self.service._migrate_devices('/dev/vdb2')
        self.events.run.assert_not_called()
        self.events.handover.assert_not_called()

    def test_remaining_seed_or_wrong_disk_prevents_completion(self):
        for remaining in ({}, self.before, {'/dev/vdc2': 1152}):
            self.devices.side_effect = [self.before, remaining]
            with self.subTest(remaining=remaining), self.assertRaisesRegex(RuntimeError, 'move completely'):
                self.service._migrate_devices('/dev/vdb2')
        self.assertNotIn(call.run('btrfs', 'filesystem', 'label', '/var', 'root'), self.events.mock_calls)
