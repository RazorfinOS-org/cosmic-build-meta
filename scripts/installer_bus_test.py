"""Run the Rust protocol test against the Python daemon with a fake disk.

Usage: dbus-run-session -- python3 -B scripts/installer_bus_test.py WORKSPACE
Requires Python dbus, GLib and pwquality. No system bus, root or VM needed.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import dbus.mainloop.glib
from gi.repository import GLib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'files/live-iso/installer'))
import daemon


class Fixture(daemon.Installer):
    def _authorize(self, sender):
        if self._bus.get_unix_user(sender) != os.getuid():
            raise daemon.Denied('Not the test user')

    def _install(self, disk, encrypt, want_sb):
        assert disk == '/dev/fixture' and encrypt and not want_sb
        assert self._passphrase == 'Test-only!wombat-7_tessera'
        assert self._passphrase not in Path(daemon.STATE).read_text()
        self._passphrase = ''
        self._state = 'finished'
        self._save()


def main(workspace):
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    loop = GLib.MainLoop()
    bus = dbus.SessionBus()
    name = dbus.service.BusName('dev.cosmonaut.InstallerTest', bus, do_not_queue=True)
    fixture = daemon.disks.Disk('fixture', 'only-in-memory', 'Mock', 'test', 40 << 30, False, '')
    with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            daemon, WORK=tmp, STATE=tmp + '/state', AUTOSTART=tmp + '/desktop',
            CERT=tmp + '/no-cert', LAUNCHER=tmp + '/launcher', has_tpm2=lambda: False,
            secure_boot_enabled=lambda: False, installable_disks=lambda: [fixture],
            subprocess=None):
        service = Fixture(bus, loop)
        # Run the fake worker synchronously: no real thread, no timing assumptions.
        with patch.object(daemon, 'threading', SimpleNamespace(Thread=GLibWorker)):
            test = subprocess.Popen(['cargo', 'test', '--frozen', '-p', 'cosmonaut-installer',
                                     '--features', 'libcosmic/a11y,libcosmic/dbus-config,libcosmic/multi-window',
                                     '--bin', 'cosmic-install', '--', '--ignored', '--exact',
                                     'installer_protocol'], cwd=workspace)

            def finished():
                if test.poll() is None:
                    return True
                loop.quit()
                return False

            GLib.timeout_add(100, finished)
            loop.run()
            test.wait(timeout=10)
            if test.returncode or service._state != 'finished' or service._key or Path(daemon.STATE).exists():
                raise SystemExit('Installer protocol or acknowledgement failed')
    del name


class GLibWorker:
    def __init__(self, target, args, daemon):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


if __name__ == '__main__':
    main(sys.argv[1])
