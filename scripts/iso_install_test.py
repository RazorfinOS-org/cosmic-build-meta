#!/usr/bin/env python3
"""Install from a live ISO in QEMU, hand over to account setup, boot the result.

usage: iso_install_test.py ISO [--timeout SECONDS] [--log FILE] [--work DIR]

The ISO is booted the way iso_smoke_boot.py boots it, with a blank disk
beside it. iso_install_guest.py then runs inside the live session and does
what the installer application does over D-Bus: starts an install on that
disk, checks that the daemon hands the screen to account setup,
and waits for the install to finish. Its docstring says what it checks about
the hand-over. When it has passed and powered the guest off, the installed
disk is booted on its own and has to reach the display manager.

Nothing clicks and nothing is typed, so no account is made: the installed
disk starts account setup again. --unlock passphrase or tpm tests LUKS on
both boots. The guest has no network, so the image's Flatpaks
are not installed.

It needs what iso_smoke_boot.py needs, and about 16 GB in the work
directory for the installed disk.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import iso_install_guest as guest
import iso_smoke_boot as smoke

SCRIPTS = Path(__file__).resolve().parent
DISK_SIZE = 40 * 1024**3  # sparse; the install writes about 14 GB of it
CREDENTIAL = "cosmic-install-check"
CHECK_UNIT = f"""[Unit]
Description=Install from the live session and report on the serial port
# Stopping the live greeter on a successful handoff must not stop the test.
Wants=greetd.service
Requires=cosmic-installer.service
After=greetd.service cosmic-installer.service

[Service]
Type=oneshot
TimeoutStartSec=infinity
StandardOutput=file:/dev/ttyS0
StandardError=file:/dev/ttyS0
LoadCredential={CREDENTIAL}
ExecStart=/usr/bin/python3 %d/{CREDENTIAL}
"""


def credentials(mode='plain') -> dict[str, str]:
    """The units and the script the guest's systemd is handed."""
    if mode not in ('plain', 'passphrase', 'tpm'):
        raise ValueError('invalid unlock mode')
    return {
        "systemd.extra-unit.cosmic-install-check.service": CHECK_UNIT + f'Environment=TEST_UNLOCK={mode}\n',
        "systemd.extra-unit.cosmic-boot-emergency.service": smoke.EMERGENCY_UNIT,
        "systemd.unit-dropin.graphical.target": "[Unit]\nWants=cosmic-install-check.service\n",
        "systemd.unit-dropin.emergency.target": "[Unit]\nWants=cosmic-boot-emergency.service\n",
        CREDENTIAL: (SCRIPTS / "iso_install_guest.py").read_text(),
    }


def target_arguments(disk: Path) -> list[str]:
    """The disk to install on. The serial number gives the installer an
    identity to check before it erases the disk."""
    return ["-drive", f"if=none,id=target,format=raw,file={disk}",
            "-device", f"virtio-blk-pci,drive=target,serial={guest.SERIAL},bootindex=2"]


def result(console: str) -> tuple[bool, str] | None:
    """(passed, what the guest said), once the guest has reported."""
    if smoke.EMERGENCY in console:
        return False, "the system dropped to emergency mode"
    if guest.END not in console:
        return None
    for line in console.splitlines():
        if line.startswith(guest.PASSED):
            return True, line[len(guest.PASSED):].strip()
        if line.startswith(guest.FAILED):
            return False, line[len(guest.FAILED):].strip()
    return False, "the guest ended without a result"


def progress(console: str, seen: int) -> int:
    """Print the guest's report lines that are new since `seen`."""
    lines = [line for line in console.splitlines() if line.startswith(guest.PREFIX)]
    for line in lines[seen:]:
        print(line, flush=True)
    return len(lines)


