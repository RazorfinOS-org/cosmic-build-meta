"""Check coupled pins after tracking, without fetching sources or parsing BST YAML tags."""
import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OGC = 'core-deps/linux-ogc.bst'
HYPERV = 'cosmic-deps/hyperv-daemons.bst'
LOCAL = re.compile(r"^  ogc-localversion: '(-ogc[0-9]+)'$", re.M)


def field(text, pattern, name):
    values = re.findall(pattern, text, re.M)
    if len(values) != 1:
        raise ValueError(f'expected one {name}, found {len(values)}')
    return values[0]


def check_kernel(regular, gaming, sync=False):
    base = field(regular, r'^  ref: v(\d+\.\d+)(?:\.\d+)?-0-g[0-9a-f]{40}$', 'stable kernel tag')
    branch, suffix = field(gaming, r'^  ref: v(\d+\.\d+)(?:\.\d+)?(-ogc\d+)-0-g[0-9a-f]{40}$', 'OGC tag')
    if base != branch or f'  track: v{branch}.*-ogc*' not in gaming.splitlines():
        raise ValueError('regular kernel, OGC tag and OGC tracking series must match')
    local = field(gaming, LOCAL.pattern, 'OGC localversion')
    if local != suffix and not sync:
        raise ValueError(f'{local} should be {suffix}; run scripts/check_platform.py --sync-ogc')
    return LOCAL.sub(f"  ogc-localversion: '{suffix}'", gaming)


def check_hyperv(regular, daemons):
    pin = r'^- kind: git_repo\n(  url: kernel:\S+\n  track: \S+\n  exclude:\n  - \S+\n  ref: \S+)$'
    if field(regular, pin, 'kernel source') != field(daemons, pin, 'Hyper-V source'):
        raise ValueError(f'{HYPERV} must use the regular kernel source')


def check_nvidia(text):
    version = field(text, r"^  nvidia-version: '([0-9.]+)'$", 'NVIDIA version')
    installer = f'NVIDIA-Linux-x86_64-{version}.run'
    if (field(text, r'^  url: (nvidia-xfree86:\S+)$', 'NVIDIA URL') != f'nvidia-xfree86:Linux-x86_64/{version}/{installer}'
            or field(text, r'^  filename: (\S+)$', 'NVIDIA filename') != installer):
        raise ValueError(f'NVIDIA URL and filename must match {version}')
    field(text, r'^  ref: ([0-9a-f]{64})$', 'NVIDIA SHA256')


def check(elements, sync=False):
    path = elements / OGC
    gaming = path.read_text()
    regular = (elements / 'core-deps/linux-fdsdk.bst').read_text()
    updated = check_kernel(regular, gaming, sync)
    check_hyperv(regular, (elements / HYPERV).read_text())
    check_nvidia((elements / 'cosmic-deps-nvidia/nvidia-drivers.bst').read_text())
    for variant in ('cosmic', 'cosmic-nvidia'):
        image = (elements / f'oci/{variant}/image.bst').read_text()
        repos = re.findall(r'^ +image-repo: (\S+)$', image, re.M)
        if repos != [variant, variant + '-gaming'] or 'ghcr.io/razorfinos-org/%{image-repo}:nightly' not in image:
            raise ValueError(f'wrong update repository for {variant}')
    if updated != gaming:
        path.write_text(updated)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sync-ogc', action='store_true', help='align LOCALVERSION with the tracked tag')
    try:
        check(ROOT / 'elements', parser.parse_args().sync_ogc)
    except ValueError as error:
        parser.error(str(error))
