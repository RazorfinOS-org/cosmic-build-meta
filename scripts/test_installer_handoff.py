"""No running systemd, storage, account, or display manager is touched."""
import tomllib
import unittest
from unittest.mock import Mock, call, patch

from test_migration import INSTALLER, daemon
import iso_install_test as vm
import iso_install_guest as guest


class Handoff(unittest.TestCase):
    def setUp(self):
        self.installer = daemon.Installer.__new__(daemon.Installer)
        self.calls = Mock()
        self.installer._painted = self.calls.painted
        self.installer._handoff_from = 107
        self.installer._cover = False
        self.calls.clock.monotonic.return_value = 100
        self.calls.session.return_value = 'c1'
        self.enterContext(patch.multiple(daemon, time=self.calls.clock, run=self.calls.run,
                                        quiet=self.calls.quiet, log=Mock(),
                                        active_session=self.calls.session,
                                        setup_ready=self.calls.ready, strip_autologin=self.calls.strip))

    def test_handoff_order_and_readiness(self):
        # A transient wizard process must not count as a working seat.
        self.calls.ready.side_effect = [True, False, True, True]
        self.installer._hand_over()
        self.assertFalse(self.installer._cover)
        self.assertEqual(self.calls.mock_calls, [
            call.clock.monotonic(), call.clock.sleep(7), call.painted.clear(), call.painted.wait(timeout=3),
            call.session('live', 'tty1'), call.run('systemctl', 'start', '--no-block', daemon.SETUP_UNIT),
            call.clock.monotonic(), call.clock.monotonic(), call.ready(), call.clock.sleep(1), call.ready(),
            call.clock.sleep(0.25), call.clock.monotonic(), call.ready(), call.clock.sleep(1), call.ready(),
            call.run('systemctl', 'stop', 'greetd.service'), call.quiet('loginctl', 'terminate-user', 'live'),
            call.strip()])

    def test_timeout_returns_to_live_session_without_terminating_it(self):
        self.calls.clock.monotonic.side_effect = [115, 115, 170]
        with self.assertRaisesRegex(RuntimeError, 'did not become ready'):
            self.installer._hand_over()
        self.calls.clock.sleep.assert_called_once_with(0)
        self.assertFalse(self.installer._cover)
        self.calls.run.assert_called_once_with('systemctl', 'start', '--no-block', daemon.SETUP_UNIT)
        self.assertEqual(self.calls.quiet.call_args_list, [call('systemctl', 'stop', daemon.SETUP_UNIT),
                                                           call('loginctl', 'activate', 'c1')])
        self.calls.strip.assert_not_called()

    def test_do_not_steal_another_seat(self):
        self.calls.session.return_value = ''
        with self.assertRaisesRegex(RuntimeError, 'not active'):
            self.installer._hand_over()
        self.calls.run.assert_not_called()
        self.calls.quiet.assert_not_called()
        self.assertFalse(self.installer._cover)

    def test_two_greeters_use_distinct_runfiles_and_matching_installed_commands(self):
        data = INSTALLER / 'data'
        live = tomllib.loads((data / 'live.toml').read_text())
        setup = tomllib.loads((data / 'setup.toml').read_text())
        normal = tomllib.loads((INSTALLER.parents[1] / 'oci/greetd/config.toml').read_text())
        self.assertEqual((live['terminal']['vt'], setup['terminal']['vt']), (1, 2))
        self.assertNotEqual(live['general']['runfile'], setup['general']['runfile'])
        for key in ('initial_session', 'default_session'):
            self.assertEqual(setup[key], normal[key])
        self.assertEqual(setup['initial_session']['user'], daemon.SETUP_USER)
        self.assertIn('ConditionKernelCommandLine=cosmic.live', (data / daemon.SETUP_UNIT).read_text())


class Guest(unittest.TestCase):
    def test_install_probe_survives_live_greeter_stop(self):
        for mode in ('plain', 'tpm', 'passphrase'):
            unit = vm.credentials(mode)['systemd.extra-unit.cosmic-install-check.service']
            self.assertIn('Environment=TEST_UNLOCK=' + mode, unit)
            self.assertNotIn('Requires=greetd.service', unit)
        with self.assertRaises(ValueError):
            vm.credentials('other')

    def test_no_recovery_secret_in_request_log(self):
        self.assertNotIn(guest.PASSPHRASE, vm.CHECK_UNIT)
        self.assertNotIn('cryptsetup.passphrase', vm.credentials('plain'))

    def test_qr_has_white_quiet_zone_and_square_pixels(self):
        side, pixels = daemon.qr.pixels([[True]], scale=1)
        self.assertEqual(side, 9)
        self.assertEqual(pixels, b'\xff' * 120 + b'\0' * 3 + b'\xff' * 120)
