#!/usr/bin/env python3
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Generate the app icon: a sepia paper map with contour lines.

The script builds a synthetic height field with numpy, traces its contour
lines with the app's own :func:`mapground.contours.generate_contours` and
writes the paths into a small SVG. There is no network, no clock and the seed
is fixed, so every run writes the same file: this script is the source of
`data/icons/hicolor/scalable/apps/io.github.Githopp.Mapground.svg`.

Run it from the project root::

    nix develop -c python tools/make_icon.py
"""

import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from mapground.contours import generate_contours  # noqa: E402

#: The canvas, in pixels.
SIZE = 128

#: The face of the rounded square: 4 px of a darker front profile shows below it.
FACE_X = 12
FACE_Y = 12
FACE_W = 104
FACE_H = 100
CORNER = 16

#: The map paper, the front profile and the ends of the contour color ramp.
PAPER = '#e6d7b9'
PROFILE = '#c4ad85'
LOW_LINE = '#b39069'
HIGH_LINE = '#5a3a1f'

#: Line widths and the arms of the peak cross, in pixels.
LINE_WIDTH = 2.0
INDEX_WIDTH = 3.0
CROSS_ARM = 4.0

#: The height grid, a base elevation, the seed, the contour line count.
GRID = 200
BASE = 30.0
SEED = 20260214
LINE_COUNT = 10
SMOOTHING = 0.45

#: Skip a line shorter than this many pixels: a dot is not a contour.
MIN_LINE = 6.0

#: A point closer than this many pixels to its neighbors' chord is dropped.
POINT_TOLERANCE = 0.05

SVG_PATH = (
    ROOT
    / 'data'
    / 'icons'
    / 'hicolor'
    / 'scalable'
    / 'apps'
    / 'io.github.Githopp.Mapground.svg'
)


def _cone(u, v, cx, cy, rx, ry, angle=0.0, power=1.0):
    """A hill whose height falls to zero at the edge of a tilted ellipse.

    A power of one is a straight cone: its contour lines are evenly spaced,
    which is the look of a generalized topographic map. A higher power
    softens the toe, so a small side hill joins the main slope without a
    crease for the contour lines to kink on. `angle` turns the ellipse, in
    degrees, so the hill is a ridge and not a target.
    """
    turn = np.deg2rad(angle)
    dx = u - cx
    dy = v - cy
    east = dx * np.cos(turn) + dy * np.sin(turn)
    south = dy * np.cos(turn) - dx * np.sin(turn)
    q = np.hypot(east / rx, south / ry)
    return np.clip(1.0 - q, 0.0, None) ** power


def _blur(field, passes: int = 3):
    """A small separable blur with the kernel 1 2 1, edges repeated."""
    out = np.array(field, dtype=float, copy=True)
    for _ in range(passes):
        rows = np.pad(out, ((1, 1), (0, 0)), mode='edge')
        out = 0.25 * rows[:-2, :] + 0.5 * rows[1:-1, :] + 0.25 * rows[2:, :]
        cols = np.pad(out, ((0, 0), (1, 1)), mode='edge')
        out = 0.25 * cols[:, :-2] + 0.5 * cols[:, 1:-1] + 0.25 * cols[:, 2:]
    return out


def _noise(rng, cells: int) -> np.ndarray:
    """A smooth random field in about -1..1, from a coarse grid of corners.

    `cells` is the number of waves across the grid, so a small number gives
    the low frequency that bends a contour without wiggling it. The corners
    are joined with a smoothstep rather than a straight line, so the field has
    no kinks for a contour line to follow.
    """
    corners = rng.normal(size=(cells + 1, cells + 1))
    t = np.linspace(0.0, cells, GRID)
    first = np.clip(np.floor(t).astype(int), 0, cells - 1)
    part = t - first
    part = part * part * (3.0 - 2.0 * part)
    wide = corners[:, first] * (1.0 - part) + corners[:, first + 1] * part
    field = wide[first, :] * (1.0 - part)[:, None] + wide[first + 1, :] * part[:, None]
    field = _blur(field, passes=3)
    return field / max(np.abs(field).max(), 1e-9)


def build_dem() -> np.ndarray:
    """The synthetic height field in meters: one main hill and two small ones.

    The summit sits near the right edge of the face, so its rings are cut by
    the edge and the outer lines sweep across the face as arcs that bulge to
    the left, like the mountain on the right of the reference banner. The
    texture fades out at the toe of the hill and at its top, so the outermost
    lines stay even and the summit ring stays round; only the long middle
    slope carries the gentle irregularity of a real map.
    """
    rng = np.random.default_rng(SEED)
    t = np.linspace(0.0, 1.0, GRID)
    u = t[None, :]
    v = t[:, None]

    main = 1150.0 * _cone(u, v, 0.90, 0.46, 0.81, 0.62, angle=-10.0)
    upper = 320.0 * _cone(u, v, 1.00, 0.05, 0.38, 0.30, power=2.0)
    lower = 240.0 * _cone(u, v, 1.02, 0.98, 0.34, 0.28, power=2.0)
    hill = main / 1150.0
    # Loudest on the middle slope: an even outer line, a round summit ring.
    texture = (30.0 * _noise(rng, 3) + 8.0 * _noise(rng, 6)) * (4.0 * hill * (1.0 - hill))
    # A base above the noise keeps a "0 m" contour out of the flat lowland,
    # where it would only make a few stray fragments near the edge.
    return BASE + main + upper + lower + texture


def _number(value: float) -> str:
    """A coordinate with at most two decimals and no trailing zeros."""
    text = f'{round(float(value), 2) + 0.0:.2f}'.rstrip('0').rstrip('.')
    return text if text not in ('', '-') else '0'


def _mix(low: str, high: str, t: float) -> str:
    """The color `t` of the way from `low` to `high`, both as `#rrggbb`."""
    start = [int(low[index:index + 2], 16) for index in (1, 3, 5)]
    end = [int(high[index:index + 2], 16) for index in (1, 3, 5)]
    step = min(1.0, max(0.0, float(t)))
    return '#' + ''.join(
        f'{round(one + (other - one) * step):02x}'
        for one, other in zip(start, end)
    )


def _simplify(points, tolerance: float) -> list[tuple[float, float]]:
    """Drop the points that stay within `tolerance` pixels of their neighbours.

    Douglas and Peucker: the chord of a run of points wins when every point
    of the run is closer to it than the tolerance. The long straight stretch
    of an arc keeps two points, a bend keeps as many as it needs.
    """
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        start = np.array(points[first], dtype=float)
        chord = np.array(points[last], dtype=float) - start
        span = float(np.hypot(chord[0], chord[1]))
        offset = np.array(points[first + 1:last], dtype=float) - start
        if span < 1e-9:
            distance = np.hypot(offset[:, 0], offset[:, 1])
        else:
            # Twice the area of the triangle, over its base: the height.
            distance = np.abs(chord[0] * offset[:, 1] - chord[1] * offset[:, 0]) / span
        worst = int(np.argmax(distance))
        if distance[worst] > tolerance:
            middle = first + 1 + worst
            keep[middle] = True
            stack.append((first, middle))
            stack.append((middle, last))
    return [point for point, kept in zip(points, keep) if kept]


def _icon_points(points, closed: bool) -> list[tuple[float, float]]:
    """The normalized points in icon pixels, simplified for a small file."""
    scaled = [
        (FACE_X + float(x) * FACE_W, FACE_Y + float(y) * FACE_H)
        for x, y in np.asarray(points, dtype=float)
    ]
    if closed:
        scaled.append(scaled[0])
    kept = _simplify(scaled, POINT_TOLERANCE)
    return kept[:-1] if closed else kept


def _length(points: list[tuple[float, float]], closed: bool) -> float:
    """The length of a polyline in pixels, including the closing edge."""
    total = sum(
        float(np.hypot(second[0] - first[0], second[1] - first[1]))
        for first, second in zip(points, points[1:])
    )
    if closed and len(points) > 2:
        first, last = points[0], points[-1]
        total += float(np.hypot(first[0] - last[0], first[1] - last[1]))
    return total


def _path_data(points: list[tuple[float, float]], closed: bool) -> str:
    """`M x y L x y ...` for a polyline, with `Z` when the line is a ring."""
    parts = [f'M {_number(points[0][0])} {_number(points[0][1])}']
    parts.extend(f'L {_number(x)} {_number(y)}' for x, y in points[1:])
    if closed:
        parts.append('Z')
    return ' '.join(parts)


def _cross(cx: float, cy: float) -> str:
    """The two strokes of the peak cross."""
    left, right = cx - CROSS_ARM, cx + CROSS_ARM
    top, bottom = cy - CROSS_ARM, cy + CROSS_ARM
    return (
        f'M {_number(cx)} {_number(top)} L {_number(cx)} {_number(bottom)} '
        f'M {_number(left)} {_number(cy)} L {_number(right)} {_number(cy)}'
    )


def build_svg() -> str:
    """The whole SVG document as text."""
    grid = build_dem()
    contours = generate_contours(
        grid,
        line_count=LINE_COUNT,
        smoothing=SMOOTHING,
        chaikin_iterations=2,
        min_length=0.02,
    )

    paths: list[str] = []
    has_index = any(line.is_index for line in contours.lines)
    for order, line in enumerate(contours.lines):
        points = _icon_points(line.points, line.closed)
        if len(points) < 2 or _length(points, line.closed) < MIN_LINE:
            continue
        index = line.is_index if has_index else order % 5 == 4
        width = INDEX_WIDTH if index else LINE_WIDTH
        paths.append(
            f'    <path d="{_path_data(points, line.closed)}" '
            f'stroke="{_mix(LOW_LINE, HIGH_LINE, line.t)}" '
            f'stroke-width="{_number(width)}" />'
        )

    peak = contours.peaks[0] if contours.peaks else None
    if peak is not None:
        cross = _cross(FACE_X + peak.x * FACE_W, FACE_Y + peak.y * FACE_H)
    else:
        row, col = np.unravel_index(int(np.argmax(grid)), grid.shape)
        cross = _cross(
            FACE_X + col / (grid.shape[1] - 1) * FACE_W,
            FACE_Y + row / (grid.shape[0] - 1) * FACE_H,
        )

    face = (
        f'<rect x="{FACE_X}" y="{FACE_Y}" width="{FACE_W}" height="{FACE_H}" '
        f'rx="{CORNER}" ry="{CORNER}"'
    )
    profile = (
        f'<rect x="{FACE_X}" y="{FACE_Y}" width="{FACE_W}" height="{FACE_H + 4}" '
        f'rx="{CORNER}" ry="{CORNER}" fill="{PROFILE}" />'
    )

    body = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIZE}" height="{SIZE}" '
        f'viewBox="0 0 {SIZE} {SIZE}">',
        '  <defs>',
        '    <clipPath id="face">',
        f'      {face} />',
        '    </clipPath>',
        '  </defs>',
        f'  {profile}',
        f'  {face} fill="{PAPER}" />',
        '  <g clip-path="url(#face)" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round">',
        *paths,
        '  </g>',
        f'  <path d="{cross}" fill="none" stroke="{HIGH_LINE}" '
        f'stroke-width="{_number(LINE_WIDTH)}" stroke-linecap="round" />',
        '</svg>',
        '',
    ]
    return '\n'.join(body)


def main() -> None:
    """Write the generated document to the icon path."""
    SVG_PATH.parent.mkdir(parents=True, exist_ok=True)
    SVG_PATH.write_text(build_svg(), encoding='utf-8')
    print(f'wrote {SVG_PATH.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
