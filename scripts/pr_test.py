#!/usr/bin/env python3
"""Build, test and publish COSMIC preview and daily installation media.

Resolve a mutable PR tag once. The bootc disk, ISO and preview receipt all use
that manifest digest. Only the installed system's update origin follows a tag.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from channel import DIGEST, IMAGES, REGISTRY, REPO, SHA

ROOT = Path(__file__).resolve().parents[1]
ISO_PATHS = re.compile(
    r'(elements/(iso/|oci/initramfs|oci/integration/cosmic-greeter|core/cosmic-initial-setup|cosmic-deps/(bootc|storage))'
    r'|files/(cosmic-installer/|live-iso/|initramfs/|oci/(greetd|install-config)/)'
    r'|patches/(btrfs-progs|installer)/|include/cosmonaut-workspace\.yml$'
    r'|scripts/(iso_install_guest|iso_install_test|iso_smoke_boot|live_iso|pr_test)\.py$)')
TOOLS = {'skopeo': 'skopeo', 'qemu-system-x86': 'qemu-system-x86_64', 'swtpm': 'swtpm',
         'acl': 'setfacl', 'ovmf': '/usr/share/OVMF/OVMF_CODE_4M.fd'}
MARKER = '<!-- cosmic-pr-image -->'
PR_TAG = re.compile(r'pr-[1-9][0-9]*')
REVISION = 'org.opencontainers.image.revision'
CHECKSUM = '-CHECKSUM'
BUNDLE = CHECKSUM + '.sigstore.json'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def capture(*args):
    return run(*args, stdout=subprocess.PIPE).stdout


def append(variable, line):
    with open(os.environ[variable], 'a', encoding='utf-8') as stream:
        print(line, file=stream)


def output(name, value):
    append('GITHUB_OUTPUT', f'{name}={value}')


def runner_temp():
    return Path(os.environ['RUNNER_TEMP'])


def iso_changed(paths):
    return any(ISO_PATHS.match(path) for path in paths)


def changed(args):
    # checkout fetch-depth: 2 gives us the merge commit and its base. Include
    # both paths of a rename, even when moving a file out of the installer.
    names = capture('git', 'diff', '--no-renames', '--name-only', '-z', 'HEAD^1', 'HEAD')
    output('iso', str(iso_changed(names.split('\0'))).lower())


def install_tools(tools):
    missing = [package for package, marker in tools.items()
               if not (Path(marker).is_file() if marker.startswith('/') else shutil.which(marker))]
    if missing:
        run('sudo', 'apt-get', 'update', '-qq')
        run('sudo', 'apt-get', 'install', '--no-install-recommends', '-y', *missing)


def prepare(args):
    install_tools(TOOLS)
    if not Path('/dev/kvm').is_char_device():
        raise ValueError('The boot jobs require a KVM-enabled runner')
    # Recheck on *each* launch, including the second boot inside install_test.
    append('GITHUB_ENV', 'COSMIC_CI_KVM=1')
    auth = runner_temp() / 'registry-auth.json'
    run('skopeo', 'login', 'ghcr.io', '--authfile', str(auth), '--username', os.environ['GITHUB_ACTOR'],
        '--password-stdin', input=os.environ['GH_TOKEN'])
    append('GITHUB_ENV', f'REGISTRY_AUTH_FILE={auth}')


def resolve(args):
    ref = f'{args.image}:{args.tag}'
    info = json.loads(capture('skopeo', 'inspect', '--no-tags', 'docker://' + ref))
    if not DIGEST.fullmatch(info.get('Digest', '')) or not SHA.fullmatch(args.head_sha):
        raise ValueError('Missing manifest digest or full head SHA')
    if (info.get('Labels') or {}).get(REVISION) != args.head_sha:
        raise ValueError(f'{ref} was not built from {args.head_sha}')
    output('digest', info['Digest'])
    print(f"Testing {ref} @ {info['Digest']}")


@contextmanager
def loopback_lsblk():
    # Ubuntu applies its host lsblk profile inside the bootc container, hiding
    # loop partitions. Limit the workaround to this install, not the VM.
    profile = '/etc/apparmor.d/lsblk'
    removed = Path(profile).exists() and subprocess.run(
        ['sudo', 'apparmor_parser', '--remove', profile], check=False).returncode == 0
    try:
        yield
    finally:
        if removed:
            run('sudo', 'apparmor_parser', '--replace', profile)


def smoke(path, media, log):
    run(sys.executable, 'scripts/iso_smoke_boot.py', str(path), '--media', media, '--log', str(log))


def boot_disk(args):
    """Install only to a new regular file. No physical device is accepted."""
    pinned = f'{args.image}@{args.digest}'
    auth = os.environ['REGISTRY_AUTH_FILE']
    # Keep root-owned crun state out of the later rootless BST session.
    podman = ['sudo', 'env', '-u', 'XDG_RUNTIME_DIR', 'podman']
    run(*podman, 'pull', '--quiet', '--authfile', auth, pinned)
    try:
        with tempfile.TemporaryDirectory(dir=runner_temp()) as tmp:
            disk = Path(tmp) / 'bootable.raw'
            with disk.open('xb') as stream:
                stream.truncate(40 << 30)
            # A direct bootc install bypasses the live installer's GPU check.
            # Apply the equivalent guest-only masks on the disposable disk.
            kargs = []
            if '-nvidia' in args.image:
                kargs = ['--karg=modprobe.blacklist=nvidia,nvidia_modeset,nvidia_drm,nvidia_uvm']
                kargs += ['--karg=systemd.mask=' + unit for unit in (
                    'nvidia-cdi-refresh.path', 'nvidia-cdi-refresh.service',
                    'nvidia-device-nodes.service', 'nvidia-persistenced.service')]
            with loopback_lsblk():
                run(*podman, 'run', '--rm', '--pull=never', '--privileged', '--pid=host',
                    '-v', '/var/lib/containers:/var/lib/containers', '-v', '/dev:/dev', '-v', f'{tmp}:/data',
                    pinned, 'bootc', 'install', 'to-disk', '--composefs-backend', '--via-loopback',
                    '--filesystem', 'btrfs', '--bootloader', 'systemd', '--wipe',
                    '--source-imgref', 'containers-storage:' + pinned,
                    '--target-imgref', f'{args.image}:{args.tag}', '--target-no-signature-verification',
                    *kargs, '/data/bootable.raw')
            run('sudo', 'chown', f'{os.getuid()}:{os.getgid()}', str(disk))
            smoke(disk, 'disk', args.logs / 'bootc-disk.log')
    finally:
        subprocess.run([*podman, 'rmi', pinned], check=False)
    append('GITHUB_STEP_SUMMARY', f'- `{pinned}` booted from an installed disk.')


def metadata_problem(receipt, digest, origin):
    if receipt.get('manifest_digest') != digest:
        return 'ISO manifest digest differs from the registry digest'
    if receipt.get('image_reference') != origin:
        return 'ISO update origin differs from the requested tag'
    esp = receipt.get('esp_mb')
    if type(esp) is not int or not 0 < esp <= 256:
        return 'Invalid ISO ESP size'
    return ''


def iso_name(image, tag):
    return f"{image.rsplit('/', 1)[-1]}-{tag}.iso"


def build_iso(args):
    origin = f'{args.image}:{args.tag}'
    name = args.name or iso_name(args.image, args.tag)
    args.out.mkdir(parents=True, exist_ok=True)
    args.logs.mkdir(parents=True, exist_ok=True)
    built = ROOT / '.build-iso'
    run(sys.executable, 'scripts/live_iso.py', f'docker://{args.image}@{args.digest}', origin,
        env={**os.environ, 'COSMIC_ISO_FETCH_ONLY': '1'})
    receipt = built / 'cosmic-live.json'
    problem = metadata_problem(json.loads(receipt.read_text()), args.digest, origin)
    if problem:
        raise ValueError(problem)
    shutil.copyfile(receipt, args.logs / 'cosmic-live.json')
    shutil.copyfile(receipt, args.out / f'{name}.json')
    iso = args.out / name
    shutil.move(built / 'cosmic-live.iso', iso)
    shutil.rmtree(built)
    for media in ('usb', 'cd'):
        smoke(iso, media, args.logs / f'{media}.log')
    modes = ['plain']
    if args.encrypted or args.image == f'{REGISTRY}/cosmic':
        modes.extend(['passphrase', 'tpm'])
    for mode in modes:
        run(sys.executable, 'scripts/iso_install_test.py', str(iso), '--unlock', mode,
            '--log', str(args.logs / f'{mode}.log'), '--work', str(runner_temp()))
    output('iso', str(iso))


def storage():
    names = ('R2_ACCESS_KEY', 'R2_SECRET_KEY', 'R2_ENDPOINT', 'R2_BUCKET', 'ISO_PUBLIC_URL')
    key, secret, endpoint, bucket, url = (os.getenv(name, '') for name in names)
    if not any((key, secret, endpoint, bucket, url)):
        return None
    if not (key and secret and endpoint.startswith('https://') and re.fullmatch('[a-z0-9][a-z0-9.-]+', bucket)
            and re.fullmatch(r'https://[a-zA-Z0-9./_-]+', url)):
        raise ValueError('Incomplete COSMIC ISO storage configuration: ' + ', '.join(names))
    env = {**os.environ, 'RCLONE_CONFIG_R2_TYPE': 's3', 'RCLONE_CONFIG_R2_PROVIDER': 'Cloudflare',
           'RCLONE_CONFIG_R2_REGION': 'auto', 'RCLONE_CONFIG_R2_ACCESS_KEY_ID': key,
           'RCLONE_CONFIG_R2_SECRET_ACCESS_KEY': secret, 'RCLONE_CONFIG_R2_ENDPOINT': endpoint,
           'RCLONE_CONFIG_R2_NO_HEAD': 'true', 'RCLONE_CONFIG_R2_NO_CHECK_BUCKET': 'true'}
    return 'R2:' + bucket, url.rstrip('/'), env


def rotation_moves(present, latest, keep=3):
    """Move older generations first, keeping signatures beside their ISOs."""
    prefix = latest.removesuffix('.iso') + '-backup-'
    suffixes = (CHECKSUM, BUNDLE, '.json', '')
    def generation(n):
        return f'{prefix}{n}.iso' if n else latest
    moves = [(generation(i) + s, generation(i + 1) + s) for i in reversed(range(keep))
             for s in suffixes if generation(i) + s in present]
    deletes = [generation(i) + s for i in range(1, keep + 1) for s in suffixes
               if generation(i) + s in present and generation(i - 1) + s not in present]
    return moves, deletes


def upload_iso(args):
    iso = args.iso
    with iso.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    checksum = Path(str(iso) + CHECKSUM)
    receipt = Path(str(iso) + '.json')
    receipt_hash = hashlib.sha256(receipt.read_bytes()).hexdigest()
    checksum.write_text(f'{digest}  {iso.name}\n{receipt_hash}  {receipt.name}\n')
    files = [checksum, receipt]
    if args.rotate:
        bundle = Path(str(iso) + BUNDLE)
        run('cosign', 'sign-blob', '--yes', '--bundle', str(bundle), str(checksum))
        files.append(bundle)
    remote = None if args.skip_upload else storage()
    url = ''
    if remote:
        bucket, public, env = remote
        install_tools({'rclone': 'rclone'})
        if args.rotate:
            present = set(run('rclone', 'lsf', bucket, '--files-only', env=env, stdout=subprocess.PIPE).stdout.splitlines())
            moves, deletes = rotation_moves(present, iso.name)
            for src, dest in moves:
                run('rclone', 'moveto', f'{bucket}/{src}', f'{bucket}/{dest}', env=env)
            for stale in deletes:
                run('rclone', 'deletefile', f'{bucket}/{stale}', env=env)
        for path in [*files, iso]:
            run('rclone', 'copyto', str(path), f'{bucket}/{path.name}', env=env)
        url = f'{public}/{iso.name}'
    output('storage', 'r2' if remote else 'actions')
    append('GITHUB_STEP_SUMMARY', f'- {url or iso.name}: SHA-256 `{digest}`')
    if args.note:
        args.note.parent.mkdir(parents=True, exist_ok=True)
        args.note.write_text(json.dumps({'name': iso.name, 'url': url, 'size': iso.stat().st_size, 'sha256': digest}))


def delete_isos(args):
    if not PR_TAG.fullmatch(args.tag):
        raise ValueError('Expected a numbered PR tag')
    remote = storage()
    if not remote:
        return
    bucket, _, env = remote
    install_tools({'rclone': 'rclone'})
    present = set(run('rclone', 'lsf', bucket, '--files-only', env=env, stdout=subprocess.PIPE).stdout.splitlines())
    for image in IMAGES:
        for suffix in ('', CHECKSUM, '.json'):
            name = iso_name(image, args.tag) + suffix
            if name in present:
                run('rclone', 'deletefile', f'{bucket}/{name}', env=env)


def preview(args):
    directory = runner_temp() / 'preview'
    directory.mkdir(exist_ok=True)
    note = directory / 'iso.json'
    record = {'sha': args.head_sha, 'tag': args.tag, 'digest': args.digest}
    if note.exists():
        media = json.loads(note.read_text())
        if not media['url']:
            media['url'] = os.environ['DOWNLOAD']
            if not media['url']:
                raise ValueError('No ISO download available')
            media['archive'] = True
        record['iso'] = media
    (directory / f"{args.image.rsplit('/', 1)[-1]}.json").write_text(json.dumps(record))


def comment_body(records, sha, tag):
    lines = [MARKER, f'### COSMIC images for `{sha[:12]}`', '',
             'Choose the command for your variant, then reboot. These are temporary PR builds, not signed releases.', '',
             '```bash']
    rows = []
    for image in IMAGES:
        if image not in records:
            continue
        record = records[image]
        if record['sha'] != sha or record['tag'] != tag or not DIGEST.fullmatch(record['digest']):
            raise ValueError('Stale preview receipt')
        lines.append(f'sudo bootc switch {REGISTRY}/{image}:{tag}')
        if media := record.get('iso'):
            if media['name'] != iso_name(image, tag) or not re.fullmatch('[0-9a-f]{64}', media['sha256']):
                raise ValueError('Incorrect ISO receipt')
            link = media['name'] + (' (ZIP)' if media.get('archive') else '')
            rows.append(f"| [{link}]({media['url']}) | {media['size'] / 2**30:.2f} GiB | `{media['sha256']}` |")
    lines.extend(['```', '', 'Before the PR closes, switch back to the same image with `:nightly` instead of '
                  f'`:{tag}` and reboot. The PR tags and downloads are temporary.'])
    if rows:
        lines.extend(['', '### Live ISOs', '', 'CI booted and installed these ISOs. For Actions downloads, sign in to '
                      'GitHub and extract the ZIP. For direct downloads, also fetch `.json` and `-CHECKSUM` by appending '
                      'each suffix to the ISO URL. Run `sha256sum -c <filename>.iso-CHECKSUM` beside both files.',
                      '', '| Download | Size | ISO SHA-256 |', '|---|---|---|', *rows])
    return '\n'.join(lines)


def comment(args):
    number, sha = os.environ['PR'], os.environ['HEAD_SHA']
    pr = json.loads(capture('gh', 'api', f'repos/{REPO}/pulls/{number}'))
    if (pr['state'] != 'open' or pr['head']['sha'] != sha or pr['head']['repo']['full_name'] != REPO
            or not any(label['name'] == 'build' for label in pr['labels'])):
        return
    records = {p.stem: json.loads(p.read_text()) for p in args.notes.glob('*.json') if p.stem in IMAGES}
    if not records:
        print('No tested preview was produced.')
        return
    body = comment_body(records, sha, f'pr-{number}')
    path = f'repos/{REPO}/issues/{number}/comments'
    pages = json.loads(capture('gh', 'api', '--paginate', '--slurp', path))
    prior = next((item['id'] for page in pages for item in page if item['user']['login'] == 'github-actions[bot]'
                  and item['body'].startswith(MARKER)), None)
    if prior:
        path = f'repos/{REPO}/issues/comments/{prior}'
    run('gh', 'api', '--silent', '--method', 'PATCH' if prior else 'POST', path, '-f', f'body={body}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)

    def command(name, function, *options):
        sub = actions.add_parser(name)
        sub.set_defaults(function=function)
        for option in options:
            kind = Path if option in ('logs', 'out', 'iso', 'notes') else str
            sub.add_argument('--' + option, type=kind, required=True)
        return sub

    command('prepare', prepare)
    command('iso-changed', changed)
    command('resolve', resolve, 'image', 'tag', 'head-sha')
    command('boot-disk', boot_disk, 'image', 'tag', 'digest', 'logs')
    media = command('build-iso', build_iso, 'image', 'tag', 'digest', 'logs', 'out')
    media.add_argument('--name', default='')
    media.add_argument('--encrypted', action='store_true')
    upload = command('upload-iso', upload_iso, 'iso')
    upload.add_argument('--rotate', action='store_true')
    upload.add_argument('--skip-upload', action='store_true')
    upload.add_argument('--note', type=Path)
    command('delete-isos', delete_isos, 'tag')
    command('preview', preview, 'image', 'tag', 'digest', 'head-sha')
    command('comment', comment, 'notes')
    args = parser.parse_args()
    if hasattr(args, 'image') and args.image not in [f'{REGISTRY}/{image}' for image in IMAGES]:
        parser.error('Unknown COSMIC image')
    if hasattr(args, 'digest') and not DIGEST.fullmatch(args.digest):
        parser.error('Expected a pinned registry digest')
    if hasattr(args, 'tag') and not PR_TAG.fullmatch(args.tag) and args.tag not in ('nightly', 'testing', 'stable'):
        parser.error('Unknown tag')
    if getattr(args, 'name', '') and not re.fullmatch(r'[a-z0-9-]+\.iso', args.name):
        parser.error('Invalid ISO name')
    if args.function in (prepare, boot_disk) and os.environ.get('GITHUB_ACTIONS') != 'true':
        parser.error('Runner provisioning and loopback installation are CI only')
    try:
        args.function(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f'::error::{error}')


if __name__ == '__main__':
    main()
