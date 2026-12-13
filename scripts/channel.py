"""Verify GitHub-produced COSMIC manifests and move a complete four-image channel.

The registry has no cross-repository transaction. Preflight all digests, retain
before/after receipts, and compensate for failed writes without deleting versions.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

IMAGES = ('cosmic', 'cosmic-nvidia', 'cosmic-gaming', 'cosmic-nvidia-gaming')
REGISTRY = 'ghcr.io/razorfinos-org'
REPO = 'RazorfinOS-org/cosmic-build-meta'
IDENTITY = f'https://github.com/{REPO}/.github/workflows/publish.yml@refs/heads/main'
LEGACY_IDENTITY = f'https://github.com/{REPO}/.github/workflows/build.yml@refs/heads/main'
ISSUER = 'https://token.actions.githubusercontent.com'
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
SHA = re.compile('[0-9a-f]{40}')
CHANNELS = ('nightly', 'testing', 'stable')


def resolve(image, tag, *, allow_missing=False):
    if image not in IMAGES or not re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,127}', tag):
        raise ValueError('Invalid COSMIC image or tag')
    ref = f'docker://{REGISTRY}/{image}:{tag}'
    result = subprocess.run(['skopeo', 'inspect', '--raw', ref], capture_output=True)
    if result.returncode:
        if allow_missing and b'manifest unknown' in result.stderr.lower():
            return None
        raise RuntimeError(result.stderr.decode(errors='replace'))
    return 'sha256:' + hashlib.sha256(result.stdout).hexdigest()


def verify(image, digest, sha=None):
    if image not in IMAGES or not DIGEST.fullmatch(digest) or (sha is not None and not SHA.fullmatch(sha)):
        raise ValueError('Invalid image, manifest digest or Git SHA')
    ref = f'{REGISTRY}/{image}@{digest}'
    # Only an existing channel may predate the split. New candidates and
    # every promotion require the separate main publisher and exact source.
    identities = (IDENTITY,) if sha else (IDENTITY, LEGACY_IDENTITY)
    for identity in identities:
        signature = ['cosign', 'verify', '--certificate-identity', identity,
                     '--certificate-oidc-issuer', ISSUER]
        if all(subprocess.run([*signature, *flags, ref], stdout=sys.stderr).returncode
               for flags in ([], ['--new-bundle-format=false'])):
            continue
        provenance = ['gh', 'attestation', 'verify', f'oci://{ref}', '--repo', REPO,
                      '--cert-identity', identity, '--source-ref', 'refs/heads/main']
        if sha:
            provenance += ['--source-digest', sha]
        subprocess.run(provenance, check=True, stdout=sys.stderr)
        return
    raise RuntimeError(f'No trusted main signature for {ref}')


def receipts(directory, sha):
    if not SHA.fullmatch(sha):
        raise ValueError('Expected a full source SHA')
    result = {}
    for image in IMAGES:
        data = json.loads((directory / f'{image}.json').read_text())
        if (data.get('image') != image or data.get('sha') != sha
                or not DIGEST.fullmatch(data.get('digest', ''))):
            raise ValueError(f'Invalid build receipt for {image}')
        result[image] = data['digest']
    return result


def select(operation, run, receipt, directory):
    """Only accept a receipt from the preceding gate, never a PR artifact."""
    workflow, channel = {'testing': ('publish', 'nightly'), 'stable': ('promote', 'testing'),
                         'rollback': ('promote', 'stable')}[operation]
    if (run['path'] != f'.github/workflows/{workflow}.yml' or run['head_branch'] != 'main'
            or run['head_repository']['full_name'] != REPO or run['conclusion'] != 'success'
            or run['event'] not in ('workflow_run', 'workflow_dispatch')
            or receipt['channel'] != channel or not SHA.fullmatch(receipt['sha'])
            or (workflow == 'publish' and run['head_sha'] != receipt['sha'])
            or (workflow == 'promote' and run['event'] != 'workflow_dispatch')):
        raise ValueError(f'Expected a successful main {channel} run')
    manifests = receipt['after']
    if set(manifests) != set(IMAGES) or not all(DIGEST.fullmatch(d) for d in manifests.values()):
        raise ValueError('Invalid manifest set')
    directory.mkdir()
    for image in IMAGES:
        data = {'image': image, 'digest': manifests[image], 'sha': receipt['sha']}
        (directory / f'{image}.json').write_text(json.dumps(data))
    return receipt['sha']


def tag(image, digest, channel):
    subprocess.run(['oras', 'tag', f'{REGISTRY}/{image}@{digest}', channel], check=True)
    if resolve(image, channel) != digest:
        raise RuntimeError(f'{image}:{channel} failed read-back')


def promote(manifests, sha, channel, journal, *, bootstrap=False):
    if channel not in CHANNELS or set(manifests) != set(IMAGES) or not SHA.fullmatch(sha):
        raise ValueError('Incomplete or invalid promotion')
    previous = {}
    for image in IMAGES:
        verify(image, manifests[image], sha)
        previous[image] = resolve(image, channel, allow_missing=bootstrap)
        if previous[image] and previous[image] != manifests[image]:
            verify(image, previous[image])
    if None in previous.values() and not (bootstrap and all(v is None for v in previous.values())):
        raise RuntimeError('Refusing to promote a partially initialized channel')
    journal.write_text(json.dumps({'channel': channel, 'sha': sha, 'before': previous,
                                   'after': manifests}, indent=2, sort_keys=True) + '\n')
    attempted = []
    try:
        for image in IMAGES:
            if previous[image] == manifests[image]:
                continue
            if resolve(image, channel, allow_missing=bootstrap) != previous[image]:
                raise RuntimeError(f'{image}:{channel} changed during preflight')
            attempted.append(image)
            tag(image, manifests[image], channel)
        for image, digest in manifests.items():
            if resolve(image, channel) != digest:
                raise RuntimeError(f'{image}:{channel} changed during promotion')
    except (Exception, KeyboardInterrupt):
        for image in reversed(attempted):
            try:
                current = resolve(image, channel, allow_missing=bootstrap)
                if current == previous[image]:
                    continue
                if previous[image] is None or current != manifests[image]:
                    raise RuntimeError('cannot safely restore this tag; inspect the receipt')
                tag(image, previous[image], channel)
            except Exception as error:
                print(f'::error::{image}:{channel} requires intervention: {error}', file=sys.stderr)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    check = actions.add_parser('verify')
    check.add_argument('image', choices=IMAGES)
    check.add_argument('tag')
    check.add_argument('--sha')
    check.add_argument('--candidate', action='store_true', help='verify an exact publish receipt digest')
    source = actions.add_parser('select')
    source.add_argument('operation', choices=('testing', 'stable', 'rollback'))
    source.add_argument('run', type=Path)
    source.add_argument('receipt', type=Path)
    move = actions.add_parser('promote')
    move.add_argument('channel', choices=CHANNELS)
    move.add_argument('sha')
    move.add_argument('--bootstrap', action='store_true')
    args = parser.parse_args()
    if args.action == 'select':
        sha = select(args.operation, json.loads(args.run.read_text()),
                     json.loads(args.receipt.read_text()), Path('receipts'))
        print(f'SOURCE_SHA={sha}')
    elif args.action == 'verify':
        if args.candidate and not args.sha:
            parser.error('A candidate requires the exact source SHA')
        digest = args.tag if args.candidate else resolve(args.image, args.tag)
        verify(args.image, digest, args.sha)
        print(digest)
    else:
        if os.environ.get('GITHUB_REF') != 'refs/heads/main' or os.environ.get('GITHUB_REPOSITORY') != REPO:
            parser.error('Promotion must run from the canonical main workflow')
        promote(receipts(Path('receipts'), args.sha), args.sha, args.channel,
                Path('channel.json'), bootstrap=args.bootstrap)


if __name__ == '__main__':
    main()
