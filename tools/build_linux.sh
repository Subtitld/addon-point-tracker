#!/usr/bin/env bash
# Build the Linux frozen add-on, its archive and the sources the release attaches,
# inside an AlmaLinux 8 container.
#
# Copyright (C) 2026 Subtitld contributors
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The bundle carries the build interpreter's libpython and an OpenCV built in
# the container, so it runs on any glibc at least as new as the build's: 2.28
# (tools/linux-build.Dockerfile), as for the other Subtitld add-ons.
#
#     tools/build_linux.sh
#
# writes, into the repository, owned by you:
#     point-tracker-<version>-linux-x86_64.zip              (+ .sha256)
#     point-tracker-<version>-libquadmath-source.tar.gz     (+ .sha256)  LGPL-2.1, numpy's
#     point-tracker-<version>-source.tar.gz                 (+ .sha256)  GPL-3.0 Corresponding Source
#
# The Corresponding Source archives the add-on at git HEAD: commit first.
# Needs Docker and the network.

set -euo pipefail

BUILD_IMAGE="${BUILD_IMAGE:-subtitld-point-tracker-build:almalinux8-py312}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="$(sed -n 's/^__version__ = .\(.*\).$/\1/p' "$ROOT/point_tracker_addon/__init__.py")"
NAME="point-tracker-${VERSION}"
ARCHIVE="${NAME}-linux-x86_64.zip"
QUADMATH_SRC="${NAME}-libquadmath-source.tar.gz"
SOURCE="${NAME}-source.tar.gz"
PIP_CACHE="${PIP_CACHE:-$HOME/.cache/subtitld-point-tracker-build-pip}"
SOURCES_CACHE="${SOURCES_CACHE:-$HOME/.cache/subtitld-point-tracker-build-sources}"
mkdir -p "$PIP_CACHE" "$SOURCES_CACHE"

if [ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]; then
    echo "warning: uncommitted changes; the Corresponding Source archives git HEAD, not them" >&2
fi

docker build -q -t "$BUILD_IMAGE" - < "$ROOT/tools/linux-build.Dockerfile" >/dev/null

docker run --rm \
    --user "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -v "$ROOT:/src" \
    -v "$PIP_CACHE:/tmp/.cache/pip" \
    -v "$SOURCES_CACHE:/tmp/.cache/sources" \
    -w /src \
    "$BUILD_IMAGE" \
    bash -euo pipefail -c "
        command -v nm >/dev/null || { echo 'nm is required for the libexpat check' >&2; exit 1; }
        git config --global --add safe.directory /src
        /usr/bin/python3.12 -m venv /tmp/build-venv
        . /tmp/build-venv/bin/activate
        pip install -q --upgrade pip

        rm -rf build/pyinstaller dist release-staging '$ARCHIVE' '$ARCHIVE.sha256' \\
            '$QUADMATH_SRC' '$QUADMATH_SRC.sha256' '$SOURCE' '$SOURCE.sha256'

        # OpenCV with the tracker's modules only; reused while its pin stands.
        wheel=\$(ls build/opencv-wheel/opencv_python_headless-*-linux_x86_64.whl 2>/dev/null | head -1 || true)
        if [ -z \"\$wheel\" ]; then
            pip install -q -c constraints.txt numpy
            PYTHON=python tools/build_opencv.sh build/opencv-wheel
            wheel=\$(ls build/opencv-wheel/opencv_python_headless-*-linux_x86_64.whl | head -1)
        fi
        pip install -q -c constraints.txt \"\$wheel\" '.[build]'
        python -c 'import cv2; print(\"cv2\", cv2.__version__)'

        pyinstaller pyinstaller.spec --noconfirm --log-level WARN --workpath build/pyinstaller
        dist/point-tracker-addon/point-tracker-addon --self-test

        # Every LGPL library in the bundle must be a build whose source is attached.
        python tools/build_libquadmath_source.py --check-bundle dist/point-tracker-addon

        mkdir -p release-staging/bin
        cp -R dist/point-tracker-addon/. release-staging/bin/
        cp manifest.json LICENSE README.md release-staging/
        python tools/collect_licences.py --bundle dist/point-tracker-addon \\
            --out release-staging/THIRD_PARTY_LICENSES --needs-source /tmp/sources.txt
        python tools/make_archive.py release-staging '$ARCHIVE'
        sha256sum '$ARCHIVE' > '$ARCHIVE.sha256'

        python tools/build_libquadmath_source.py --srpm-dir /tmp/.cache/sources --out '$QUADMATH_SRC'
        python tools/build_source_tarball.py --out '$SOURCE'
        sha256sum '$QUADMATH_SRC' > '$QUADMATH_SRC.sha256'
        sha256sum '$SOURCE' > '$SOURCE.sha256'
    "

echo "built $ARCHIVE and the source tarballs"
cat "$ROOT/$ARCHIVE.sha256" "$ROOT/$QUADMATH_SRC.sha256" "$ROOT/$SOURCE.sha256"
