# Point tracker for Subtitld

A [Subtitld](https://subtitld.org) add-on that makes a subtitle follow
something in the picture. Pick **Track motion…** on a subtitle, draw a box on
the preview around a sign, a screen, a logo or a page, and the tracker follows
it through the subtitle's frames. Subtitld then keys the subtitle's margins so
it moves with the thing, and lets you choose which way it follows, how
smoothly, and how many keys it makes.

It follows **flat, rigid things**. A face, a person or anything that bends
changes shape in ways it cannot follow, and the box drifts.

- Runs on the CPU, with OpenCV: about 5 ms a frame at 1080p on a desktop
  processor, so a subtitle tracks in a fraction of its own length.
- No model, nothing downloaded, nothing leaves the computer.
- Linux, macOS, Windows and Haiku. On Haiku it runs on HaikuPorts' Python
  and numpy, with its own OpenCV built there with the tracker's modules
  (`tools/build_opencv_haiku.sh`, `tools/build_haiku.py`), as HaikuPorts'
  OpenCV packages lack optical flow, homography and ORB.

## How it works

Corners are found inside the box on the frame you drew it on, and followed
from frame to frame with pyramidal Lucas-Kanade optical flow, forwards to the
subtitle's end and backwards to its start. A point is kept only when following
it back lands where it started. The points that still agree give a homography
(RANSAC) from the first frame to the current one, and the box carried by it is
where the thing is now.

When too few points agree, or the box folds over or leaves the picture, the
frame counts as lost: Subtitld bridges a short gap and holds the subtitle
still over a long one. While lost, the tracker looks for the thing again on
every frame by matching ORB features against the first frame, and carries on
from where it finds it, so it survives a pole or a passer-by crossing it.

Tracking stops at shot changes Subtitld has found.

## Protocol

It serves `video.track` with one tracker, `surface`, which reads raw grey
frames (`"frames": "gray"` in the manifest). Subtitld writes the subtitle's
frames, scaled down to at most 1280 × 1280, and sends:

    {tracker, frames_path, frames_format: "gray", frames_size: [w, h],
     frames_rect: [x, y, w, h], start_frame, end_frame, reference_frame, fps,
     width, height, box: [x, y, w, h], options}

`box` is the box drawn on `reference_frame`, in fractions of the picture. The
add-on answers with partials and progress as it goes, then a result:
`{samples: [[frame, cx, cy, w, h, confidence], …]}`, the centre and size in
fractions of the picture, the confidence 0 where it was lost.

## Building

    pip install -c constraints.txt -e '.[dev]'
    pytest

The release archives are frozen with PyInstaller, with an OpenCV built from
source with only the modules used (`tools/build_opencv.sh`): 

    tools/build_linux.sh   # Linux, in an AlmaLinux 8 container (glibc 2.28)

macOS and Windows build in `.github/workflows/release.yml`.

## Licence

GPL-3.0-or-later. Each archive carries `THIRD_PARTY_LICENSES/` with the
licence of everything frozen into it (OpenCV and numpy are BSD/Apache-2.0,
CPython PSF). The add-on's complete source is attached to each release.
