"""Point tracker add-on for Subtitld: JSON-line protocol entry point.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
details: https://www.gnu.org/licenses/gpl-3.0.html

What this add-on is
-------------------
Serves `video.track` with one tracker, `surface`: a flat, rigid thing (a
sign, a screen, a logo) followed with optical flow and a homography, on the
CPU, with OpenCV (tracker.py). No model, nothing downloaded.

The request
-----------
    {tracker, frames_path, frames_format: 'gray', frames_size: [w, h],
     frames_rect: [x, y, w, h], start_frame, end_frame, reference_frame, fps,
     width, height, box: [x, y, w, h], options}

frames_path holds the frames start_frame up to end_frame (not included) as
raw grey levels, w x h bytes each, covering frames_rect of the picture
(width x height pixels). box is the box drawn on reference_frame, top-left
x, y, w, h in fractions of the picture.

Answers: partials {samples: [[frame, cx, cy, w, h, confidence], ...]} as
they come (centre and size in fractions of the picture, confidence 0 where
lost), progress, then a result with every frame's sample. A cancel stops it
between frames.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import sys
import threading
import time
import traceback

from point_tracker_addon import ADDON_ID, PROTOCOL_VERSION, __version__

ADDON_VERSION = __version__
TASK = 'video.track'
TRACKERS = [{'id': 'surface', 'name': 'Flat surface', 'kind': 'surface', 'speed': 'fast', 'frames': 'gray'}]

ERR_BAD_PARAMS = 'bad_params'
ERR_INTERNAL = 'internal'
ERR_CANCELLED = 'cancelled'
ERR_NO_DETAIL = 'no_detail'
ERR_OOM = 'out_of_memory'

log = logging.getLogger('point_tracker_addon')

_PROTO_IN = None
_PROTO_OUT = None
_proto_lock = threading.Lock()


def _claim_protocol_stdio() -> None:
    """Give the protocol the real stdin/stdout alone, at the fd level, so a
    stray print cannot land in it."""
    global _PROTO_IN, _PROTO_OUT
    try:
        sys.stdout.flush()
        in_fd, out_fd = os.dup(0), os.dup(1)
        devnull = os.open(os.devnull, os.O_RDONLY)
        try:
            os.dup2(devnull, 0)
        finally:
            os.close(devnull)
        os.dup2(2, 1)
        _PROTO_IN = os.fdopen(in_fd, 'rb')
        _PROTO_OUT = os.fdopen(out_fd, 'wb')
    except (OSError, ValueError, AttributeError):
        _PROTO_IN, _PROTO_OUT = sys.stdin.buffer, sys.stdout.buffer
    sys.stdin = open(os.devnull, encoding='utf-8')
    sys.stdout = sys.stderr


def _emit(frame: dict) -> None:
    data = (json.dumps(frame, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    out = _PROTO_OUT if _PROTO_OUT is not None else sys.stdout.buffer
    with _proto_lock:
        try:
            out.write(data)
            out.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass


def _emit_error(req_id: str, code: str, message: str, retryable: bool = False) -> None:
    _emit({'id': req_id, 'type': 'error', 'code': code, 'message': message, 'retryable': retryable})


class _AddonError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class _Request:
    def __init__(self, req_id: str):
        self.id = req_id
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None


_active: dict[str, _Request] = {}
_active_lock = threading.Lock()


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------
def _numbers(value, count, name):
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise _AddonError(ERR_BAD_PARAMS, f'{name} must be {count} numbers')
    try:
        out = [float(v) for v in value]
    except (TypeError, ValueError):
        raise _AddonError(ERR_BAD_PARAMS, f'{name} must be {count} numbers') from None
    if not all(v == v and abs(v) != float('inf') for v in out):
        raise _AddonError(ERR_BAD_PARAMS, f'{name} must be finite')
    return out


def parse(params: dict) -> dict:
    """The request's values checked: raises _AddonError(bad_params)."""
    tracker = params.get('tracker') or 'surface'
    if tracker not in {t['id'] for t in TRACKERS}:
        raise _AddonError(ERR_BAD_PARAMS, f'unknown tracker {tracker!r}')
    if (params.get('frames_format') or 'gray') != 'gray':
        raise _AddonError(ERR_BAD_PARAMS, 'this tracker reads grey frames only')
    path = params.get('frames_path')
    if not isinstance(path, str) or not os.path.isfile(path):
        raise _AddonError(ERR_BAD_PARAMS, 'frames_path is not a file')
    size = [int(v) for v in _numbers(params.get('frames_size'), 2, 'frames_size')]
    if size[0] < 8 or size[1] < 8:
        raise _AddonError(ERR_BAD_PARAMS, 'frames_size is too small')
    try:
        first, end = int(params['start_frame']), int(params['end_frame'])
        reference = int(params.get('reference_frame', first))
    except (KeyError, TypeError, ValueError):
        raise _AddonError(ERR_BAD_PARAMS, 'start_frame, end_frame and reference_frame must be whole numbers') from None
    if end <= first or not first <= reference < end:
        raise _AddonError(ERR_BAD_PARAMS, 'the reference frame must be among the frames')
    frame_bytes = size[0] * size[1]
    count = os.path.getsize(path) // frame_bytes
    if count < end - first:
        end = first + count  # the video ended sooner; track what is there
        if end <= reference:
            raise _AddonError(ERR_BAD_PARAMS, 'frames_path holds fewer frames than the reference frame needs')
    width = float(params.get('width') or 0) or float(size[0])
    height = float(params.get('height') or 0) or float(size[1])
    rect = _numbers(params.get('frames_rect') or [0, 0, width, height], 4, 'frames_rect')
    box = _numbers(params.get('box'), 4, 'box')
    if box[2] <= 0 or box[3] <= 0:
        raise _AddonError(ERR_BAD_PARAMS, 'the box is empty')
    return {'path': path, 'size': size, 'count': count, 'first': first, 'end': end, 'reference': reference,
            'width': width, 'height': height, 'rect': rect, 'box': box}


