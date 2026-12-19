#!/bin/sh
# Build OpenCV's cv2 module for the Haiku zip: the tracker's modules only.
#
# Copyright (C) 2026 Subtitld contributors
# SPDX-License-Identifier: GPL-3.0-or-later
#
#     sh tools/build_opencv_haiku.sh WORK_DIR
#
# WORK_DIR holds opencv_python_headless-<version>.tar.gz, the source
# distribution constraints.txt pins, downloaded and checked against PyPI's
# sha256 on another computer (Haiku's Python has no pip; tools/build_opencv.sh
# does the same check). Builds on Haiku, with HaikuPorts' cmake, ninja,
# python3.14 and numpy_python3.14, into WORK_DIR/stage/python/cv2.
#
# The same modules as tools/build_opencv.sh (core, imgproc, video, calib3d,
# features2d, flann; imgcodecs is left out: nothing here needs the binding's
# type stubs), no codec and no third-party library but zlib, linked
# statically into cv2 so it cannot clash with HaikuPorts' opencv libraries.
# -fPIC by hand and ENABLE_PIC=OFF, as HaikuPorts' recipe does: CMake's PIE
# flags make executables Haiku cannot link (none are built here anyway).
# Two jobs: more ran a 6 GB build VM out of memory once.
set -e
W=$(cd "${1:?WORK_DIR}" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
VERSION=$(sed -n 's/^opencv-python-headless==\(.*\)$/\1/p' "$HERE/../constraints.txt")
cd "$W"
rm -rf src build stage
mkdir src
tar xzf "opencv_python_headless-$VERSION.tar.gz" -C src
S="$W/src/opencv_python_headless-$VERSION/opencv"
NP=$(python3.14 -c "import numpy; print(numpy.get_include())")
OFF=""
for w in FFMPEG GSTREAMER V4L 1394 GTK QT OPENGL OPENCL IPP ITT EIGEN LAPACK JPEG PNG TIFF WEBP OPENJPEG JASPER \
         OPENEXR AVIF IMGCODEC_HDR IMGCODEC_SUNRASTER IMGCODEC_PXM IMGCODEC_PFM PROTOBUF QUIRC ADE VA VA_INTEL \
         TBB OPENMP CUDA SPNG VULKAN WAYLAND FREETYPE HARFBUZZ JPEGXL OPENVINO HPX OBSENSOR GDAL GDCM VTK; do
    OFF="$OFF -DWITH_$w=OFF"
done
cmake -S "$S" -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$W/stage" \
    -DBUILD_SHARED_LIBS=OFF -DENABLE_PIC=OFF "-DCMAKE_C_FLAGS=-fPIC" "-DCMAKE_CXX_FLAGS=-fPIC" \
    -DBUILD_LIST=core,imgproc,video,calib3d,features2d,flann,python3 $OFF \
    -DBUILD_ZLIB=ON -DCPU_BASELINE=SSE3 -DCPU_DISPATCH=SSE4_1,SSE4_2,AVX,FP16,AVX2 \
    -DBUILD_TESTS=OFF -DBUILD_PERF_TESTS=OFF -DBUILD_EXAMPLES=OFF -DBUILD_opencv_apps=OFF -DBUILD_DOCS=OFF \
    -DBUILD_JAVA=OFF -DBUILD_opencv_python2=OFF -DBUILD_opencv_python3=ON \
    -DPYTHON3_EXECUTABLE=/boot/system/bin/python3.14 -DPYTHON3_NUMPY_INCLUDE_DIRS="$NP" \
    -DOPENCV_PYTHON3_INSTALL_PATH="$W/stage/python" -DOPENCV_GENERATE_PKGCONFIG=OFF
ninja -C build -j2
cmake --install build
ls "$W"/stage/python/cv2/python-*/cv2*.so
