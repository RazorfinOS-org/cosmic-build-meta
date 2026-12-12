"""Share cold BuildStream outputs between *unprivileged jobs in one PR run*.

The public mirrors remain read-only. Export only missing, expensive targets
through BST's native artifact API, not a snapshot of ~/.cache/buildstream.
The temporary CAS has a Unix socket, no network, and no remote backing.
Never consume these archives in a privileged build or a different workflow.
"""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / 'build'
SHARED = ('apps', 'session', 'tools')
KERNELS = ('linux-fdsdk', 'linux-ogc')


def bst(*args, capture=False):
    return subprocess.run(['just', 'bst', *args], check=True, cwd=ROOT, text=True,
                          stdout=subprocess.PIPE if capture else None).stdout


def targets(group):
    if group in KERNELS:
        return [f'core-deps/{group}.bst']
    if group == 'tools':
        return ['cosmic-deps/bootc.bst', 'iso/client.bst']
    # Follow the public stacks as apps are added. Do not ship the SDK or
    # the stack itself: the consumers resolve their own dependency graph.
    stack = f'core/public-stacks/cosmic-{group}.bst'
    names = bst('show', '--deps', 'run', '--format', '%{name}', stack, capture=True)
    result = [n for n in names.splitlines() if n.startswith('core/') and n != stack]
    if not result:
        raise RuntimeError(f'No desktop components in {stack}')
    return result


def missing(names):
    listing = bst('artifact', 'show', '--deps', 'none', *names, capture=True)
    states = {}
    for line in listing.splitlines():
        if line.strip():
            state, name = line.strip().rsplit(None, 1)
            states[name] = state
    if set(states) != set(names) or not set(states.values()) <= {'available', 'cached', 'not cached'}:
        raise RuntimeError('Incomplete or unrecognized artifact query')
    # A locally cached item is not necessarily on a public mirror.
    return [name for name in names if states[name] != 'available']


@contextmanager
def local_cache(directory):
    image = subprocess.check_output(['just', '--evaluate', 'bst2_image'], cwd=ROOT, text=True).strip()
    cid = subprocess.check_output([
        'podman', 'run', '--detach', '--rm', '--network=none',
        '-v', f'{directory}:/transfer:rw', image, 'buildbox-casd',
        '--bind=unix:/transfer/casd.sock', '/transfer/cache',
    ], text=True).strip()
    try:
        socket = directory / 'casd.sock'
        for _ in range(100):
            if socket.is_socket():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError('Temporary BuildStream cache did not start')
        yield f'unix:/src/{socket.relative_to(ROOT)}'
    finally:
        subprocess.run(['podman', 'stop', '--time', '10', cid], check=True)


def transfer(group, *, export):
    names = targets(group)
    archive = BUILD / 'pr-cache' / f'{group}.tar.zst'
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        path = Path(tmp)
        listing = path / 'elements'
        if export:
            selected = missing(names)
            print(f'{group}: preparing {len(selected)} of {len(names)} elements', flush=True)
            if selected:
                bst('build', *selected)
            listing.write_text(''.join(f'{n}\n' for n in selected))
        else:
            subprocess.run(['tar', '--zstd', '--no-same-owner', '--no-same-permissions',
                            '-xf', archive, '-C', path], check=True)
            selected = listing.read_text().splitlines()
            if not set(selected).issubset(names):
                raise RuntimeError(f'Unexpected elements for {group}')
        if selected:
            with local_cache(path) as remote:
                bst('artifact', 'push' if export else 'pull', '--deps', 'none',
                    '--ignore-project-artifact-remotes', '--artifact-remote', remote, *selected)
        if export:
            archive.parent.mkdir(exist_ok=True)
            subprocess.run(['tar', '--zstd', '-cf', archive, '-C', path,
                            'elements', *(['cache'] if selected else [])], check=True)
            print(f'{group}: {archive.stat().st_size / 2**20:.1f} MiB for this run only')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('export', 'import'))
    parser.add_argument('groups', nargs='+', choices=SHARED + KERNELS)
    args = parser.parse_args()
    if (os.getenv('GITHUB_EVENT_NAME', 'pull_request') != 'pull_request'
            or os.getenv('CASD_CLIENT_KEY') or os.getenv('CASD_CLIENT_CERT')
            or (ROOT / 'client.key').exists()):
        parser.error('PR cache transfers require an unprivileged pull_request job')
    os.environ['BST_FLAGS'] = os.environ.get('BST_FLAGS', '') + ' --no-colors'
    BUILD.mkdir(exist_ok=True)
    for group in args.groups:
        transfer(group, export=args.operation == 'export')


if __name__ == '__main__':
    main()
