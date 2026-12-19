"""manifest.json, pyproject and the code agree with each other.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from point_tracker_addon import ADDON_ID, __version__
from point_tracker_addon import __main__ as addon

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((REPO_ROOT / 'manifest.json').read_text(encoding='utf-8'))


def test_versions_agree():
    pyproject = tomllib.loads((REPO_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    assert MANIFEST['version'] == __version__ == pyproject['project']['version'] == addon.ADDON_VERSION
    assert re.fullmatch(r'\d\d\.\d\d\.\d+', __version__), 'versions are YY.MM.N'
    assert MANIFEST['id'] == ADDON_ID == 'point-tracker'


def test_manifest_lists_what_the_code_offers():
    assert MANIFEST['tasks'] == ['video.track']
    assert MANIFEST['trackers'] == addon.TRACKERS == addon.hello()['capabilities'][0]['trackers']
    assert MANIFEST['compute'] == 'cpu'
    assert MANIFEST['executable'] == 'bin/point-tracker-addon'
    # Haiku runs from source on HaikuPorts' Python, with its own cv2 (tools/build_haiku.py).
    assert set(MANIFEST['platforms']) == {'linux', 'macos', 'windows', 'haiku'}
    assert MANIFEST['haiku_packages'] == ['python3.14', 'numpy_python3.14']
    assert MANIFEST['license'] == 'GPL-3.0-or-later'
    # video.track arrives with 27.01.
    assert MANIFEST['min_subtitld'] == '27.01'
