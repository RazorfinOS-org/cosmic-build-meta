#!/usr/bin/python3
"""Install daemon for the COSMIC live session.

The running live filesystem (btrfs seed plus zram) is moved onto the
target disk, encrypted unless the user turns that off, so the live session
becomes the installed system without a restart. The unprivileged libcosmic application drives it
over D-Bus.

Only an administrator in an active local session, or root, may call it. It
keeps running after the install, on a system that by then has real
accounts, and it can erase disks and holds the recovery key.

An install has two parts. Preparation can erase target data, but can be
retried without losing the live session. Once the session starts to move, a failure leaves the live
filesystem spread over two devices, and only a restart from the install
media recovers.
"""
import fcntl
import grp
import json
import os
import pwd
import re
import secrets
import signal
import struct
import subprocess
import sys
import threading
import time
import tomllib
import traceback

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

import disks
import origin
import qr
import strength

BUS = 'dev.cosmonaut.Installer1'
OBJ = '/dev/cosmonaut/Installer'
ADMIN_GROUP = 'wheel'
CERT = '/usr/lib/cosmic/secure-boot/cosmic-secure-boot.der'
MOK_PASSWORD = 'cosmic'
WORK = '/run/cosmic-installer'
STATE = f'{WORK}/state.json'
MAPPING = 'cosmic-live-target'
CRYPTSETUP = '/usr/lib/systemd/systemd-cryptsetup'
CLEANUP_MARKER = '/etc/cosmic-live-cleanup-pending'
AUTOSTART = '/etc/xdg/autostart/dev.cosmonaut.Installer.desktop'
LAUNCHER = '/var/usrlocal/share/applications/dev.cosmonaut.Installer.desktop'
LIVE_USER = 'live'
# The first regular boot retries any incomplete Flatpak downloads.
APPS_UNIT = 'cosmic-flatpak-preinstall'
# Only the non-secret unit result is public and outlives acknowledgement.
APPS_RESULT = '/run/cosmic-flatpak-result'
SETUP_UNIT = 'cosmic-setup.service'
SETUP_USER = 'cosmic-initial-setup'
MIN_PROGRESS = 7.0
SETUP_TIMEOUT = 45.0
LIVE_OVERRIDE = '/etc/systemd/system/greetd.service.d/90-live.conf'
LIVE_FS = '/var'  # writable mount of the live btrfs; /sysroot is read-only
FS_IOC_ENABLE_VERITY = 0x40806685
NO_TPM = ("This computer has no TPM 2.0 security chip, or it is turned off "
          "in the firmware setup. The disk can be unlocked with a passphrase "
          "instead.")
# How an encrypted disk opens at startup: by itself with the TPM, or with a
# passphrase the user types. The recovery key opens it either way.
UNLOCK_TPM, UNLOCK_PASSPHRASE = 'tpm', 'passphrase'
UNLOCK_WAITS = 'rootflags=x-systemd.device-timeout=infinity'
STOPPED = ('The installer stopped unexpectedly. Restart from the install '
           'media to try again.')
# What logind refuses while the disk is written: suspending or shutting down
# in the middle leaves the session spread over two devices. The install
# outlives the live session (account setup takes the screen while it runs),
# so the block is the daemon's, not a session's.
BLOCKED = ('sleep:shutdown:handle-lid-switch:handle-suspend-key:'
           'handle-hibernate-key')

# %s is the root partition. The partition label would not do: another disk
# can carry a partition with the same label.
RESEAL_UNIT = """[Unit]
Description=Seal disk encryption to the Secure Boot state
ConditionSecurity=uefi-secureboot
ConditionPathExists=/etc/cosmic-tpm-reseal-pending
After=tpm2.target

[Service]
Type=oneshot
ExecStart=/usr/bin/systemd-cryptenroll --unlock-tpm2-device=auto --wipe-slot=tpm2 --tpm2-device=auto --tpm2-pcrs=7 %s
ExecStartPost=/usr/bin/rm -f /etc/cosmic-tpm-reseal-pending

[Install]
WantedBy=multi-user.target
"""


class Denied(dbus.DBusException):
    _dbus_error_name = 'org.freedesktop.DBus.Error.AccessDenied'


class Refused(dbus.DBusException):
    _dbus_error_name = 'dev.cosmonaut.Installer.Refused'


def log(message):
    print(message, file=sys.stderr, flush=True)


def run(*args, **kwargs):
    r = subprocess.run(args, capture_output=True, text=True, **kwargs)
    if r.returncode != 0:
        output = (r.stderr or r.stdout).strip()
        log(f"{' '.join(args)}: exit {r.returncode}\n{output}")
        lines = output.splitlines() or ['failed']
        # The last line is often a follow-on message; prefer the failure.
        failed = [l for l in lines if 'ailed' in l or 'rror' in l]
        raise RuntimeError(f"{args[0]}: {(failed or lines)[-1]}")
    return r.stdout


def quiet(*args, **kwargs):
    """Run a command whose failure does not matter."""
    return subprocess.run(args, capture_output=True, text=True, **kwargs)


