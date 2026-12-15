"""The surface tracker against clips whose answer is known.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later
"""

from __future__ import annotations

import numpy as np
import pytest

from conftest import SIGN, make_clip
from point_tracker_addon import tracker


def _box(quad):
    low, high = quad.min(axis=0), quad.max(axis=0)
    return [float(low[0]), float(low[1]), float(high[0] - low[0]), float(high[1] - low[1])]


def _errors(samples, corners):
    return np.array([np.linalg.norm([s.x - c.mean(axis=0)[0], s.y - c.mean(axis=0)[1]])
                     for s, c in zip(samples, corners)])


def test_follows_a_moving_sign(clip):
    frames, corners = clip
    samples = tracker.track(lambda n: frames[n], 0, len(frames), 0, _box(SIGN))
    assert [s.frame for s in samples] == list(range(len(frames)))
    errors = _errors(samples, corners)
    assert errors.mean() < 1.5 and errors.max() < 4, errors
    assert all(s.confidence > 0 for s in samples)
    # It grew by a quarter: so does the box.
    assert samples[-1].w > 1.15 * samples[0].w


def test_forward_and_back_from_the_middle(clip):
    frames, corners = clip
    middle = len(frames) // 2
    samples = tracker.track(lambda n: frames[n], 0, len(frames), middle, _box(corners[middle]))
    assert [s.frame for s in samples] == list(range(len(frames)))
    assert samples[middle].confidence == 1.0
    assert _errors(samples, corners).max() < 5


def test_lost_behind_a_pole_and_found_again():
    frames, corners = make_clip(count=60, pole=(25, 32))
    samples = tracker.track(lambda n: frames[n], 0, len(frames), 0, _box(SIGN))
    lost = [s.frame for s in samples if s.confidence == 0]
    assert lost and min(lost) >= 25 and max(lost) <= 33, lost
    after = _errors(samples[34:], corners[34:])
    assert after.max() < 5, after


def test_reports_as_it_goes(clip):
    frames, _ = clip
    told = []
    samples = tracker.track(lambda n: frames[n], 0, 40, 20, _box(SIGN), report=lambda s, done: told.append((len(s), done)))
    assert sum(count for count, _ in told) == len(samples) == 40
    assert told[-1][1] == 40 and [done for _, done in told] == sorted(done for _, done in told)


def test_cancel(clip):
    frames, _ = clip
    calls = []

    def cancelled():
        calls.append(1)
        return len(calls) > 5
    assert tracker.track(lambda n: frames[n], 0, len(frames), 0, _box(SIGN), cancelled=cancelled) is None


def test_a_flat_box_has_nothing_to_follow():
    flat = [np.full((120, 160), 90, np.uint8)] * 5
    with pytest.raises(tracker.NoDetail):
        tracker.track(lambda n: flat[n], 0, 5, 0, [40, 40, 50, 40])


def test_reader(tmp_path, clip):
    from conftest import write_gray
    frames, _ = clip
    path = write_gray(tmp_path / 'f.gray', frames[:3])
    frame_at = tracker.reader(path, frames[0].shape[1], frames[0].shape[0], 3)
    assert np.array_equal(frame_at(2), frames[2])
