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


def test_disk(disks):
    if len(disks) != 1:
        raise RuntimeError('Expected only the empty QEMU target, never the live seed')
    name, identity, model, _, size, has_data, problem = disks[0]
    seq, _, details = identity.partition('|')
    if (name != 'vdb' or has_data or problem or size != 40 * 1024**3
            or not seq.isdecimal() or details != f'{SERIAL}|{model}|{size}'):
        raise RuntimeError('Not the empty QEMU test disk')
    return disks[0]


def origin(deploy=Path('/sysroot/state/deploy')):
    files = list(deploy.glob('*/*.origin'))
    if len(files) != 1:
        raise RuntimeError('Expected one bootc deployment')
    config = configparser.ConfigParser(interpolation=None)
    config.read(files[0])
    return config['origin']['container-image-reference']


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
    disk = test_disk(daemon.GetDisks())
    if output('lsblk', '-dno', 'SERIAL', '/dev/vdb') != SERIAL:
        raise RuntimeError('Wrong disk serial')
    daemon.Install(disk[0], disk[1], dbus.Dictionary({'encrypt': dbus.Boolean(False)}, signature='sv'))
    print(f'{PREFIX} started install', flush=True)

    def setup():
        state, _, _, _, _, message = daemon.GetStatus()
        if state in ('idle', 'failed'):
            raise RuntimeError(f'Installation stopped: {message}')
        return active_user() == 'cosmic-initial-setup' and output(
            'pgrep', '-u', 'cosmic-initial-setup', '-f', '^/usr/bin/cosmic-initial-setup')

    wait_for(setup, 'greetd did not hand the seat to COSMIC Initial Setup')
    print(f'{PREFIX} account setup active', flush=True)
    wait_for(lambda: daemon.GetStatus()[0] not in ('preparing', 'installing'), 'Install timeout', 1800)
    state, _, _, _, _, message = daemon.GetStatus()
    if state != 'finished':
        raise RuntimeError(f'{state}: {message}')
    if not setup() or boot != Path('/proc/sys/kernel/random/boot_id').read_text():
        raise RuntimeError('Account setup or boot identity changed during migration')
    if not Path('/etc/cosmic-live-cleanup-pending').exists():
        raise RuntimeError('No first-boot cleanup marker')
    devices = output('btrfs', 'filesystem', 'show', '--raw', '/var')
    if devices.count(' path ') != 1 or ' path /dev/vdb2' not in devices:
        raise RuntimeError('The root still relies on live media or zram')
    if origin() != source.replace('/cosmic-nvidia', '/cosmic'):
        raise RuntimeError('Expected the non-NVIDIA registry update origin')
    print(f'{PASSED} migrated without reboot', flush=True)


if __name__ == '__main__':
    if ('cosmic.live' not in Path('/proc/cmdline').read_text().split()
            or not os.environ.get('CREDENTIALS_DIRECTORY')
            or Path(__file__).resolve() != Path(os.environ['CREDENTIALS_DIRECTORY']) / 'cosmic-install-check'
            or output('systemd-detect-virt', '--vm') not in ('qemu', 'kvm')):
        raise SystemExit('Refusing to run outside the isolated live test guest')
    try:
        check()
    except Exception as error:
        print(f'{FAILED} {type(error).__name__}: {error}', flush=True)
    finally:
        print(END, flush=True)
        subprocess.run(['systemctl', 'poweroff'], check=True)
