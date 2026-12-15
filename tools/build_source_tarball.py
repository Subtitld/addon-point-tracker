#!/usr/bin/env python3
"""Build the GPL-3.0 Corresponding Source tarball attached to every release.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later

The add-on is GPL-3.0-or-later. Its archives are downloads, so section 6(d)
applies: the Corresponding Source is offered from the same place, the GitHub
release, at no charge. (Adapted from addon-inflect's tool of the same name.)

The tarball holds:

    point-tracker-addon-<version>.tar.gz   the add-on: code, spec, tools, workflow (git HEAD)
    opencv-python-headless-<v>.tar.gz      the PyPI sdist the frozen OpenCV is built from (Apache-2.0)
    README.md

    python tools/build_source_tarball.py --out point-tracker-26.12.1-source.tar.gz
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from point_tracker_addon import __version__  # noqa: E402


def _pinned(package: str) -> str:
    for line in (REPO_ROOT / 'constraints.txt').read_text(encoding='utf-8').splitlines():
        if line.startswith(package + '=='):
            return line.split('==', 1)[1].strip()
    raise SystemExit(f'FATAL: {package} is not pinned in constraints.txt')


def _run(args: list[str], cwd: Path | None = None) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _sdist(package: str, version: str, dest: Path) -> str:
    with urllib.request.urlopen(f'https://pypi.org/pypi/{package}/{version}/json', timeout=60) as response:
        meta = json.load(response)
    entry = next((u for u in meta['urls'] if u['packagetype'] == 'sdist'), None)
    if entry is None:
        raise SystemExit(f'FATAL: {package} {version} has no sdist on PyPI')
    print(f"  {entry['filename']}", file=sys.stderr)
    with urllib.request.urlopen(entry['url'], timeout=600) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != entry['digests']['sha256']:
        raise SystemExit(f"FATAL: {entry['filename']} does not match PyPI's sha256")
    (dest / entry['filename']).write_bytes(data)
    return entry['filename']


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        staging = Path(tmp) / f'point-tracker-{__version__}-source'
        staging.mkdir()
        print('Assembling the Corresponding Source...', file=sys.stderr)
        opencv = _sdist('opencv-python-headless', _pinned('opencv-python-headless'), staging)
        addon = f'point-tracker-addon-{__version__}'
        head = _run(['git', 'rev-parse', 'HEAD'], cwd=REPO_ROOT)
        _run(['git', 'archive', '--format=tar.gz', f'--prefix={addon}/', '-o', str(staging / f'{addon}.tar.gz'),
              'HEAD'], cwd=REPO_ROOT)

        (staging / 'README.md').write_text(f"""# Corresponding Source: Subtitld Point tracker add-on {__version__}

The complete corresponding source of the `point-tracker-{__version__}-*.zip`
archives on the same GitHub release, under GPL-3.0 section 6(d).

| File | What | Revision | Licence |
|---|---|---|---|
| `{addon}.tar.gz` | the add-on: code, pyinstaller.spec, tools, CI workflow | {head} | GPL-3.0-or-later |
| `{opencv}` | OpenCV and its Python binding, as frozen | PyPI sdist | Apache-2.0 |

## Rebuilding

`tools/build_opencv.sh` builds OpenCV from the sdist above with only the
modules the tracker uses (core, imgproc, video, calib3d, features2d, flann);
PyInstaller then freezes the add-on with `pyinstaller.spec`, the dependencies
pinned by `constraints.txt`. Linux builds in an AlmaLinux 8 container
(`tools/build_linux.sh`); macOS and Windows the same way on GitHub's runners
(`.github/workflows/release.yml`).
""", encoding='utf-8')

        args.out.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(args.out, 'w:gz') as tar:
            tar.add(staging, arcname=staging.name)
    print(f'wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
