#!/usr/bin/env python3
"""Build the live ISO into .build-iso/ (the `just iso` recipe).

usage: live_iso.py [IMAGE ORIGIN | --artifact VARIANT ORIGIN]

Without arguments the ISO comes from oci/cosmic/image.bst, entirely inside
BuildStream (iso/live.bst). That is the form for local work.

With IMAGE and ORIGIN it comes from an exported or published image. IMAGE is
anything skopeo reads; ORIGIN is the reference the installed system updates
from. BuildStream then only supplies the tools (iso/tools.bst) as a sandbox,
and files/live-iso/build.py runs inside it. For local work, --artifact checks out a
local BST image straight into that sandbox's input instead of making a second
8–10 GiB copy through skopeo.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".build-iso"
# registry/name:tag, the form bootc records as the image to update from.
ORIGIN = re.compile(r"[a-z0-9.-]+(/[a-z0-9._-]+)+:[A-Za-z0-9._-]+")
# The date written into the filesystems, so the same input gives the same ISO.
SOURCE_DATE_EPOCH = "1321009871"


def origin_problem(origin: str) -> str:
    """Why ORIGIN cannot be used, or an empty string."""
    if ORIGIN.fullmatch(origin):
        return ""
    return f"ORIGIN must be registry/name:tag, not {origin!r}"


def sandbox_command(origin: str) -> list[str]:
    """The `just bst shell` call that runs build.py on the copied image.

    The sandbox root is read-only, so every path the build writes is a mount
    of a directory under .build-iso (seen as /src/.build-iso in the
    BuildStream container).
    """
    mounts: list[str] = []
    for host, inside in (("image", "/image"), ("work", "/build"), ("out", "/out")):
        mounts += ["--mount", f"/src/.build-iso/{host}", inside]
    return [
        "just", "bst", "shell", *mounts, "iso/tools.bst", "--",
        "env", "WORK=/build", "ROOT_WORK=/build", "TMPDIR=/build",
        f"SOURCE_DATE_EPOCH={SOURCE_DATE_EPOCH}",
        "python3", "/usr/libexec/cosmic-live-iso/build.py", "/image", "/out", origin,
    ]


def run(command: list[str]) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def build_from_buildstream() -> None:
    run(["just", "bst", "build", "iso/live.bst"])
    run(["just", "bst", "artifact", "checkout", "iso/live.bst", "--deps", "none",
         "--directory", "/src/.build-iso"])


def build_from_image(image: str, origin: str, *, artifact: bool = False) -> None:
    for name in ("work", "out"):
        (OUT / name).mkdir(parents=True)
    if artifact:
        element = f"oci/{image}/image.bst"
        run(["just", "bst", "build", element, "iso/tools.bst"])
        run(["just", "bst", "artifact", "checkout", "--deps", "none",
             "--directory", "/src/.build-iso/image", element])
        index = json.loads((OUT / 'image/index.json').read_text())
        refs = [m.get('annotations', {}).get('org.opencontainers.image.ref.name')
                for m in index['manifests']]
        if refs != [origin]:
            raise ValueError(f'{element} advertises {refs}, expected {origin}')
    else:
        # Only registry builds promise byte-for-byte digest preservation.
        run(["skopeo", "copy", "--preserve-digests", image, f"oci:{OUT / 'image'}:{origin}"])
        if os.environ.get('COSMIC_ISO_FETCH_ONLY') == '1':
            # The standard builder already populated these runtime artifacts.
            run(['just', 'bst', 'artifact', 'pull', '--deps', 'run', 'iso/tools.bst'])
        else:
            run(["just", "bst", "build", "iso/tools.bst"])
    run(sandbox_command(origin))
    for produced in (OUT / "out").iterdir():
        shutil.move(produced, OUT / produced.name)
    for name in ("work", "out", "image"):
        shutil.rmtree(OUT / name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--artifact", action="store_true", help="use a local BST variant as IMAGE")
    parser.add_argument("image", nargs="?", default="")
    parser.add_argument("origin", nargs="?", default="")
    args = parser.parse_args(argv)
    if args.artifact and args.image not in ('cosmic', 'cosmic-nvidia'):
        parser.error('expected cosmic or cosmic-nvidia for --artifact')
    if bool(args.image) != bool(args.origin):
        parser.error('supply IMAGE and ORIGIN together, or neither')
    if args.origin:
        problem = origin_problem(args.origin)
        if problem:
            print(f"usage: just iso IMAGE ORIGIN. {problem}", file=sys.stderr)
            return 1
    shutil.rmtree(OUT, ignore_errors=True)
    try:
        if args.origin:
            build_from_image(args.image, args.origin, artifact=args.artifact)
        else:
            build_from_buildstream()
    except ValueError as error:
        print(f'live ISO build failed: {error}', file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"live ISO build failed: {error.cmd[0]} exited with {error.returncode}", file=sys.stderr)
        return 1
    for produced in sorted(OUT.iterdir()):
        print(f"{produced.stat().st_size:>12}  {produced.name}")
    print((OUT / "cosmic-live.json").read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
