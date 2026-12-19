"""Build the Haiku release zip.

    python3.14 tools/build_haiku.py --cv2 /build/pt/opencv/stage/python/cv2 --sdist opencv_python_headless-4.14.0.94.tar.gz

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later

On Linux, macOS and Windows the release workflow freezes the add-on with
PyInstaller, which has no Haiku bootloader. On Haiku the add-on runs from
source on HaikuPorts' Python instead. The zip holds, under the folder the
manifest's `executable` names:

    bin/point-tracker-addon  shell launcher (the manifest's executable)
    bin/boot.py              puts app/ and lib/ on sys.path, calls main()
    bin/app/                 point_tracker_addon/, as on the other platforms
    bin/lib/cv2/             OpenCV's Python module, built on Haiku with the
                             tracker's modules only (tools/build_opencv_haiku.sh)

plus manifest.json, LICENSE, README.md and THIRD_PARTY_LICENSES/ at the
root, as on the other platforms. numpy comes from the Haiku packages the
manifest lists in `haiku_packages`; Subtitld checks they are installed and
offers to install the missing ones with pkgman.

HaikuPorts' and hpkg.subtitld.org's OpenCV packages lack optical flow
(video), the homography (calib3d) and ORB (features2d), so the add-on
carries its own cv2, linked statically: it cannot clash with them. OpenCV
is built from the same opencv-python-headless source distribution as on the
other platforms (constraints.txt), checked against PyPI's sha256, and with
the same modules, no codec and no third-party library but zlib.

cv2 is built on Haiku, so this runs there (the build VM), not in the release
workflow; the zip is attached to the release by hand:

    sh tools/build_opencv_haiku.sh /build/pt/opencv
    python3.14 tools/build_haiku.py --cv2 /build/pt/opencv/stage/python/cv2 \\
        --sdist /build/pt/opencv/opencv_python_headless-<version>.tar.gz
    sha256sum point-tracker-X.Y.Z-haiku-x86_64.zip > point-tracker-X.Y.Z-haiku-x86_64.zip.sha256
    gh release upload vX.Y.Z point-tracker-X.Y.Z-haiku-x86_64.zip{,.sha256}
"""

from __future__ import annotations

import argparse
import json
import shutil
import stat
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from point_tracker_addon import __version__  # noqa: E402

PLATFORM_LABEL = 'haiku-x86_64'

LAUNCHER = '''#!/bin/sh
# Subtitld add-on launcher for Haiku: runs the add-on on HaikuPorts' Python.
# Shell builtins and the package's own path only: the add-on may be started
# with a PATH that has neither dirname nor Python on it.
case $0 in */*) here=${{0%/*}} ;; *) here=. ;; esac
here=$(cd "$here" && pwd -P)
exec /boot/system/bin/{python} -I "$here/boot.py" "$@"
'''

# -I: no PYTHONPATH, user site or script folder from whoever started us
# (Subtitld's own environment must not leak into the add-on).
BOOT = '''import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, 'app'), os.path.join(here, 'lib')]
sys.argv[0] = os.path.join(here, {exe_name!r})

from {module} import {function}

sys.exit({function}())
'''

# What the zip's manifest.json says differently from the repository's.
HAIKU_OVERRIDES = {
    'summary': ('Makes a subtitle follow something flat and rigid in the picture, a sign, a screen or a logo: '
                'draw a box around it on the preview and its margins are keyed to move with it. Optical flow '
                'and a homography with OpenCV, on the CPU, many times faster than real time. The Haiku build '
                'runs on HaikuPorts\' Python with its own OpenCV.'),
}

# OpenCV's notices: the opencv-python packaging's licence and the
# third-party ones, as its wheel ships them, and OpenCV's own (Apache-2.0),
# as opencv/LICENSE is saved as OPENCV-LICENSE.
OPENCV_NOTICES = {'LICENSE.txt': 'LICENSE.txt', 'LICENSE-3RD-PARTY.txt': 'LICENSE-3RD-PARTY.txt',
                  'opencv/LICENSE': 'OPENCV-LICENSE'}

THIRD_PARTY_README = '''# Third-party licences (Haiku build)

The add-on itself is GPL-3.0-or-later (LICENSE at the root of this archive).

- `opencv-python-headless/`: OpenCV {opencv}, built on Haiku from the
  opencv-python-headless source distribution with core, imgproc, video,
  calib3d, features2d and flann only, linked statically into `bin/lib/cv2/`.
  Apache-2.0 (OPENCV-LICENSE); the opencv-python packaging is MIT (LICENSE.txt).
  The only third-party library built into it is zlib (Zlib licence), whose
  notice is in LICENSE-3RD-PARTY.txt with the others that source can build.

Not in this archive: Python and numpy, which come from Haiku's own packages
(python3.14, numpy_python3.14) under their own licences.

The complete corresponding source is point-tracker-{version}-source.tar.gz in
the same release; OpenCV's is the opencv-python-headless {opencv} source
distribution on PyPI.
'''


def haiku_manifest(manifest: dict) -> dict:
    out = dict(manifest)
    out.update(HAIKU_OVERRIDES)
    return out


def _entry_point(pyproject: dict, exe_name: str) -> tuple[str, str]:
    """`module`, `function` of the console script named like the executable."""
    scripts = pyproject.get('project', {}).get('scripts', {})
    target = scripts.get(exe_name)
    if not target:
        raise SystemExit(f'FATAL: pyproject.toml has no [project.scripts] entry {exe_name!r}')
    module, _, function = target.partition(':')
    return module, function or 'main'


