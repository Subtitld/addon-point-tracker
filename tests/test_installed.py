"""The frozen, installed add-on: the protocol tests against its binary.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later

    POINT_TRACKER_TEST_BINARY=/path/to/bin/point-tracker-addon pytest tests/test_installed.py
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest

BINARY = os.environ.get('POINT_TRACKER_TEST_BINARY')
pytestmark = pytest.mark.skipif(not BINARY, reason='POINT_TRACKER_TEST_BINARY is not set')

if BINARY:
    from test_protocol import (test_cancel, test_errors, test_hello, test_scaled_down_frames,  # noqa: F401
                               test_shutdown, test_tracks_in_picture_fractions)


def test_self_test():
    done = subprocess.run([BINARY, '--self-test'], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout.strip().splitlines()[-1])
    assert report['ok'], report
