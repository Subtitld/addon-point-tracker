"""Shared fixtures: a synthetic clip with a known homography a frame.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 480, 270
SIGN = np.float32([[180, 90], [300, 90], [300, 170], [180, 170]])


def _texture(rng, h, w):
    texture = rng.integers(0, 256, (h // 4, w // 4), dtype=np.uint8)
    texture = cv2.resize(texture, (w, h), interpolation=cv2.INTER_NEAREST)
    cv2.putText(texture, 'EXIT 42', (8, h // 2 + 8), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 255, 3)
    return texture


def make_clip(count=60, pole=None, seed=3):
    """Grey frames of a textured sign moving over a soft background, and
    each frame's true corners. `pole` (first, last) hides most of it
    behind a bar for those frames."""
    rng = np.random.default_rng(seed)
    background = cv2.GaussianBlur(rng.integers(0, 120, (HEIGHT, WIDTH), dtype=np.uint8), (0, 0), 6)
    sign = _texture(rng, 80, 120)
    source = np.float32([[0, 0], [120, 0], [120, 80], [0, 80]])
    frames, corners = [], []
    centre = SIGN.mean(axis=0)
    for n in range(count):
        t = n / max(1, count - 1)
        angle, scale = np.radians(12 * np.sin(2 * np.pi * t)), 1 + 0.25 * t
        shift = np.float32([60 * np.sin(np.pi * t), 25 * t])
        rot = np.float32([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]) * scale
        quad = (SIGN - centre) @ rot.T + centre + shift
        quad[1] += [0, 6 * t]  # a little perspective
        matrix = cv2.getPerspectiveTransform(source, quad.astype(np.float32))
        layer = cv2.warpPerspective(sign, matrix, (WIDTH, HEIGHT))
        mask = cv2.warpPerspective(np.full_like(sign, 255), matrix, (WIDTH, HEIGHT))
        frame = np.where(mask > 128, layer, background).astype(np.uint8)
        if pole and pole[0] <= n <= pole[1]:
            x = int(quad[:, 0].mean())
            frame[:, x - 50:x + 50] = 30
        frames.append(frame)
        corners.append(quad.astype(np.float32))
    return frames, corners


@pytest.fixture
def clip():
    return make_clip()


def write_gray(path, frames):
    with open(path, 'wb') as handle:
        for frame in frames:
            handle.write(np.ascontiguousarray(frame).tobytes())
    return str(path)


def addon_command():
    binary = os.environ.get('POINT_TRACKER_TEST_BINARY')
    return [binary] if binary else [sys.executable, '-m', 'point_tracker_addon']


@pytest.fixture
def addon():
    process = subprocess.Popen(addon_command(), cwd=REPO_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    yield process
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