@contextmanager
def virtual_tpm(work: Path, mode: str):
    """Restart only our own emulator, retaining its state between the two boots."""
    if mode != 'tpm':
        yield []
        return
    state = work / 'tpm'
    state.mkdir(exist_ok=True)
    socket = work / 'tpm.sock'
    socket.unlink(missing_ok=True)
    with subprocess.Popen(['swtpm', 'socket', '--tpm2', '--tpmstate', f'dir={state}',
                           '--ctrl', f'type=unixio,path={socket}', '--terminate']) as emulator:
        try:
            for _ in range(100):
                if emulator.poll() is not None:
                    raise RuntimeError('swtpm failed to start')
                if socket.is_socket():
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError('Timed out waiting for swtpm')
            yield ['-chardev', f'socket,id=chrtpm,path={socket}', '-tpmdev',
                   'emulator,id=tpm0,chardev=chrtpm', '-device', 'tpm-crb,tpmdev=tpm0']
        finally:
            if emulator.poll() is None:
                emulator.terminate()


def install(iso: Path, disk: Path, timeout: int, log: Path | None, work: Path,
            mode: str, extra: list[str]) -> str:
    """Run the install in the guest. Returns "" or what went wrong."""
    code, variables_template = smoke.firmware()
    variables = work / "install-vars.fd"
    shutil.copyfile(variables_template, variables)
    serial = work / "install-serial.log"
    serial.write_text("")
    command = smoke.command(iso, "usb", code, variables, serial,
                            extra=target_arguments(disk) + extra, items=credentials(mode))
    smoke.prepare_kvm()
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    started = time.monotonic()
    outcome: tuple[bool, str] | None = None
    seen = 0
    try:
        while time.monotonic() - started < timeout:
            time.sleep(2)
            console = serial.read_text(errors="replace")
            seen = progress(console, seen)
            outcome = result(console)
            if outcome is not None:
                break
            if process.poll() is not None:
                outcome = (False, f"QEMU exited with status {process.returncode} before the guest reported")
                break
        if outcome is None:
            outcome = (False, f"the guest did not report within {timeout} seconds")
        elif outcome[0]:
            # The guest powers off once its writes are on the disk.
            try:
                if process.wait(timeout=120) != 0:
                    outcome = (False, 'QEMU failed while shutting down the installed guest')
            except subprocess.TimeoutExpired:
                outcome = (False, "the guest did not power off after the install")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
        if log:
            log.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(serial, log)
    passed, said = outcome
    if not passed:
        print(serial.read_text(errors="replace")[-3000:], file=sys.stderr)
        return said
    print(f"PASS (install): {said}")
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--timeout", type=int, default=2700)
    parser.add_argument('--unlock', choices=('plain', 'tpm', 'passphrase'), default='plain')
    parser.add_argument("--log", type=Path, help="keep the install's serial log here; the installed disk's boot log goes beside it")
    parser.add_argument("--work", type=Path, help="where the installed disk is written (default: a temporary directory)")
    args = parser.parse_args()
    if not args.iso.is_file():
        sys.exit(f"{args.iso}: not a file")
    if shutil.which("qemu-system-x86_64") is None:
        sys.exit("qemu-system-x86_64 is not installed")

    with tempfile.TemporaryDirectory(dir=args.work) as tmp:
        work = Path(tmp)
        disk = work / "installed.raw"
        with disk.open("wb") as image:
            image.truncate(DISK_SIZE)
        with virtual_tpm(work, args.unlock) as extra:
            problem = install(args.iso, disk, args.timeout, args.log, work, args.unlock, extra)
        if problem:
            print(f"FAIL (install): {problem}", file=sys.stderr)
            return 1
        log = args.log and args.log.with_name(args.log.stem + '-installed-disk.log')
        items = smoke.installed_checks()
        if args.unlock == 'passphrase':
            # Only the disposable installed VM receives the test passphrase.
            items['cryptsetup.passphrase'] = guest.PASSPHRASE
        with virtual_tpm(work, args.unlock) as extra:
            return smoke.boot(disk, 'disk', 300, log, extra, items)


if __name__ == "__main__":
    raise SystemExit(main())
