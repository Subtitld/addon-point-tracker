"""The add-on through its JSON-line protocol, as Subtitld speaks it.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later

Runs `python -m point_tracker_addon`, or the frozen binary when
POINT_TRACKER_TEST_BINARY names it (tests/test_installed.py).
"""

from __future__ import annotations

import json
import time

import numpy as np

from conftest import HEIGHT, SIGN, WIDTH, make_clip, write_gray


def send(process, frame):
    process.stdin.write((json.dumps(frame) + '\n').encode())
    process.stdin.flush()


def read(process, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        if not line:
            raise AssertionError('the add-on closed its output: ' + process.stderr.read().decode(errors='replace')[-2000:])
        if line.strip():
            return json.loads(line)
    raise AssertionError('no answer')


def answers(process, req_id):
    out = []
    while True:
        frame = read(process)
        if frame.get('id') != req_id:
            continue
        out.append(frame)
        if frame['type'] in ('result', 'error'):
            return out


def request(path, scale=1.0, **extra):
    """The sign's box drawn on frame 0, the frames written at `scale` of a
    picture twice the clip's size (so fractions, rect and scale all count)."""
    params = {'tracker': 'surface', 'frames_path': path, 'frames_format': 'gray',
              'frames_size': [int(WIDTH * scale), int(HEIGHT * scale)], 'frames_rect': [0, 0, 2 * WIDTH, 2 * HEIGHT],
              'start_frame': 100, 'end_frame': 160, 'reference_frame': 100, 'fps': 25.0,
              'width': 2 * WIDTH, 'height': 2 * HEIGHT,
              'box': [180 / WIDTH, 90 / HEIGHT, 120 / WIDTH, 80 / HEIGHT], 'options': {}}
    params.update(extra)
    return params


def test_hello(addon):
    hello = read(addon)
    assert hello['type'] == 'hello' and hello['addon'] == 'point-tracker' and hello['protocol'] == 1
    assert hello['capabilities'] == [{'task': 'video.track', 'trackers': [
        {'id': 'surface', 'name': 'Flat surface', 'kind': 'surface', 'speed': 'fast', 'frames': 'gray'}]}]


def test_tracks_in_picture_fractions(addon, tmp_path):
    frames, corners = make_clip()
    path = write_gray(tmp_path / 'frames.gray', frames)
    read(addon)
    send(addon, {'type': 'ready', 'host': 'test'})
    send(addon, {'id': 'r1', 'type': 'video.track', 'params': request(path)})
    got = answers(addon, 'r1')
    kinds = [frame['type'] for frame in got]
    assert kinds[-1] == 'result', got[-1]
    assert 'partial' in kinds and 'progress' in kinds
    partial = [s for frame in got if frame['type'] == 'partial' for s in frame['data']['samples']]
    result = got[-1]['data']['samples']
    assert sorted(s[0] for s in partial) == [s[0] for s in result] == list(range(100, 160))
    assert got[-1]['data']['lost'] == 0
    for sample, quad in zip(result, corners):
        centre = quad.mean(axis=0)
        assert abs(sample[1] - centre[0] / WIDTH) < 0.01 and abs(sample[2] - centre[1] / HEIGHT) < 0.01
    assert abs(result[0][3] - 120 / WIDTH) < 1e-3 and result[0][5] == 1.0
    progress = [frame['value'] for frame in got if frame['type'] == 'progress']
    assert progress == sorted(progress) and progress[-1] == 1.0


def test_scaled_down_frames(addon, tmp_path):
    frames, corners = make_clip()
    import cv2
    small = [cv2.resize(f, (WIDTH // 2, HEIGHT // 2), interpolation=cv2.INTER_AREA) for f in frames]
    path = write_gray(tmp_path / 'small.gray', small)
    read(addon)
    send(addon, {'id': 's', 'type': 'video.track', 'params': request(path, scale=0.5)})
    result = answers(addon, 's')[-1]
    assert result['type'] == 'result', result
    last, centre = result['data']['samples'][-1], corners[-1].mean(axis=0)
    assert abs(last[1] - centre[0] / WIDTH) < 0.015 and abs(last[2] - centre[1] / HEIGHT) < 0.015


def test_fewer_frames_than_asked(addon, tmp_path):
    frames, _ = make_clip()
    path = write_gray(tmp_path / 'short.gray', frames[:30])
    read(addon)
    send(addon, {'id': 'short', 'type': 'video.track', 'params': request(path)})
    result = answers(addon, 'short')[-1]
    assert result['type'] == 'result' and len(result['data']['samples']) == 30


def test_errors(addon, tmp_path):
    frames, _ = make_clip(count=5)
    path = write_gray(tmp_path / 'f.gray', frames)
    read(addon)
    cases = {
        'nofile': request(str(tmp_path / 'missing.gray')),
        'ffv1': request(path, frames_format='ffv1'),
        'tracker': request(path, tracker='vit'),
        'box': request(path, box=[0.1, 0.1, 0, 0.2]),
        'reference': request(path, reference_frame=99),
    }
    for name, params in cases.items():
        send(addon, {'id': name, 'type': 'video.track', 'params': params})
        last = answers(addon, name)[-1]
        assert last['type'] == 'error' and last['code'] == 'bad_params', (name, last)
    flat = write_gray(tmp_path / 'flat.gray', [np.full((HEIGHT, WIDTH), 90, np.uint8)] * 5)
    send(addon, {'id': 'flat', 'type': 'video.track', 'params': request(flat, end_frame=105)})
    last = answers(addon, 'flat')[-1]
    assert last['type'] == 'error' and last['code'] == 'no_detail', last
    send(addon, {'id': 'other', 'type': 'tts.synthesize', 'params': {}})
    assert answers(addon, 'other')[-1]['code'] == 'bad_params'


def test_cancel(addon, tmp_path):
    frames, _ = make_clip(count=600)
    path = write_gray(tmp_path / 'long.gray', frames)
    read(addon)
    send(addon, {'id': 'long', 'type': 'video.track', 'params': request(path, end_frame=700)})
    first = read(addon)
    assert first['id'] == 'long' and first['type'] in ('partial', 'progress')
    send(addon, {'type': 'cancel', 'target': 'long'})
    last = answers(addon, 'long')[-1]
    assert last['type'] == 'error' and last['code'] == 'cancelled', last


def test_shutdown(addon):
    read(addon)
    send(addon, {'type': 'shutdown'})
    assert addon.wait(timeout=10) == 0
