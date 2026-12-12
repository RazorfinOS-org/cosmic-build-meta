"""QEMU guest only. Exercise the running installer against the test disk.

No generic 'first disk' fallback. The only accepted target is the fresh,
serial-tagged virtio disk created by iso_install_test.py. Never run on host.
"""
import configparser
import os
import re
import subprocess
import time
from pathlib import Path

PREFIX = 'cosmic-install-check:'
PASSED = f'{PREFIX} PASS'
FAILED = f'{PREFIX} FAIL'
END = f'{PREFIX} end'
SERIAL = 'cosmic-test-target'
BUS = 'dev.cosmonaut.Installer1'
# Public test fixture, used only for this guest's disposable disk.
PASSPHRASE = 'Yarrow-93!tessera.fizz-Kelp'


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def active_user():
    session = output('loginctl', 'show-seat', 'seat0', '-p', 'ActiveSession', '--value')
    return session and output('loginctl', 'show-session', session, '-p', 'Name', '--value')


def wait_for(predicate, message, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except subprocess.CalledProcessError:
            pass
        time.sleep(1)
    raise RuntimeError(message)


def test_disk(disks, serial, diskseq):
    if len(disks) != 1:
        raise RuntimeError('Expected only the empty QEMU target, never the live seed')
    name, identity, model, transport, size, has_data, problem = disks[0]
    seq, _, details = identity.partition('|')
    # virtio-blk exposes its serial in sysfs and ID_SERIAL, but lsblk on
    # this SDK only returns ID_SERIAL_SHORT. Never infer identity from size.
    if (name != 'vdb' or transport != 'virtio' or has_data or problem or size != 40 * 1024**3
            or serial != SERIAL or not seq.isdecimal() or seq != diskseq
            or details not in (f'{SERIAL}|{model}|{size}', f'|{model}|{size}')):
        raise RuntimeError('Not the empty QEMU test disk')
    return disks[0]


def origin(deploy=Path('/sysroot/state/deploy')):
    files = list(deploy.glob('*/*.origin'))
    if len(files) != 1:
        raise RuntimeError('Expected one bootc deployment')
    config = configparser.ConfigParser(interpolation=None)
    config.read(files[0])
    return config['origin']['container-image-reference']


def check_live_access():
    # The harness itself runs as root to inspect the disk after the handoff.
    # Use fresh bus connections to test the real client's authorization too.
    probe = '''
import dbus, os, sys
bus = sys.argv[1]
client = dbus.Interface(dbus.SystemBus().get_object(bus, '/dev/cosmonaut/Installer'), bus)
try:
    disks = client.GetDisks()
except dbus.DBusException as error:
    if os.getuid() != 65534 or error.get_dbus_name() != 'org.freedesktop.DBus.Error.AccessDenied':
        raise
else:
    if os.getuid() != 900 or not any(row[0] == 'vdb' for row in disks):
        raise RuntimeError('Unexpected installer access or missing target')
'''
    for uid in (900, 65534):
        subprocess.run(['/usr/bin/python3', '-I', '-c', probe, BUS], user=uid, group=uid,
                       extra_groups=[], check=True, timeout=30)
    print(f'{PREFIX} live user can select target; unrelated user denied', flush=True)


def check():
    import dbus
    boot = Path('/proc/sys/kernel/random/boot_id').read_text()
    wait_for(lambda: active_user() == 'live', 'No active live session')
    wait_for(lambda: output('pgrep', '-u', 'live', '-x', 'cosmic-install'), 'No libcosmic installer')
    source = origin()
    if not re.fullmatch(r'ostree-unverified-image:docker://ghcr\.io/razorfinos-org/cosmic(?:-nvidia)?(?:-gaming)?:[\w.-]+', source):
        raise RuntimeError('Unexpected live update origin')
    proxy = dbus.SystemBus().get_object(BUS, '/dev/cosmonaut/Installer')
    daemon = dbus.Interface(proxy, dbus_interface=BUS)
    target = Path('/sys/block/vdb')
    disk = test_disk(daemon.GetDisks(), (target / 'serial').read_text().strip(),
                     (target / 'diskseq').read_text().strip())
    check_live_access()
    mode = os.environ['TEST_UNLOCK']
    if mode not in ('plain', 'passphrase', 'tpm'):
        raise RuntimeError('Unexpected test mode')
    options = {'encrypt': dbus.Boolean(mode != 'plain')}
    if mode == 'passphrase':
        options.update(unlock=mode, passphrase=PASSPHRASE)
    if mode == 'tpm' and daemon.GetEncryptionBlocker():
        raise RuntimeError('No test TPM available')
    started = time.monotonic()
    daemon.Install(disk[0], disk[1], dbus.Dictionary(options, signature='sv'))
    print(f'{PREFIX} started {mode} install', flush=True)

    def setup():
        state, _, _, key, _, message = daemon.GetStatus()
        if state in ('idle', 'failed'):
            raise RuntimeError(f'Installation stopped: {message}')
        if state != 'finished' and key:
            raise RuntimeError('Recovery key disclosed before installation finished')
        if active_user() != 'cosmic-initial-setup':
            return False
        if time.monotonic() - started < 7:
            raise RuntimeError('Setup took over before the progress interval elapsed')
        return output('pgrep', '-u', 'cosmic-initial-setup', '-f', '^/usr/bin/cosmic-initial-setup( |$)')

    wait_for(setup, 'greetd did not hand the seat to COSMIC Initial Setup')
    if daemon.GetStatus()[0] not in ('installing', 'handoff'):
        raise RuntimeError('Setup did not overlap installation')
    print(f'{PREFIX} account setup active during migration', flush=True)
    wait_for(lambda: daemon.GetStatus()[0] not in ('preparing', 'installing', 'handoff'), 'Install timeout', 1800)
    state, _, _, key, _, message = daemon.GetStatus()
    if state != 'finished':
        raise RuntimeError(f'{state}: {message}')
    if not setup() or boot != Path('/proc/sys/kernel/random/boot_id').read_text():
        raise RuntimeError('Account setup or boot identity changed during migration')
    if not Path('/etc/cosmic-live-cleanup-pending').exists():
        raise RuntimeError('No first-boot cleanup marker')
    devices = output('btrfs', 'filesystem', 'show', '--raw', '/var')
    if devices.count(' path ') != 1:
        raise RuntimeError('The root still relies on live media or zram')
    target = devices.split(' path ')[1].split()[0]
    if mode == 'plain':
        if target != '/dev/vdb2' or key or daemon.GetUnlock():
            raise RuntimeError('Unexpected plain installation layout')
    else:
        if not key or daemon.GetUnlock() != mode:
            raise RuntimeError('Missing recovery key or wrong unlock method')
        # lsblk -d omits the mapping's parent. Verify its only kernel backing
        # device, not the spelling of the /dev/mapper alias Btrfs reported.
        mapped = Path(target).resolve(strict=True)
        parents = {p.name for p in (Path('/sys/class/block') / mapped.name / 'slaves').iterdir()}
        if not mapped.name.startswith('dm-') or parents != {'vdb2'}:
            raise RuntimeError(f'Unexpected encrypted root: {mapped} backed by {parents}')
        for secret in ([key, PASSPHRASE] if mode == 'passphrase' else [key]):
            subprocess.run(['cryptsetup', 'open', '--test-passphrase', '--key-file=-', '/dev/vdb2'],
                           input=secret.encode(), check=True)
        side, pixels = daemon.RecoveryCode(byte_arrays=True)
        if not side or len(pixels) != side * side * 3:
            raise RuntimeError('No recovery QR image')
    if subprocess.run(['pgrep', '-u', 'live', '-x', 'cosmic-comp']).returncode == 0:
        raise RuntimeError('Live compositor still active')
    if output('systemctl', 'is-active', 'cosmic-setup.service') != 'active':
        raise RuntimeError('Missing second-VT greeter')
    if origin() != source.replace('/cosmic-nvidia', '/cosmic'):
        raise RuntimeError('Expected the non-NVIDIA registry update origin')
    # No NIC: if the remote could not be configured, never show the user
    # a successful application download just because the remote list is empty.
    if subprocess.run(['systemctl', 'is-failed', '--quiet', 'flathub-remote-add.service']).returncode == 0:
        result = Path('/run/cosmic-flatpak-result')
        wait_for(lambda: result.exists() and result.read_text().strip(), 'Missing app result', 45)
        if result.read_text().strip() == 'success':
            raise RuntimeError('Reported applications ready without a remote')
    print(f'{PASSED} migrated without reboot', flush=True)


if __name__ == '__main__':
    if ('cosmic.live' not in Path('/proc/cmdline').read_text().split()
            or not os.environ.get('CREDENTIALS_DIRECTORY')
            or Path(__file__).resolve() != Path(os.environ['CREDENTIALS_DIRECTORY']) / 'cosmic-install-check'
            or output('systemd-detect-virt', '--vm') not in ('qemu', 'kvm')):
        raise SystemExit('Refusing to run outside the isolated live test guest')
    # The firmware may have left an unterminated escape sequence on ttyS0.
    print(flush=True)
    try:
        check()
    except Exception as error:
        print(f'{FAILED} {type(error).__name__}: {error}', flush=True)
    finally:
        print(END, flush=True)
        subprocess.run(['systemctl', 'poweroff'], check=True)