def to_frames(request, box):
    """The box in fractions of the picture as pixels of the frames read."""
    rx, ry, rw, rh = request['rect']
    sx, sy = request['size'][0] / rw, request['size'][1] / rh
    x, y, w, h = box
    return [(x * request['width'] - rx) * sx, (y * request['height'] - ry) * sy,
            w * request['width'] * sx, h * request['height'] * sy]


def to_picture(request, sample):
    """A Sample in pixels of the frames read as [frame, cx, cy, w, h,
    confidence] in fractions of the picture."""
    rx, ry, rw, rh = request['rect']
    sx, sy = rw / request['size'][0], rh / request['size'][1]
    return [int(sample.frame), round((sample.x * sx + rx) / request['width'], 6),
            round((sample.y * sy + ry) / request['height'], 6),
            round(sample.w * sx / request['width'], 6), round(sample.h * sy / request['height'], 6),
            round(sample.confidence, 4)]


def _handle_track(state: _Request, params: dict) -> None:
    from point_tracker_addon import tracker

    request = parse(params)
    frame_at = tracker.reader(request['path'], request['size'][0], request['size'][1], request['count'])
    first = request['first']
    total = request['end'] - first
    started = time.monotonic()

    def report(samples, done):
        _emit({'id': state.id, 'type': 'partial', 'data': {'samples': [to_picture(request, s) for s in samples]}})
        _emit({'id': state.id, 'type': 'progress', 'value': round(min(1.0, done / total), 4),
               'message': f'{done} of {total} frames'})

    try:
        samples = tracker.track(lambda n: frame_at(n - first), first, request['end'], request['reference'],
                                to_frames(request, request['box']), report=report, cancelled=state.cancel.is_set)
    except tracker.NoDetail as error:
        raise _AddonError(ERR_NO_DETAIL, f'There is too little detail in the box to follow ({error}). '
                                         'Draw it around something with edges or texture.') from None
    if samples is None:
        raise _AddonError(ERR_CANCELLED, 'cancelled')
    lost = sum(1 for s in samples if s.confidence <= 0)
    elapsed = time.monotonic() - started
    log.info('tracked %d frames in %.2f s (%.1f ms a frame), %d lost', len(samples), elapsed,
             1000 * elapsed / max(1, len(samples)), lost)
    _emit({'id': state.id, 'type': 'result',
           'data': {'samples': [to_picture(request, s) for s in samples], 'lost': lost}})


def _spawn(req_id: str, params: dict) -> None:
    state = _Request(req_id)
    with _active_lock:
        _active[req_id] = state

    def run():
        try:
            _handle_track(state, params)
        except _AddonError as error:
            _emit_error(req_id, error.code, error.message)
        except MemoryError:
            _emit_error(req_id, ERR_OOM, 'out of memory')
        except Exception as error:  # noqa: BLE001
            log.error('track failed: %s\n%s', error, traceback.format_exc())
            _emit_error(req_id, ERR_INTERNAL, f'{type(error).__name__}: {error}')
        finally:
            with _active_lock:
                _active.pop(req_id, None)

    state.thread = threading.Thread(target=run, name=f'track-{req_id}', daemon=True)
    state.thread.start()