def block_sleep():
    """Keep the computer from sleeping or shutting down until unblock().

    The lock lives as long as the returned process. If the daemon dies,
    systemd ends the process with it and the lock goes too.
    """
    try:
        return subprocess.Popen(
            ['systemd-inhibit', f'--what={BLOCKED}', '--mode=block',
             '--who=COSMIC installer', '--why=Installing COSMIC',
             'sleep', 'infinity'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log(f'could not block sleep: {e}')
        return None


def unblock(process):
    if process is None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def os_release():
    out = {}
    with open('/usr/lib/os-release') as f:
        for line in f:
            k, sep, v = line.strip().partition('=')
            if sep:
                out[k] = v.strip('"')
    return out


def installed_arguments(cmdline, variant, switched, encrypted):
    """Keep bootc's digest mandatory and never persist live-only boot flags."""
    digest, = (a.removeprefix('composefs.digest=?') for a in cmdline
               if a.startswith('composefs.digest=?'))
    ignore = ('initrd=', 'systemd.mask=', 'root=', 'rootfstype=', 'rootflags=',
              'composefs.digest=', 'BOOT_IMAGE=', 'systemd.debug_shell=', 'rd.systemd.debug_shell=')
    live = {'cosmic.live', 'ro', 'rw', 'nomodeset', 'systemd.firstboot=no',
            'systemd.debug_shell', 'rd.systemd.debug_shell'}
    args = ['rw'] + [a for a in cmdline if not a.startswith(ignore) and a not in live and a not in variant]
    if not switched:
        args.extend(variant)
    if encrypted:
        args.append(UNLOCK_WAITS)
    args.append(f'composefs.digest={digest}')
    return args


def has_tpm2():
    try:
        with open('/sys/class/tpm/tpm0/tpm_version_major') as f:
            return f.read().strip() == '2'
    except OSError:
        return False


def live_esp():
    """Mount point of the install media's ESP, mounting it if needed.

    systemd-boot records the partition it was started from, which also
    covers optical media, where the ESP is a partition of a loop device.
    """
    # An automount point counts as a mount even when nothing can be mounted
    # there, so ask for the filesystem.
    if quiet('findmnt', '-n', '-t', 'vfat', '/boot').returncode == 0:
        return '/boot'
    target = f'{WORK}/live-esp'
    if os.path.ismount(target):
        return target
    var = ('/sys/firmware/efi/efivars/'
           'LoaderDevicePartUUID-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f')
    with open(var, 'rb') as f:
        uuid = f.read()[4:].decode('utf-16-le').strip('\0').lower()
    os.makedirs(target, exist_ok=True)
    run('mount', '-o', 'ro', f'/dev/disk/by-partuuid/{uuid}', target)
    return target


def release_media(devices):
    """Let go of the install media once nothing is read from it any more.

    An optical disc is used through a loop device that systemd attached
    (systemd-loop@.service). It would stay attached, and the disc locked in
    the drive, until the next restart.
    """
    quiet('umount', f'{WORK}/live-esp')
    for dev in devices:
        parent = quiet('lsblk', '-no', 'PKNAME', dev).stdout.strip()
        if not parent.startswith('loop'):
            continue
        try:
            with open(f'/sys/block/{parent}/loop/backing_file') as f:
                backing = f.read().strip()
            unit = subprocess.run(
                ['systemd-escape', '--template=systemd-loop@.service',
                 '--path', backing], capture_output=True, text=True,
                check=True).stdout.strip()
            quiet('systemctl', 'stop', unit)
        except (OSError, subprocess.CalledProcessError):
            pass
        if os.path.exists(f'/sys/block/{parent}/loop/backing_file'):
            quiet('losetup', '-d', f'/dev/{parent}')


def secure_boot_enabled():
    # mokutil is only needed to enroll a signed image's key, not for TPM
    # installs on unsigned development media. EFI attributes precede the byte.
    try:
        with open('/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c', 'rb') as f:
            return f.read()[4:5] == b'\x01'
    except OSError:
        return False


def key_enrolled():
    if not os.path.isfile(CERT):
        return False
    r = quiet('mokutil', '--ignore-keyring', '--test-key', CERT)
    return 'already enrolled' in r.stdout + r.stderr


def fs_devices():
    """Return {path: used_bytes} for the live filesystem's devices."""
    out = run('btrfs', 'filesystem', 'show', '--raw', LIVE_FS)
    return {m.group(2): int(m.group(1))
            for m in re.finditer(r'used (\d+) path (\S+)', out)}


def verify_live_root():
    """Fail closed before wiping a disk outside the specific seed layout."""
    with open('/proc/cmdline') as f:
        args = f.read().split()
    devices = fs_devices()
    if ('cosmic.live' not in args or 'root=LABEL=cosmic-live' not in args
            or not any(a.startswith('composefs.digest=?') for a in args)
            or len(devices) != 2 or '/dev/zram0' not in devices
            or not os.path.isfile(LIVE_OVERRIDE)):
        raise RuntimeError('Not running from a fresh COSMIC live seed.')


def swap_files():
    """The swap files in use. Swap on a device is not one of them."""
    with open('/proc/swaps') as f:
        entries = [line.split() for line in f.read().splitlines()[1:]]
    return [entry[0] for entry in entries if entry[1] == 'file']


def devices_in_use():
    """Kernel names of the devices the session runs from."""
    paths = list(fs_devices())
    paths += quiet('findmnt', '-no', 'SOURCE', live_esp()).stdout.split()
    names = set()
    for path in paths:
        names.update(quiet('lsblk', '-no', 'KNAME', path).stdout.split())
        names.add(os.path.basename(path))
    return names


def installable_disks():
    return disks.describe(disks.lsblk(), devices_in_use(), disks.candidates())


def new_recovery_key():
    # The alphabet systemd uses for recovery keys (modhex): the same keys
    # on every keyboard layout.
    groups = [''.join(secrets.choice('cbdefghijklnrtuv') for _ in range(8))
              for _ in range(8)]
    return '-'.join(groups)


def strip_autologin():
    """Restore the image's greetd unit, never rewrite its user configuration."""
    try:
        os.unlink(LIVE_OVERRIDE)
    except FileNotFoundError:
        return
    run('systemctl', 'daemon-reload')


def active_session(user, tty):
    seat = run('loginctl', 'show-seat', 'seat0', '-p', 'ActiveSession', '--value').strip()
    if not seat:
        return ''
    properties = run('loginctl', 'show-session', seat, '-p', 'Name', '-p', 'TTY')
    info = dict(line.split('=', 1) for line in properties.splitlines() if '=' in line)
    return seat if info.get('Name') == user and info.get('TTY') == tty else ''


def setup_ready():
    try:
        return bool(active_session(SETUP_USER, 'tty2') and
                    quiet('pgrep', '-u', SETUP_USER, '-x', 'cosmic-comp').returncode == 0 and
                    quiet('pgrep', '-u', SETUP_USER, '-f',
                          r'^/usr/bin/cosmic-initial-setup( |$)').returncode == 0)
    except RuntimeError:
        # logind may have changed sessions between the two queries.
        return False


def enable_unit(name, text):
    with open(f'/etc/systemd/system/{name}', 'w') as f:
        f.write(text)
    wants = '/etc/systemd/system/multi-user.target.wants'
    os.makedirs(wants, exist_ok=True)
    link = os.path.join(wants, name)
    if not os.path.lexists(link):
        os.symlink(f'../{name}', link)


def start_flatpak_preinstall():
    """Install the image's preinstalled Flatpaks now that /var is on the disk.

    flatpak-preinstall.service is masked for the whole live boot, from the
    kernel command line, so it cannot be started here: the same command runs
    as a transient unit with that service's settings. It needs a network and
    gives up without one. The installed system's first boot runs the real
    service, which then installs whatever is still missing.
    """
    # An image whose Flatpak has no preinstall command has nothing to run.
    if quiet('flatpak', 'preinstall', '--help').returncode != 0:
        return
    # The unit is collected when it ends, so its outcome is written down for
    # the application: the last attempt's result is the one that stays.
    try:
        os.unlink(APPS_RESULT)
    except FileNotFoundError:
        pass
    record = f"/bin/sh -c 'echo \"$$SERVICE_RESULT\" >{APPS_RESULT}'"
    r = quiet('systemd-run', f'--unit={APPS_UNIT}', '--no-block',
              '--collect', '--description=Preinstall Flatpaks after the install',
              '-p', 'Type=oneshot', '-p', 'After=network-online.target',
              '-p', 'Wants=network-online.target', '-p', 'Restart=on-failure',
              '-p', 'RestartSec=30', '-p', 'StartLimitIntervalSec=600',
              '-p', 'StartLimitBurst=3', '-p', f'ExecStopPost={record}',
              # Without a configured remote, `flatpak preinstall` can report
              # success while installing nothing. Retry setup in this unit so
              # its result reflects offline failures without blocking login.
              '/bin/sh', '-ec', 'systemctl start flathub-remote-add.service; '
              'exec /usr/bin/flatpak preinstall -y --noninteractive')
    if r.returncode != 0:
        log(f'flatpak preinstall not started: {(r.stderr or r.stdout).strip()}')


def end_users(disk):
    """End the programs that keep the disk in use. Returns what was ended.

    The user has confirmed that the disk is to be erased. A terminal left
    in a folder on it, or a document opened from it, must not be what stops
    the install.
    """
    tree = json.loads(run('lsblk', '--json', '--output', disks.RELEASE_COLUMNS,
                          disk))['blockdevices'][0]
    devices = disks.device_numbers(tree)
    with open('/proc/self/mountinfo') as f:
        filesystems = disks.filesystems_on(devices, f.read())

    def holding():
        return disks.users(filesystems, devices,
                           spare=frozenset({os.getpid()}))
    ended = holding()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in holding():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        for _ in range(30):
            if not holding():
                break
            time.sleep(0.1)
    for pid, name in ended.items():
        log(f'ended {name} ({pid}): it kept {disk} in use')
    return ended


def release_disk(disk, identity):
    """Take the disk out of use and make the kernel forget its partitions.

    A disk that was in use before carries more than filesystems: the
    desktop mounts a partition when the user opens it in Files, and the
    live session activates the volume groups and RAID arrays it finds. Any
    of them keeps the kernel from letting go of a partition, and
    systemd-repart cannot create one while the kernel still has an old one
    under the same number. Erasing first would not help: it would leave an
    empty disk that still cannot be partitioned.

    A program that still has a file open on the disk is ended. This runs
    after the user confirmed the erase.
    """
    def tree():
        return json.loads(run('lsblk', '--json', '--output',
                              disks.RELEASE_COLUMNS, disk))['blockdevices'][0]
    groups = disks.parse_groups(quiet(
        'pvs', '--noheadings', '-o', 'pv_name,vg_name').stdout)
    for step in disks.release_steps(tree(), groups):
        try:
            run(*step)
        except RuntimeError:
            if not end_users(disk):
                raise
            run('udevadm', 'settle')
            run(*step)
    run('udevadm', 'settle')
    now = tree()
    left = disks.stacked(now)
    if left:
        raise RuntimeError(f'{", ".join(left)} is still in use')
    # The signatures inside the partitions first: they outlive the table,
    # and a new partition that starts where an old one did would be taken
    # for a physical volume or a RAID member again.
    for path in disks.partitions(now) + [disk]:
        # Unmounting or deactivating volumes can take time. A hot-plugged
        # device can inherit the same kernel name during that interval.
        disks.choose(installable_disks(), *identity)
        run('wipefs', '--all', '--quiet', path)
    run('udevadm', 'settle')
    left = run('lsblk', '-ln', '-o', 'PATH', disk).split()[1:]
    if left:
        raise RuntimeError(f'{", ".join(left)} is still in use')


def secret_file(path, text):
    """Write a key to a file only root can read. It lives in /run."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(text)


class Installer(dbus.service.Object):
    def __init__(self, bus, loop):
        super().__init__(bus, OBJ)
        self._bus = bus
        self._loop = loop
        self._lock = threading.Lock()
        self._state = 'idle'
        self._step = ''
        self._fraction = 0.0
        self._key = ''
        self._unlock = ''
        self._passphrase = ''
        self._mok_queued = False
        self._message = ''  # the error of a failed install, or a warning
        self._target_identity = None
        self._cover = False
        self._painted = threading.Event()
        self._restore()

    # -- state ------------------------------------------------------------
    def _save(self):
        """Keep the outcome where a restarted daemon finds it.

        The recovery key is shown at the end of the install, in another
        session than the one that started it. Without this a daemon crash
        in between would lose the only copy.
        """
        os.makedirs(WORK, exist_ok=True)
        fd = os.open(f'{STATE}.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump({'state': self._state, 'key': self._key,
                       'unlock': self._unlock,
                       'mok_queued': self._mok_queued,
                       'message': self._message}, f)
        os.replace(f'{STATE}.new', STATE)

    def _restore(self):
        try:
            with open(STATE) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        self._state = saved['state']
        self._key = saved['key']
        self._unlock = saved.get('unlock', '')
        self._mok_queued = saved['mok_queued']
        self._message = saved['message']
        if self._state == 'preparing':
            self._state, self._key = 'idle', ''
            self._unlock = self._passphrase = ''
        elif self._state == 'installing':
            self._state, self._message = 'failed', STOPPED
        log(f'restarted; the install is {self._state}')
        self._save()

    def _authorize(self, sender):
        uid = self._bus.get_unix_user(sender)
        if uid == 0:
            return
        try:
            user = pwd.getpwuid(uid)
            admin = grp.getgrnam(ADMIN_GROUP).gr_gid
            is_admin = admin in os.getgrouplist(user.pw_name, user.pw_gid)
        except KeyError:
            is_admin = False
        seat = quiet('loginctl', 'show-seat', 'seat0',
                     '--property=ActiveSession', '--value').stdout.strip()
        active = seat and quiet('loginctl', 'show-session', seat,
                                '--property=User', '--value').stdout.strip()
        if not is_admin or active != str(uid):
            log(f'refused a call from uid {uid}')
            raise Denied('Only an administrator in the active session may '
                         'use the installer.')

    # -- signals ----------------------------------------------------------
    @dbus.service.signal(BUS, signature='')
    def InstallationFinished(self):
        pass

    @dbus.service.signal(BUS, signature='sb')
    def InstallationFailed(self, message, can_retry):
        pass

    @dbus.service.signal(BUS, signature='sd')
    def Progress(self, step, fraction):
        pass

    def _progress(self, step, fraction):
        if step != self._step:
            log(step)
        self._step, self._fraction = step, float(fraction)
        GLib.idle_add(lambda: self.Progress(step, float(fraction)) and False)

    # -- methods ----------------------------------------------------------
    @dbus.service.method(BUS, in_signature='', out_signature='s',
                         sender_keyword='sender')
    def GetEncryptionBlocker(self, sender=None):
        """Why an encrypted disk cannot unlock by itself on this computer,
        or ''. It can still be encrypted, and unlocked with a passphrase."""
        self._authorize(sender)
        return '' if has_tpm2() else NO_TPM

    @dbus.service.method(BUS, in_signature='', out_signature='s',
                         sender_keyword='sender')
    def GetUnlock(self, sender=None):
        """How the installed disk opens at startup: 'tpm', 'passphrase', or
        '' when it is not encrypted."""
        self._authorize(sender)
        return self._unlock

    @dbus.service.method(BUS, in_signature='', out_signature='a(sssstbs)',
                         sender_keyword='sender')
    def GetDisks(self, sender=None):
        self._authorize(sender)
        return dbus.Array(
            [(d.name, d.ident, d.model, d.transport, dbus.UInt64(d.size),
              d.has_data, d.problem) for d in installable_disks()],
            signature='(sssstbs)')

    @dbus.service.method(BUS, in_signature='', out_signature='bbb', sender_keyword='sender')
    def GetSecureBootState(self, sender=None):
        self._authorize(sender)
        return secure_boot_enabled(), key_enrolled(), os.path.isfile(CERT)

    @dbus.service.method(BUS, in_signature='s', out_signature='us', sender_keyword='sender')
    def CheckPassphrase(self, text, sender=None):
        self._authorize(sender)
        return strength.level(str(text))

    @dbus.service.method(BUS, in_signature='', out_signature='uay', sender_keyword='sender')
    def RecoveryCode(self, sender=None):
        self._authorize(sender)
        if self._state != 'finished' or not self._key:
            raise Refused('No recovery key is available.')
        try:
            side, pixels = qr.pixels(qr.modules(self._key), scale=4)
            return side, dbus.ByteArray(pixels)
        except qr.Unavailable:
            # The text key remains available even on a damaged image.
            return 0, dbus.ByteArray(b'')

    @dbus.service.method(BUS, in_signature='', out_signature='', sender_keyword='sender')
    def CoverReady(self, sender=None):
        self._authorize(sender)
        if self._cover:
            self._painted.set()

    @dbus.service.method(BUS, in_signature='', out_signature='ssdsbs',
                         sender_keyword='sender')
    def GetStatus(self, sender=None):
        """state, step, fraction, recovery key, MOK enrolment queued, message.

        The state is idle, preparing, installing, handoff, finished or failed. The
        key is only given out once the install has finished, and is empty
        for a disk that is not encrypted.
        """
        self._authorize(sender)
        key = self._key if self._state == 'finished' else ''
        return ('handoff' if self._cover else self._state, self._step, self._fraction, key,
                self._mok_queued, self._message)

    @dbus.service.method(BUS, in_signature='ssa{sv}', out_signature='',
                         sender_keyword='sender')
    def Install(self, device, ident, options, sender=None):
        """Erase the disk `device` and install on it.

        `ident` is the identity GetDisks gave for it, so a disk that took
        over the name since then is not erased in its place. The options
        are `encrypt` and `secure-boot`, both on unless given as false.
        `unlock` says how an encrypted disk opens at startup: 'tpm' (the
        default) or 'passphrase', which needs `passphrase` too.
        """
        self._authorize(sender)
        with self._lock:
            if self._state != 'idle':
                raise Refused('An installation is already running.')
            encrypt = bool(options.get('encrypt', True))
            unlock = str(options.get('unlock', UNLOCK_TPM)) if encrypt else ''
            passphrase = str(options.get('passphrase', ''))
            if encrypt and unlock not in (UNLOCK_TPM, UNLOCK_PASSPHRASE):
                raise Refused(f'Unknown way to unlock the disk: {unlock}')
            if unlock == UNLOCK_TPM and not has_tpm2():
                raise Refused(NO_TPM)
            # The image's password policy, as for the account password.
            weak = strength.refusal(passphrase) if unlock == UNLOCK_PASSPHRASE else ''
            if weak:
                raise Refused(weak)
            try:
                disk = disks.choose(installable_disks(), str(device),
                                    str(ident))
            except disks.Refused as refusal:
                raise Refused(str(refusal))
            # An unsigned image carries no key to enrol.
            want_sb = (bool(options.get('secure-boot', True))
                       and os.path.exists(CERT))
            self._handoff_from = time.monotonic() + MIN_PROGRESS
            self._target_identity = (disk.name, disk.ident)
            self._state = 'preparing'
            self._message = ''
            self._key = new_recovery_key() if encrypt else ''
            self._unlock = unlock
            # In memory only, and only until the disk has it.
            self._passphrase = passphrase if unlock == UNLOCK_PASSPHRASE else ''
            self._mok_queued = want_sb and not key_enrolled()
            self._save()
        how = {UNLOCK_TPM: 'encrypted, unlocked by the TPM',
               UNLOCK_PASSPHRASE: 'encrypted, unlocked with a passphrase',
               '': 'not encrypted'}[unlock]
        log(f'installing on {disk.name} ({disk.model}, {disk.size} bytes), {how}')
        threading.Thread(target=self._install, daemon=True,
                         args=(f'/dev/{disk.name}', encrypt, want_sb)).start()

    def _hand_over(self):
        # Don't take the seat during retryable preparation. Keep tty1 alive
        # until tty2 owns the seat and both the compositor and wizard persist.
        time.sleep(max(0, self._handoff_from - time.monotonic()))
        self._painted.clear()
        self._cover = True
        try:
            # If the client was closed, the migration must still proceed.
            self._painted.wait(timeout=3)
            live = active_session(LIVE_USER, 'tty1')
            if not live:
                raise RuntimeError('The live desktop is not active on tty1')
            try:
                run('systemctl', 'start', '--no-block', SETUP_UNIT)
                deadline = time.monotonic() + SETUP_TIMEOUT
                while time.monotonic() < deadline:
                    if setup_ready():
                        time.sleep(1)
                        if setup_ready():
                            break
                    time.sleep(0.25)
                else:
                    raise RuntimeError('COSMIC Initial Setup did not become ready')
            except Exception:
                quiet('systemctl', 'stop', SETUP_UNIT)
                quiet('loginctl', 'activate', live)
                raise
            log('account setup active on tty2; retiring the live session')
            # Stop the live manager first so it cannot log the live user back in.
            run('systemctl', 'stop', 'greetd.service')
            quiet('loginctl', 'terminate-user', LIVE_USER)
            strip_autologin()
        finally:
            self._cover = False

    @dbus.service.method(BUS, in_signature='b', out_signature='', sender_keyword='sender')
    def Acknowledge(self, restart, sender=None):
        """The user has seen the result and the recovery key: forget it and stop."""
        self._authorize(sender)
        if self._state != 'finished':
            raise Refused('The installation has not finished.')
        for path in (AUTOSTART, LAUNCHER, STATE):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        self._key = ''
        log('acknowledged; stopping')
        # One call so a restart cannot race the daemon exiting after acknowledgement.
        if restart:
            subprocess.Popen(['systemctl', 'reboot'])
        GLib.timeout_add(500, self._loop.quit)

    # -- the install ------------------------------------------------------
    def _install(self, disk, encrypt, want_sb):
        blocker = block_sleep()
        try:
            self._install_blocked(disk, encrypt, want_sb)
        finally:
            unblock(blocker)

    def _install_blocked(self, disk, encrypt, want_sb):
        try:
            esp, root, target = self._prepare(disk, encrypt)
        except Exception as e:  # report every failure to the UI
            self._failed(e, can_retry=True)
            return
        try:
            self._state = 'installing'
            self._save()
            self._move(esp, root, target, want_sb)
        except Exception as e:
            self._failed(e, can_retry=False)
            return
        # Start the unit before exposing the final page to avoid a race with
        # the client's first status query. App downloads are not boot-critical.
        try:
            start_flatpak_preinstall()
        except OSError as error:
            log(f'Flatpak preinstall unavailable: {error}')
        self._state = 'finished'
        self._save()
        log('finished')
        GLib.idle_add(lambda: self.InstallationFinished() and False)

    def _failed(self, error, can_retry):
        traceback.print_exc()
        message = str(error) or type(error).__name__
        if can_retry:
            # Nothing of the session is on the disk yet.
            self._state, self._key = 'idle', ''
            self._message = message
            self._unlock = self._passphrase = ''
        else:
            message += '. Restart from the install media to try again.'
            self._state, self._message = 'failed', message
        self._step, self._fraction = '', 0.0
        self._save()
        log(f'failed: {message}')
        GLib.idle_add(
            lambda: self.InstallationFailed(message, can_retry) and False)

    def _prepare(self, disk, encrypt):
        """Partition the disk, and encrypt and unlock it. Safe to repeat.

        Returns the ESP, the root partition and the device the filesystem
        goes on: the unlocked mapping, or the root partition itself when
        the disk is not encrypted.
        """
        self._progress('Preparing the disk', 0.02)
        verify_live_root()
        if encrypt and not os.access(CRYPTSETUP, os.X_OK):
            raise RuntimeError('The live image is missing systemd-cryptsetup.')
        # btrfs cannot remove a device that holds an active swap file, and
        # the session moves by removing the devices it runs from.
        for path in swap_files():
            run('swapoff', path)
        os.makedirs(f'{WORK}/repart.d', exist_ok=True)
        if os.path.exists(f'/dev/mapper/{MAPPING}'):
            raise RuntimeError('The installer mapping is already in use.')
        # Re-check the disk sequence, serial, model and size in the worker,
        # immediately before releasing filesystems and erasing signatures.
        disks.choose(installable_disks(), *self._target_identity)
        release_disk(disk, self._target_identity)
        quiet('systemctl', 'stop', 'flatpak-preinstall.service')
        with open(f'{WORK}/repart.d/10-esp.conf', 'w') as f:
            f.write('[Partition]\nType=esp\nFormat=vfat\nSizeMinBytes=2G\n'
                    f'SizeMaxBytes=2G\nCopyFiles={live_esp()}:/\n')
        tpm = self._unlock == UNLOCK_TPM
        with open(f'{WORK}/repart.d/50-root.conf', 'w') as f:
            f.write(disks.root_partition(encrypt, tpm))
        repart = ['systemd-repart', '--dry-run=no', '--empty=force',
                  f'--definitions={WORK}/repart.d', '--no-pager']
        # The recovery key, as the key file that creates and opens the disk.
        keyfile = f'{WORK}/key'
        try:
            if encrypt:
                secret_file(keyfile, self._key)
                repart.append(f'--key-file={keyfile}')
            if tpm:
                # With Secure Boot off the policy would change when it is
                # turned on, so bind to no PCR now and let the reseal unit
                # bind to PCR 7 later.
                pcrs = '7' if secure_boot_enabled() else ''
                repart += ['--tpm2-device=auto', f'--tpm2-pcrs={pcrs}']
            disks.choose(installable_disks(), *self._target_identity)
            run(*repart, disk)
            run('udevadm', 'settle')
            parts = run('lsblk', '-ln', '-o', 'PATH', disk).split()[1:]
            if len(parts) != 2:
                raise RuntimeError(f'expected two partitions on {disk}, '
                                   f'found {len(parts)}')
            esp, root = parts
            # systemd-repart flags a root partition to be grown at boot,
            # also with GrowFileSystem=no. The filesystem fills it already,
            # and on an unencrypted root systemd-growfs-root.service would
            # fail on every boot: / is the composefs image, which cannot be
            # grown.
            run('sfdisk', '--part-attrs', disk, '2', '')
            run('udevadm', 'settle')
            if not encrypt:
                return esp, root, root
            if tpm:
                self._progress('Unlocking the new disk with the security chip',
                               0.12)
                run(CRYPTSETUP, 'attach', MAPPING, root,
                    '-', 'tpm2-device=auto,headless=1')
            else:
                self._progress('Setting the passphrase', 0.10)
                self._add_passphrase(root, keyfile)
                self._progress('Unlocking the new disk', 0.12)
                run(CRYPTSETUP, 'attach', MAPPING, root,
                    keyfile, 'headless=1')
            return esp, root, f'/dev/mapper/{MAPPING}'
        finally:
            if os.path.exists(keyfile):
                os.unlink(keyfile)

    def _add_passphrase(self, root, keyfile):
        """Give the disk the user's passphrase, next to the recovery key."""
        passfile = f'{WORK}/passphrase'
        try:
            secret_file(passfile, self._passphrase)
            run('cryptsetup', 'luksAddKey', '--batch-mode',
                f'--key-file={keyfile}', f'--new-keyfile={passfile}', root)
        finally:
            if os.path.exists(passfile):
                os.unlink(passfile)
        self._passphrase = ''

    def _migrate_devices(self, target):
        self._progress('Moving this session to your disk', 0.15)
        before = fs_devices()
        if len(before) != 2 or '/dev/zram0' not in before:
            raise RuntimeError('The live filesystem changed during preparation.')
        name, identity = self._target_identity
        with open(f'/sys/class/block/{name}/diskseq') as seq:
            if seq.read().strip() != identity.partition('|')[0]:
                raise RuntimeError('Target disk changed during preparation.')
        run('btrfs', 'device', 'add', '-f', target, LIVE_FS)
        # Start setup even if the client was closed during preparation.
        # A display-manager failure must not interrupt device removal.
        try:
            self._hand_over()
        except Exception as error:
            log(f'could not start account setup: {error}')
            self._message = ('Account setup did not start. Save your recovery key if shown, '
                             'then restart from the installed disk to create your account.')
        zram = [d for d in before if 'zram' in d]
        seed = [d for d in before if 'zram' not in d]
        for d in zram:
            run('btrfs', 'device', 'remove', d, LIVE_FS)
        for d in seed:
            total = max(before[d], 1)
            p = subprocess.Popen(['btrfs', 'device', 'remove', d, LIVE_FS],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True)
            while p.poll() is None:
                time.sleep(2)
                try:
                    left = fs_devices().get(d, 0)
                except RuntimeError:
                    continue
                done = 1 - min(left / total, 1)
                self._progress('Moving this session to your disk',
                               0.17 + 0.60 * done)
            if p.returncode != 0:
                raise RuntimeError('btrfs: ' + p.stderr.read().strip())
        remaining = fs_devices()
        if len(remaining) != 1 or os.path.realpath(next(iter(remaining))) != os.path.realpath(target):
            raise RuntimeError('The live filesystem did not move completely to the target.')
        run('btrfs', 'filesystem', 'label', LIVE_FS, 'root')
        for d in zram:
            try:
                with open(f'/sys/block/{os.path.basename(d)}/reset', 'w') as f:
                    f.write('1')
            except OSError:
                pass

        return seed

    def _move(self, esp, root, target, want_sb):
        seed = self._migrate_devices(target)
        self._progress('Protecting system files', 0.78)
        os.makedirs(f'{WORK}/fs', exist_ok=True)
        run('mount', target, f'{WORK}/fs')
        try:
            repo = f'{WORK}/fs/composefs'
            objects = [os.path.join(d, name)
                       for d, _, files in os.walk(repo) for name in files]
            arg = struct.pack('IIIIQIIQ88x', 1, 2, 4096, 0, 0, 0, 0, 0)
            for n, p in enumerate(objects):
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                f = os.open(p, os.O_RDONLY)
                try:
                    fcntl.ioctl(f, FS_IOC_ENABLE_VERITY, arg)
                except FileExistsError:
                    pass
                finally:
                    os.close(f)
                if n % 4000 == 0:
                    self._progress('Protecting system files',
                                   0.78 + 0.12 * n / len(objects))
            run('bootc', 'internals', 'cfs', '--repo', repo,
                '--require-verity', 'fsck')
            switched = origin.configure_target(f'{WORK}/fs')
            for old_ref, new_ref in switched:
                log(f'no NVIDIA GPU detected: switched update origin from '
                    f'{old_ref} to {new_ref}')
        finally:
            quiet('umount', f'{WORK}/fs')

        self._progress('Setting up startup', 0.92)
        with open('/proc/cmdline') as f:
            cmdline = f.read().split()
        try:
            with open('/etc/bootc/install/00-defaults.toml', 'rb') as config:
                variant = tomllib.load(config)['install'].get('kargs', [])
        except FileNotFoundError:
            variant = []
        kargs = installed_arguments(cmdline, variant, switched, target != root)
        os.makedirs(f'{WORK}/esp', exist_ok=True)
        run('mount', esp, f'{WORK}/esp')
        try:
            e = f'{WORK}/esp'
            bootdir = next(d for d in os.listdir(f'{e}/EFI/Linux')
                           if d.startswith('bootc_composefs-'))
            for junk in (f'{e}/loader/entries/cosmic-live.conf',
                         f'{e}/loader/entries/cosmic-live-basic-graphics.conf',
                         f'{e}/EFI/Linux/{bootdir}/live.cpio',
                         f'{e}/Enroll COSMIC Secure Boot key.cer'):
                if os.path.exists(junk):
                    os.unlink(junk)
            rel = os_release()
            os_id = rel.get('ID', 'cosmic').replace('-', '_')
            version = rel.get('VERSION_ID', '0')
            entry = f'{e}/loader/entries/bootc_{os_id}-{version}-0.conf'
            with open(entry, 'w') as f:
                f.write(f'title {rel.get("NAME", "COSMIC")}\n'
                        f'version {version}\n'
                        f'linux /EFI/Linux/{bootdir}/vmlinuz\n'
                        f'initrd /EFI/Linux/{bootdir}/initrd\n'
                        f'options {" ".join(kargs)}\n'
                        f'sort-key bootc-{os_id.replace("_", "-")}-0\n')
        finally:
            quiet('umount', f'{WORK}/esp')

        self._progress('Finishing', 0.96)
        # The installed system must not log the live user in or start the
        # installer: cosmic-live-cleanup.service removes them on its first
        # boot. This comes before the steps below, which may fail without
        # making the install any less complete.
        open(CLEANUP_MARKER, 'w').close()
        strip_autologin()
        if switched:
            # Until the first update the system still runs the NVIDIA image.
            try:
                origin.hold_nvidia_back()
            except OSError as e:
                log(f'the NVIDIA drivers were not held back: {e}')
        if self._unlock == UNLOCK_TPM and not secure_boot_enabled():
            partuuid = run('lsblk', '-dno', 'PARTUUID', root).strip()
            open('/etc/cosmic-tpm-reseal-pending', 'w').close()
            enable_unit('cosmic-tpm-reseal.service',
                        RESEAL_UNIT % f'/dev/disk/by-partuuid/{partuuid}')
        os.sync()
        release_media(seed)
        if want_sb and not key_enrolled():
            r = quiet('mokutil', '--ignore-keyring', '--import', CERT,
                      input=f'{MOK_PASSWORD}\n{MOK_PASSWORD}\n')
            if r.returncode == 0:
                quiet('mokutil', '--timeout', '-1')
            else:
                # The system is installed and boots; only the key is missing.
                log(f'mokutil --import: {(r.stderr or r.stdout).strip()}')
                self._mok_queued = False
                self._message = ("COSMIC's Secure Boot key could not be "
                                 'queued for enrolment. Enrol the key manually before enabling Secure Boot.')
        self._progress('Done', 1.0)


if __name__ == '__main__':
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    dbus.mainloop.glib.threads_init()
    system_bus = dbus.SystemBus()
    main_loop = GLib.MainLoop()
    name = dbus.service.BusName(BUS, system_bus)
    Installer(system_bus, main_loop)
    main_loop.run()
