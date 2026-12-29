"""Refresh coupled platform sources. Reject changed upstream remotes or unexpected pin formats."""
from __future__ import annotations

import argparse
import configparser
import os
from pathlib import Path
import re
import subprocess
import tempfile

from check_platform import HYPERV, ROOT, check, check_nvidia, field

ELEMENTS = ROOT / 'elements'
GAMESCOPE = 'gaming/gamescope.bst'
NVIDIA = 'cosmic-deps-nvidia/nvidia-drivers.bst'
REMOTE = 'https://github.com/OpenGamingCollective/gamescope.git'
TAG = r'\d+\.\d+\.\d+-ogc\d+'
COMMIT = r'[0-9a-f]{40}'
MAIN = rf'^  ref: ({TAG})-0-g({COMMIT})$'
MODULE = re.compile(rf'^- kind: git_module\n  path: (\S+)\n  url: (\S+)\n  ref: ({COMMIT})$', re.M)
WRAP = re.compile(rf'^- kind: git_repo\n  url: (\S+)\n  ref: ({COMMIT})\n  directory: subprojects/(\w+)$', re.M)


def git(*args):
    return subprocess.check_output(['git', *args], text=True, cwd=ROOT).strip()


def version(tag):
    return tuple(map(int, re.findall(r'\d+', tag)))


def latest(listing):
    tags = re.findall(rf'^{COMMIT}\s+refs/tags/({TAG})$', listing, re.M)
    if not tags:
        raise ValueError('No tagged Gamescope releases found')
    return max(tags, key=version)


def upstream(alias):
    host, path = alias.split(':', 1)
    return 'https://' + {'github': 'github.com', 'freedesktop': 'gitlab.freedesktop.org'}[host] + '/' + path.removesuffix('.git')


def gamescope(text, tag, repo):
    """Read gitlinks, .gitmodules and Meson wraps from the same tagged commit."""
    old, previous = field(text, MAIN, 'Gamescope release')
    if not re.fullmatch(TAG, tag) or version(tag) < version(old):
        raise ValueError('Invalid Gamescope tag or downgrade')
    commit = git('-C', str(repo), 'rev-parse', f'refs/tags/{tag}^{{commit}}')
    if old == tag and previous != commit:
        raise ValueError(f'Gamescope tag {tag} moved; review manually')
    tree = git('-C', str(repo), 'ls-tree', '-r', commit)
    links = {path: sha for sha, path in re.findall(rf'^160000 commit ({COMMIT})\t(\S+)$', tree, re.M)}
    # OpenVR is intentionally disabled in the Meson configuration.
    links.pop('subprojects/openvr', None)
    if set(links) != {m[1] for m in MODULE.finditer(text)} or len(links) != text.count('- kind: git_module'):
        raise ValueError('Gamescope submodule set changed; review manually')

    def config(path):
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(git('-C', str(repo), 'show', f'{commit}:{path}'))
        return parser

    modules = config('.gitmodules')

    def module(match):
        path, url, sha = match.groups()
        source = modules[f'submodule "{path}"']
        if source['path'] != path or source['url'].rstrip('/').removesuffix('.git') != upstream(url):
            raise ValueError(f'{path} changed remotes; review manually')
        return match[0].replace(sha, links[path])

    def wrap(match):
        url, sha, name = match.groups()
        source = config(f'subprojects/{name}.wrap')['wrap-git']
        revision = source['revision']
        if (not re.fullmatch(COMMIT, revision) or source['directory'] != name
                or source['url'].removesuffix('.git') != upstream(url)):
            raise ValueError(f'{name}.wrap is no longer a pinned source at the expected URL')
        return match[0].replace(sha, revision)

    if sorted(m[3] for m in WRAP.finditer(text)) != ['glm', 'stb']:
        raise ValueError('Expected one glm and one stb source')
    text = re.sub(MAIN, f'  ref: {tag}-0-g{commit}', text, flags=re.M)
    return WRAP.sub(wrap, MODULE.sub(module, text))


def nvidia(text, new, checksum):
    check_nvidia(text)
    old = field(text, r"^  nvidia-version: '([0-9.]+)'$", 'NVIDIA version')
    if not re.fullmatch(r'\d+\.\d+(?:\.\d+)?', new) or not re.fullmatch('[0-9a-f]{64}', checksum):
        raise ValueError('Expected a driver version and SHA256')
    text = re.sub(r'^  (?:url: |filename: |nvidia-version: ).+$', lambda m: m[0].replace(old, new), text, flags=re.M)
    text = re.sub(r'^  ref: [0-9a-f]{64}$', '  ref: ' + checksum, text, flags=re.M)
    check_nvidia(text)
    return text


def bst(*args, gaming=False):
    subprocess.run(['just', 'bst', *args], check=True, cwd=ROOT,
                   env={**os.environ, 'COSMIC_GAMING': 'true' if gaming else 'false'})


def fetch_update(element, updated):
    path = ELEMENTS / element
    original = path.read_text()
    if updated != original:
        path.write_text(updated)
    try:
        # Fetch the real sources, not an already-built image or cached dependency.
        bst('source', 'fetch', '--deps', 'none', element, gaming=element == GAMESCOPE)
    except BaseException:
        if updated != original and path.read_text() == updated:
            path.write_text(original)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    jobs = parser.add_subparsers(dest='group', required=True)
    games = jobs.add_parser('gamescope')
    games.add_argument('--check', action='store_true', help='verify the current tag, never write')
    games.add_argument('--repo', type=Path, help='existing mirror instead of a temporary shallow fetch')
    driver = jobs.add_parser('nvidia')
    driver.add_argument('version')
    driver.add_argument('sha256')
    jobs.add_parser('kernels')
    args = parser.parse_args()
    if args.group == 'nvidia':
        fetch_update(NVIDIA, nvidia((ELEMENTS / NVIDIA).read_text(), args.version, args.sha256))
    elif args.group == 'kernels':
        bst('source', 'track', 'core-deps/linux-fdsdk.bst', HYPERV)
        bst('source', 'track', 'core-deps/linux-ogc.bst', gaming=True)
        check(ELEMENTS, sync=True)
    else:
        text = (ELEMENTS / GAMESCOPE).read_text()
        pinned, _ = field(text, MAIN, 'Gamescope release')
        tag = pinned if args.check else latest(git('ls-remote', '--tags', REMOTE, '*-ogc*'))
        with tempfile.TemporaryDirectory() as tmp:
            if not args.repo:
                git('init', '--quiet', '--bare', tmp)
                git('-C', tmp, 'fetch', '--depth=1', REMOTE, 'tag', tag)
            updated = gamescope(text, tag, args.repo or tmp)
        if args.check and text != updated:
            parser.error('Gamescope sources disagree with the pinned release')
        fetch_update(GAMESCOPE, updated)


if __name__ == '__main__':
    main()