def _python_for(manifest: dict) -> str:
    """The HaikuPorts Python the add-on runs on, from `haiku_packages`."""
    for name in manifest.get('haiku_packages') or []:
        if name.startswith('python3.') and '_' not in name:
            return name
    raise SystemExit('FATAL: manifest.json haiku_packages names no python3.x package')


def _opencv_version() -> str:
    for line in (ROOT / 'constraints.txt').read_text(encoding='utf-8').splitlines():
        if line.startswith('opencv-python-headless=='):
            return line.split('==', 1)[1].strip()
    raise SystemExit('FATAL: constraints.txt pins no opencv-python-headless')


def _notices(sdist: Path, version: str, target: Path) -> None:
    """OpenCV's notices from the source distribution cv2 was built from."""
    target.mkdir(parents=True)
    with tarfile.open(sdist) as tar:
        for name, saved in OPENCV_NOTICES.items():
            member = tar.getmember(f'opencv_python_headless-{version}/{name}')
            (target / saved).write_bytes(tar.extractfile(member).read())


def _relative_config(cv2: Path) -> None:
    """cv2's config files, as `cmake --install` writes them, name the build
    folder; the wheels' name LOADER_DIR, the package's own folder, instead.
    cv2 is static, so no library folder is needed."""
    _write(cv2 / 'config.py', 'BINARIES_PATHS = [] + BINARIES_PATHS\n')
    versioned = sorted(cv2.glob('config-3.*.py'))
    if len(versioned) != 1:
        raise SystemExit(f'FATAL: expected one config-3.x.py in {cv2}, found {versioned}')
    folder = versioned[0].stem.removeprefix('config-')
    _write(versioned[0], 'import os\n\nPYTHON_EXTENSIONS_PATHS = [\n'
           f'    os.path.join(LOADER_DIR, {"python-" + folder!r})\n] + PYTHON_EXTENSIONS_PATHS\n')


def _write(path: Path, text: str, executable: bool = False) -> None:
    path.write_text(text, encoding='utf-8', newline='\n')
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _zip(folder: Path, archive: Path) -> None:
    """Zip `folder`'s contents, keeping Unix modes (the launcher must stay
    executable; Subtitld puts the bits back on extraction)."""
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(folder.rglob('*')):
            if path.is_file():
                zf.write(path, path.relative_to(folder).as_posix())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--cv2', type=Path, required=True, help='the cv2 package folder built on Haiku')
    parser.add_argument('--sdist', type=Path, required=True, help='the opencv-python-headless sdist it was built from')
    parser.add_argument('--out', type=Path, default=ROOT, help='where the zip goes (default: repo root)')
    parser.add_argument('--any-platform', action='store_true',
                        help='pack a cv2 built on another system (a test; not a Haiku archive)')
    args = parser.parse_args(argv)

    manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
    pyproject = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    if 'haiku' not in (manifest.get('platforms') or []):
        raise SystemExit('FATAL: manifest.json platforms has no "haiku"')
    if manifest['version'] != __version__:
        raise SystemExit(f'FATAL: manifest.json is {manifest["version"]}, point_tracker_addon is {__version__}')
    opencv = _opencv_version()
    if args.sdist.name != f'opencv_python_headless-{opencv}.tar.gz':
        raise SystemExit(f'FATAL: {args.sdist.name} is not the opencv-python-headless {opencv} source')
    native = sorted(args.cv2.rglob('cv2*.so'))
    if len(native) != 1:
        raise SystemExit(f'FATAL: expected one cv2 extension module in {args.cv2}, found {native}')
    if not args.any_platform and sys.platform != 'haiku' and 'haiku' not in native[0].name:
        raise SystemExit(f'FATAL: {native[0].name} was not built on Haiku')

    exe_rel = Path(manifest['executable'])
    exe_name = exe_rel.name
    module, function = _entry_point(pyproject, exe_name)
    packages = pyproject.get('tool', {}).get('setuptools', {}).get('packages') or [module.split('.')[0]]

    staging = ROOT / 'release-staging-haiku'
    shutil.rmtree(staging, ignore_errors=True)
    bundle = staging / exe_rel.parent
    (bundle / 'app').mkdir(parents=True)
    for package in packages:
        shutil.copytree(ROOT / package, bundle / 'app' / package,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    shutil.copytree(args.cv2, bundle / 'lib' / 'cv2', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    _relative_config(bundle / 'lib' / 'cv2')

    _write(bundle / exe_name, LAUNCHER.format(python=_python_for(manifest)), executable=True)
    _write(bundle / 'boot.py', BOOT.format(exe_name=exe_name, module=module, function=function))
    _write(staging / 'manifest.json', json.dumps(haiku_manifest(manifest), indent=2, ensure_ascii=False) + '\n')
    for name in ('LICENSE', 'README.md'):
        shutil.copy2(ROOT / name, staging / name)
    licences = staging / 'THIRD_PARTY_LICENSES'
    _notices(args.sdist, opencv, licences / 'opencv-python-headless')
    _write(licences / 'README.md', THIRD_PARTY_README.format(opencv=opencv, version=__version__))

    args.out.mkdir(parents=True, exist_ok=True)
    archive = args.out / f'{manifest["id"]}-{manifest["version"]}-{PLATFORM_LABEL}.zip'
    archive.unlink(missing_ok=True)
    _zip(staging, archive)
    print(archive)
    return 0


if __name__ == '__main__':
    sys.exit(main())
