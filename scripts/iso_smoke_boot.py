#!/usr/bin/env python3
"""Boot a live ISO or an installed disk in QEMU and wait for the desktop.

usage: iso_smoke_boot.py IMAGE [--media usb|cd|disk] [--timeout SECONDS] [--log FILE]

The image is started under UEFI with Secure Boot off: a live ISO the way a
USB stick boots (a read-only disk with a partition table) or as an optical
disc, an installed disk image as a plain disk (it is not written to). The
guest has no network.

The guest reports on the serial port, through units handed to systemd as
credentials (the image is not changed, and its kernel command line has no
serial console). The boot passes when the display manager has started and
is still running ten seconds later. It fails at once when the system drops
to emergency mode. Only Flathub setup may fail in this offline guest.
A VM whose firmware never reaches a boot entry has not tested the image, so
it is started once more.

It needs qemu-system-x86_64, KVM and the edk2 firmware files, and it does not
log in or install anything.
"""
from __future__ import annotations

import argparse
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

FIRMWARE = [
    # (code, vars) as packaged by QEMU itself and by Debian/Ubuntu's ovmf.
    ("/usr/share/qemu/edk2-x86_64-code.fd", "/usr/share/qemu/edk2-i386-vars.fd"),
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/ovmf/OVMF_CODE.fd", "/usr/share/ovmf/OVMF_VARS.fd"),
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),
]
PREFIX = "cosmic-boot-check:"
PASSED = f"{PREFIX} display manager is running"
EMERGENCY = f"{PREFIX} emergency mode"
FAILED_UNITS = f"{PREFIX} failed units"
END = f"{PREFIX} end"
# OVMF prints this when it hands over to a boot entry, within seconds.
FIRMWARE_STARTED = "BdsDxe: starting"
FIRMWARE_TIMEOUT = 60

# systemd-debug-generator turns these credentials into units and drop-ins.
LIVE_CHECKS = """ExecStartPre=/usr/bin/pgrep -u live -x cosmic-install
ExecStartPre=/usr/bin/pgrep -u live -x cosmic-bg
ExecStartPre=/usr/bin/test -s /var/usrlocal/share/icons/hicolor/scalable/apps/dev.cosmonaut.Installer.svg
ExecStartPre=/usr/bin/systemctl is-active --quiet cosmic-installer.service"""
# The test does not create an account. The installed disk should resume OEM
# setup after removing the installer and live account, not boot live again.
DISK_CHECKS = """ExecStartPre=/usr/bin/pgrep -u cosmic-initial-setup -f ^/usr/bin/cosmic-initial-setup
ExecStartPre=/usr/bin/test ! -e /etc/cosmic-live-cleanup-pending
ExecStartPre=/usr/bin/test ! -e /var/opt/cosmic-installer
ExecStartPre=/usr/bin/test ! -e /etc/greetd/live.toml
ExecStartPre=/usr/bin/test ! -e /etc/greetd/setup.toml
ExecStartPre=/usr/bin/test ! -e /etc/systemd/system/cosmic-setup.service
ExecStartPre=/usr/bin/test ! -e /etc/systemd/system-generators/cosmic-live-gpu
ExecStartPre=/usr/bin/test ! -e /var/usrlocal/share/applications/dev.cosmonaut.Installer.desktop
ExecStartPre=/usr/bin/test ! -e /var/usrlocal/share/icons/hicolor/scalable/apps/dev.cosmonaut.Installer.svg
ExecStartPre=/bin/sh -ec '! getent passwd live && ! grep -qw cosmic.live /proc/cmdline'"""
CHECK_UNIT = f"""[Unit]
Description=Report the boot result on the serial port
Requires=greetd.service
After=greetd.service

[Service]
Type=oneshot
StandardOutput=file:/dev/ttyS0
ExecStartPre=/usr/bin/sleep 10
ExecStartPre=/usr/bin/systemctl is-active --quiet greetd.service
ExecStartPre=/usr/bin/pgrep -x cosmic-comp
{{checks}}
ExecStart=/usr/bin/echo {FAILED_UNITS}
ExecStart=-/usr/bin/systemctl list-units --failed --no-legend --plain
ExecStart=/usr/bin/echo {END}
ExecStart=/usr/bin/echo {PASSED}
"""
EMERGENCY_UNIT = f"""[Unit]
Description=Report emergency mode on the serial port
DefaultDependencies=no

[Service]
Type=oneshot
StandardOutput=file:/dev/ttyS0
ExecStart=/usr/bin/echo {EMERGENCY}
"""
CREDENTIALS = {
    "systemd.extra-unit.cosmic-boot-check.service": CHECK_UNIT.format(checks=LIVE_CHECKS),
    "systemd.extra-unit.cosmic-boot-emergency.service": EMERGENCY_UNIT,
    "systemd.unit-dropin.graphical.target": "[Unit]\nWants=cosmic-boot-check.service\n",
    "systemd.unit-dropin.emergency.target": "[Unit]\nWants=cosmic-boot-emergency.service\n",
}


def installed_checks() -> dict[str, str]:
    unit = CHECK_UNIT.format(checks=DISK_CHECKS)
    return {**CREDENTIALS, 'systemd.extra-unit.cosmic-boot-check.service': unit}


def credentials(items: dict[str, str] | None = None) -> list[str]:
    """The QEMU arguments that pass credentials (CREDENTIALS, unless others
    are given) to the guest's systemd."""
    arguments = []
    for name, text in (CREDENTIALS if items is None else items).items():
        encoded = base64.b64encode(text.encode()).decode()
        arguments += ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={encoded}"]
    return arguments