# ---------------------------------------------------------------------------
# Handshake and frame loop
# ---------------------------------------------------------------------------
def hello() -> dict:
    return {'type': 'hello', 'protocol': PROTOCOL_VERSION, 'addon': ADDON_ID, 'version': ADDON_VERSION,
            'capabilities': [{'task': TASK, 'trackers': TRACKERS}]}


def _read_frame():
    source = _PROTO_IN if _PROTO_IN is not None else sys.stdin.buffer
    line = source.readline()
    if not line:
        return None
    text = line.decode('utf-8', errors='replace').strip().lstrip('﻿')
    if not text:
        return {}
    try:
        frame = json.loads(text)
    except ValueError as error:
        log.warning('malformed frame %r: %s', line[:200], error)
        return {}
    return frame if isinstance(frame, dict) else {}


def _main_loop() -> int:
    while True:
        frame = _read_frame()
        if frame is None:
            log.info('stdin closed; exiting')
            return 0
        if not frame:
            continue
        kind = frame.get('type')
        if kind == 'shutdown':
            return 0
        if kind == 'ready':
            log.info('handshake complete; host=%s %s', frame.get('host'), frame.get('host_version'))
            continue
        if kind == 'cancel':
            with _active_lock:
                state = _active.get(frame.get('target')) if isinstance(frame.get('target'), str) else None
            if state is not None:
                state.cancel.set()
            continue
        req_id = frame.get('id')
        if kind == TASK:
            if not isinstance(req_id, str) or not req_id:
                continue
            params = frame.get('params') or {}
            if not isinstance(params, dict):
                _emit_error(req_id, ERR_BAD_PARAMS, 'params must be an object')
                continue
            _spawn(req_id, params)
            continue
        if isinstance(req_id, str) and req_id:
            _emit_error(req_id, ERR_BAD_PARAMS, f'unsupported frame type {kind!r}')


def _stop_workers(budget: float = 3.5) -> None:
    with _active_lock:
        states = list(_active.values())
    for state in states:
        state.cancel.set()
    deadline = time.monotonic() + budget
    for state in states:
        if state.thread is not None:
            state.thread.join(timeout=max(0.0, deadline - time.monotonic()))


def _self_test() -> int:
    """Track a drawn square sliding across noise, with nothing but the bundle."""
    import cv2
    import numpy as np

    from point_tracker_addon import tracker

    rng = np.random.default_rng(1)
    background = rng.integers(0, 60, (240, 320), dtype=np.uint8)
    pattern = rng.integers(0, 256, (60, 60), dtype=np.uint8)
    pattern = cv2.GaussianBlur(pattern, (3, 3), 0)

    def frame_at(n):
        frame = background.copy()
        frame[90:150, 40 + 4 * n:100 + 4 * n] = pattern
        return frame

    samples = tracker.track(frame_at, 0, 30, 0, [40, 90, 60, 60])
    last = samples[-1]
    ok = abs(last.x - (70 + 4 * 29)) < 1.0 and abs(last.y - 120) < 1.0 and all(s.confidence > 0 for s in samples)
    report = {'ok': bool(ok), 'version': ADDON_VERSION, 'opencv': cv2.__version__, 'numpy': np.__version__,
              'last': [round(last.x, 2), round(last.y, 2)], 'expected': [186, 120]}
    sys.__stdout__.write(json.dumps(report) + '\n')
    sys.__stdout__.flush()
    return 0 if ok else 1


def main() -> int:
    if '--version' in sys.argv[1:]:
        print(f'point-tracker-addon {ADDON_VERSION}')
        return 0
    logging.basicConfig(level=(os.environ.get('POINT_TRACKER_LOG_LEVEL') or 'INFO').upper(),
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s', stream=sys.stderr)
    if '--self-test' in sys.argv[1:]:
        return _self_test()
    _claim_protocol_stdio()
    log.info('point-tracker-addon %s on %s %s, python %s', ADDON_VERSION, platform.system(),
             platform.machine(), platform.python_version())
    _emit(hello())
    rc = 1
    try:
        rc = _main_loop()
    except KeyboardInterrupt:
        rc = 130
    except Exception:  # noqa: BLE001
        log.exception('main loop crashed')
    finally:
        _stop_workers()
    return rc


if __name__ == '__main__':
    sys.exit(main())
