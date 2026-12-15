"""The point tracker: a flat, rigid thing followed through the frames.

Copyright (C) 2026 Subtitld contributors
SPDX-License-Identifier: GPL-3.0-or-later

What it does
------------
Corners (Shi-Tomasi) are found inside the box on the reference frame and
followed frame to frame with pyramidal Lucas-Kanade optical flow. A point is
kept only when following it back lands where it started (the
forward-backward check). From the points still kept, a RANSAC homography
maps the reference frame onto the current one; the box warped by it is
where the thing is now: its centre is the sample, the warped box's bounds
its size. When the points thin out, new ones are found inside the warped
box and carried on.

A frame is lost when too few points agree (under MIN_INLIERS), or the warped
box folds over, grows or shrinks out of all proportion, or leaves the
picture. While lost, it looks for the thing again on every frame by matching
ORB features against the reference frame, and carries on from where it
finds it.

It suits flat, rigid things: a sign, a screen, a logo, a page. A face, a
person or a soft patch bends in ways a homography cannot follow, and the
box drifts or balloons.

Benchmarks (MOTION_TRACKING_PLAN.md): 4-6 ms a frame at 1080p on a desktop
CPU, 3.6 px mean corner error on a synthetic sign, never lost behind a pole.
"""

from __future__ import annotations

from typing import Callable, NamedTuple

import cv2
import numpy as np

MAX_CORNERS = 400
QUALITY = 0.01
MIN_DISTANCE = 7
REFILL_BELOW = 120         # find new points when fewer than this are kept
MIN_POINTS = 8             # fewer to follow and the frame is lost
MIN_INLIERS = 12           # fewer that agree on the homography and it is lost
FB_ERROR = 1.0             # pixels a point may land off where it started, followed back
RANSAC_PIXELS = 3.0
ORB_FEATURES = 1500
ORB_MATCHES = 15           # matches that must agree to find it again
LK = dict(winSize=(21, 21), maxLevel=4, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))


class NoDetail(ValueError):
    """The box holds too little detail (texture, corners) to follow."""


class Sample(NamedTuple):
    frame: int
    x: float            # centre, pixels of the frames read
    y: float
    w: float            # the warped box's bounds
    h: float
    confidence: float   # 0 when lost


def box_quad(box):
    """The four corners of [x, y, w, h], clockwise from the top left."""
    x, y, w, h = box
    return np.float32([[x, y], [x + w, y], [x + w, y + h], [x, y + h]])


def _area(quad):
    return float(abs(cv2.contourArea(quad.astype(np.float32))))


