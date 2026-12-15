#!/usr/bin/env bash
# Build a small OpenCV wheel: only the modules the tracker uses.
#
# Copyright (C) 2026 Subtitld contributors
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The opencv-python-headless wheel on PyPI is 150 MB unpacked: it carries
# FFmpeg, OpenBLAS, OpenSSL, libvpx, libaom and dav1d for video and image
# files the tracker never opens (Subtitld hands it raw grey frames). This
# builds the same package from its source distribution with core, imgproc,
# video (optical flow), calib3d (homography), features2d (ORB), flann and
# imgcodecs without codecs,
# only, and no third-party library but zlib's, bundled by OpenCV.
#
#     tools/build_opencv.sh OUT_DIR     # with the Python that will freeze the add-on
#
# The wheel goes to OUT_DIR. Needs cmake, a C++ compiler and the network.

set -euo pipefail
OUT="${1:?OUT_DIR}"
PYTHON="${PYTHON:-python}"
VERSION="$(sed -n 's/^opencv-python-headless==\(.*\)$/\1/p' "$(dirname "$0")/../constraints.txt")"

# imgcodecs (no codec in it, all are off): the binding's type stubs need imread.
modules='core,imgproc,imgcodecs,video,calib3d,features2d,flann,python3'
off=''
for w in FFMPEG GSTREAMER V4L JPEG PNG TIFF WEBP OPENJPEG JASPER OPENEXR IMGCODEC_HDR IMGCODEC_SUNRASTER \
         IMGCODEC_PXM IMGCODEC_PFM AVIF IPP ITT OPENCL VA VA_INTEL LAPACK EIGEN PROTOBUF QUIRC ADE OBSENSOR \
         GTK QT OPENGL VTK 1394 GDAL GDCM AVFOUNDATION MSMF DSHOW OPENVINO TBB HPX OPENMP CUDA SPNG OPENNI2 \
         VULKAN WAYLAND FREETYPE HARFBUZZ JPEGXL; do
    off="$off -DWITH_$w=OFF"
done
export ENABLE_HEADLESS=1 ENABLE_CONTRIB=0
export CMAKE_ARGS="-DBUILD_LIST=$modules $off -DBUILD_TESTS=OFF -DBUILD_PERF_TESTS=OFF -DBUILD_EXAMPLES=OFF \
-DBUILD_DOCS=OFF -DBUILD_JAVA=OFF -DBUILD_opencv_apps=OFF -DOPENCV_GENERATE_PKGCONFIG=OFF -DCPU_BASELINE=SSE3 \
-DCPU_DISPATCH=SSE4_1,SSE4_2,AVX,FP16,AVX2"
case "$(uname -m)" in arm64|aarch64) CMAKE_ARGS="${CMAKE_ARGS/-DCPU_BASELINE=SSE3/-DCPU_BASELINE=NEON}"; CMAKE_ARGS="${CMAKE_ARGS/-DCPU_DISPATCH=SSE4_1,SSE4_2,AVX,FP16,AVX2/-DCPU_DISPATCH=}";; esac
# opencv-python's setup.py uses scikit-build's CMaker, gone from 0.18 on;
# scikit-build 0.17's compiler probe needs CMake 4 told to accept it.
build_pins="$(mktemp)"; echo 'scikit-build==0.17.6' > "$build_pins"
export PIP_BUILD_CONSTRAINT="$build_pins" PIP_CONSTRAINT="$build_pins" CMAKE_POLICY_VERSION_MINIMUM=3.5
export MAKEFLAGS="-j$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"
"$PYTHON" -m pip wheel --no-deps --no-binary opencv-python-headless -w "$OUT" \
    "opencv-python-headless==$VERSION"
ls "$OUT"/opencv_python_headless-*.whl