def failed_units(console: str) -> list[str]:
    """The failed units the guest listed, from the serial log."""
    if FAILED_UNITS not in console or END not in console:
        return []
    listing = console.split(FAILED_UNITS, 1)[1].split(END, 1)[0]
    return [line.split()[0] for line in listing.splitlines() if line.strip()]


def firmware() -> tuple[str, str]:
    for code, variables in FIRMWARE:
        if Path(code).exists() and Path(variables).exists():
            return code, variables
    sys.exit("no edk2/OVMF firmware found; install qemu's edk2 files or the ovmf package")


def command(iso: Path, media: str, code: str, variables: Path, serial: Path,
            extra: list[str] | None = None, items: dict[str, str] | None = None) -> list[str]:
    """The QEMU command line. `extra` adds devices, and `items` replaces the
    credentials: iso_install_test.py boots an ISO the same way with a disk
    to install on and its own units."""
    if media == "usb":
        # A virtio disk, not usb-storage: the firmware's reads from QEMU's
        # emulated USB stick return corrupt data in about one boot in three
        # on a nested-virtualization runner. The firmware and the image take
        # the same path either way: partition table, ESP, read-only medium.
        disk = ["-drive", f"if=none,id=iso,format=raw,readonly=on,file={iso}",
                "-device", "virtio-blk-pci,drive=iso,bootindex=1"]
    elif media == "cd":
        disk = ["-drive", f"if=none,id=iso,format=raw,readonly=on,media=cdrom,file={iso}",
                "-device", "ide-cd,drive=iso,bootindex=1"]
    else:
        # snapshot=on keeps the guest's writes out of the image file.
        disk = ["-drive", f"if=none,id=iso,format=raw,snapshot=on,file={iso}",
                "-device", "virtio-blk-pci,drive=iso,bootindex=1"]
    return [
        "qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", "4", "-m", "6G",
        "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,unit=1,file={variables}",
        *disk,
        *(extra or []),
        *credentials(installed_checks() if items is None and media == 'disk' else items),
        # No network: the guest runs an image under test, and a runner may
        # sit next to services that trust its network.
        "-nic", "none", "-vga", "none", "-device", "virtio-vga",
        "-display", "none", "-monitor", "none", "-serial", f"file:{serial}", "-no-reboot",
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--media", choices=("usb", "cd", "disk"), default="usb")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--log", type=Path, help="keep the serial log here")
    args = parser.parse_args()
    if not args.iso.is_file():
        sys.exit(f"{args.iso}: not a file")
    if shutil.which("qemu-system-x86_64") is None:
        sys.exit("qemu-system-x86_64 is not installed")
    return boot(args.iso, args.media, args.timeout, args.log)


def prepare_kvm() -> None:
    """Runner device events can reset an ACL between two QEMU processes."""
    if os.getenv('GITHUB_ACTIONS') != 'true' or os.getenv('COSMIC_CI_KVM') != '1':
        return
    if not Path('/dev/kvm').is_char_device():
        raise RuntimeError('No KVM device on this runner')
    if not os.access('/dev/kvm', os.R_OK | os.W_OK):
        subprocess.run(['sudo', '-n', 'setfacl', '-m', f'u:{os.getuid()}:rw', '/dev/kvm'], check=True)
    # Fail before QEMU with a clear host permission error, never fall back to TCG.
    os.close(os.open('/dev/kvm', os.O_RDWR))


class FirmwareHang(Exception):
    """The VM stopped before its firmware started the image."""


def boot(image: Path, media: str, timeout: int, log: Path | None,
         extra: list[str] | None = None, items: dict[str, str] | None = None) -> int:
    try:
        return boot_once(image, media, timeout, log, extra, items)
    except FirmwareHang as error:
        print(f"::warning::{image.name} ({media}): {error}; starting the VM again")
        if log:
            log.replace(log.with_name(f"{log.stem}-no-firmware{log.suffix}"))
    try:
        return boot_once(image, media, timeout, log, extra, items)
    except FirmwareHang as error:
        print(f"FAIL ({media}): {error} twice", file=sys.stderr)
        return 1


def boot_once(image: Path, media: str, timeout: int, log: Path | None,
              extra: list[str] | None = None, items: dict[str, str] | None = None) -> int:
    code, variables_template = firmware()
    with tempfile.TemporaryDirectory() as tmp:
        variables = Path(tmp) / "vars.fd"
        shutil.copyfile(variables_template, variables)
        serial = Path(tmp) / "serial.log"
        serial.touch()
        prepare_kvm()
        process = subprocess.Popen(command(image, media, code, variables, serial, extra, items),
                                   stdin=subprocess.DEVNULL)
        started = time.monotonic()
        result = f"the desktop did not start within {timeout} seconds"
        try:
            while time.monotonic() - started < timeout:
                time.sleep(2)
                console = serial.read_text(errors="replace")
                if PASSED in console:
                    result = ""
                    break
                if EMERGENCY in console:
                    result = "the system dropped to emergency mode"
                    break
                if process.poll() is not None:
                    result = f"QEMU exited with status {process.returncode}"
                    break
                if FIRMWARE_STARTED not in console and time.monotonic() - started > FIRMWARE_TIMEOUT:
                    raise FirmwareHang(f"no boot entry started within {FIRMWARE_TIMEOUT} seconds")
        finally:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
            if log:
                log.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(serial, log)
        elapsed = int(time.monotonic() - started)
        console = serial.read_text(errors="replace")
        for unit in failed_units(console):
            if unit == 'flathub-remote-add.service':
                print(f"::warning::{image.name}: {unit} failed during offline boot")
            else:
                result = result or f'{unit} failed during boot'
        if result:
            print(console[-3000:], file=sys.stderr)
            print(f"FAIL ({media}): {result}", file=sys.stderr)
            return 1
        print(f"PASS ({media}): desktop after {elapsed} seconds")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