class Surface:
    """Following the box `box` ([x, y, w, h] pixels) of the grey frame
    `reference` from frame to frame, one direction at a time."""

    def __init__(self, reference, box):
        self.reference = reference
        self.quad = box_quad(box)
        self.mask = np.zeros_like(reference)
        cv2.fillConvexPoly(self.mask, self.quad.astype(np.int32), 255)
        self.ref_points = self._corners(reference, self.quad)
        if len(self.ref_points) < MIN_POINTS:
            raise NoDetail(f'only {len(self.ref_points)} points to follow in the box')
        self.points = self.ref_points.copy()
        self.homography = np.eye(3, dtype=np.float64)
        self.previous = reference
        self.lost = False
        self.ref_area = _area(self.quad)
        height, width = reference.shape[:2]
        self.picture = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
        self.orb = None

    @staticmethod
    def _corners(gray, quad):
        mask = np.zeros_like(gray)
        cv2.fillConvexPoly(mask, quad.astype(np.int32), 255)
        found = cv2.goodFeaturesToTrack(gray, MAX_CORNERS, QUALITY, MIN_DISTANCE, mask=mask)
        return found.reshape(-1, 2).astype(np.float32) if found is not None else np.zeros((0, 2), np.float32)

    def warped(self):
        return cv2.perspectiveTransform(self.quad[None], self.homography)[0]

    def _plausible(self, homography):
        """Whether the box warped by `homography` is a box still: not folded,
        not grown or shrunk past all reason, and partly on the picture."""
        quad = cv2.perspectiveTransform(self.quad[None], homography)[0]
        if not np.all(np.isfinite(quad)) or not cv2.isContourConvex(quad.reshape(-1, 1, 2).astype(np.float32)):
            return False
        ratio = _area(quad) / max(self.ref_area, 1e-6)
        if not 0.05 < ratio < 20:
            return False
        overlap, _ = cv2.intersectConvexConvex(quad.astype(np.float32), self.picture)
        return overlap > 0.02 * self.ref_area

    def _follow(self, gray):
        if len(self.points) < MIN_POINTS:
            return 0.0
        moved, status, _ = cv2.calcOpticalFlowPyrLK(self.previous, gray, self.points, None, **LK)
        back, status_back, _ = cv2.calcOpticalFlowPyrLK(gray, self.previous, moved, None, **LK)
        error = np.linalg.norm(back - self.points, axis=1)
        good = (status.ravel() == 1) & (status_back.ravel() == 1) & (error < FB_ERROR)
        self.ref_points, self.points = self.ref_points[good], moved[good]
        if len(self.points) < MIN_POINTS:
            return 0.0
        homography, inliers = cv2.findHomography(self.ref_points, self.points, cv2.RANSAC, RANSAC_PIXELS)
        if homography is None or inliers is None or int(inliers.sum()) < MIN_INLIERS \
                or not self._plausible(homography):
            return 0.0
        inliers = inliers.ravel().astype(bool)
        confidence = float(inliers.sum()) / max(len(inliers), 1)
        self.ref_points, self.points = self.ref_points[inliers], self.points[inliers]
        self.homography = homography
        return max(confidence, 0.01)

    def _find_again(self, gray):
        """ORB matched against the reference: the homography where it is
        now, or None."""
        if self.orb is None:
            self.orb = cv2.ORB_create(ORB_FEATURES)
            self.ref_keys, self.ref_descriptors = self.orb.detectAndCompute(self.reference, self.mask)
        if self.ref_descriptors is None or len(self.ref_keys) < ORB_MATCHES:
            return None
        keys, descriptors = self.orb.detectAndCompute(gray, None)
        if descriptors is None or len(keys) < ORB_MATCHES:
            return None
        pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(self.ref_descriptors, descriptors, k=2)
        matches = [first for first, second in (pair for pair in pairs if len(pair) == 2)
                   if first.distance < 0.75 * second.distance]
        if len(matches) < ORB_MATCHES:
            return None
        source = np.float32([self.ref_keys[match.queryIdx].pt for match in matches])
        target = np.float32([keys[match.trainIdx].pt for match in matches])
        homography, inliers = cv2.findHomography(source, target, cv2.RANSAC, 4.0)
        if homography is None or inliers is None or int(inliers.sum()) < ORB_MATCHES \
                or not self._plausible(homography):
            return None
        return homography

    def update(self, gray):
        """The thing on the next frame `gray`: (warped box, confidence), the
        confidence 0 when lost (the box then where it was last found)."""
        confidence = self._follow(gray) if not self.lost else 0.0
        if confidence <= 0:
            found = self._find_again(gray)
            if found is not None:
                self.homography = found
                self.ref_points = self._corners(self.reference, self.quad)
                self.points = cv2.perspectiveTransform(self.ref_points[None], self.homography)[0] \
                    if len(self.ref_points) else self.ref_points
                confidence = 0.5
        self.lost = confidence <= 0
        quad = self.warped()
        if not self.lost and len(self.points) < REFILL_BELOW:
            fresh = self._corners(gray, quad)
            if len(fresh):
                back = cv2.perspectiveTransform(fresh[None], np.linalg.inv(self.homography))[0]
                self.ref_points = np.vstack([self.ref_points, back]).astype(np.float32)
                self.points = np.vstack([self.points, fresh]).astype(np.float32)
        self.previous = gray
        return quad, confidence


def _sample(frame, quad, confidence):
    centre = quad.mean(axis=0)
    low, high = quad.min(axis=0), quad.max(axis=0)
    return Sample(frame, float(centre[0]), float(centre[1]), float(high[0] - low[0]), float(high[1] - low[1]),
                  float(confidence))


def centre_of(homography, box):
    """The box's centre carried by `homography` (where its middle went)."""
    x, y, w, h = box
    point = cv2.perspectiveTransform(np.float32([[[x + w / 2, y + h / 2]]]), homography)[0][0]
    return float(point[0]), float(point[1])


def track(frame_at: Callable[[int], np.ndarray], first: int, end: int, reference: int, box,
          report: Callable[[list, int], None] = lambda samples, done: None,
          cancelled: Callable[[], bool] = lambda: False):
    """Follow `box` ([x, y, w, h], pixels of the frames) drawn on frame
    `reference` forward to `end` (not included) and back to `first`.
    `frame_at(n)` gives frame n's grey levels. `report(samples, done)` is
    told of the samples found as they come, and of how many frames are done.
    Returns every frame's Sample, in frame order. Raises NoDetail."""
    out = {}
    total = max(1, end - first)
    reference_gray = frame_at(reference)
    x, y, w, h = box
    out[reference] = Sample(reference, x + w / 2, y + h / 2, w, h, 1.0)
    pending = [out[reference]]
    done = 1
    for step, frames in ((1, range(reference + 1, end)), (-1, range(reference - 1, first - 1, -1))):
        surface = Surface(reference_gray, box)
        for frame in frames:
            if cancelled():
                return None
            quad, confidence = surface.update(frame_at(frame))
            cx, cy = centre_of(surface.homography, box)
            sample = _sample(frame, quad, confidence)._replace(x=cx, y=cy)
            out[frame] = sample
            pending.append(sample)
            done += 1
            if len(pending) >= 15:
                report(pending, done)
                pending = []
    if pending:
        report(pending, done)
    return [out[frame] for frame in sorted(out)]


def reader(path, width, height, count):
    """frame_at(n) for raw grey frames at `path` (n counted from 0)."""
    frames = np.memmap(path, dtype=np.uint8, mode='r', shape=(count, height, width))

    def frame_at(index):
        return np.ascontiguousarray(frames[index])
    return frame_at
