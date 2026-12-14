# contours.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Contour lines and peak markers from a height grid.

The input is a 2-D grid of heights in meters: row 0 is the north edge and
column 0 is the west edge. Every coordinate that leaves this module is
normalized to 0..1 with x = column / (ncols - 1) and y = row / (nrows - 1),
so y grows downward and the result scales to any canvas.

The pipeline of :func:`generate_contours` is: fill the holes, smooth the grid
(a lot: the reference image has generalized lines, not every bump), pick round
contour levels from the robust height range, trace the lines and round their
corners with Chaikin, then look for the summits that get a peak cross.
"""

import math
from dataclasses import dataclass

import contourpy
import numpy as np
from scipy import ndimage

#: Default number of contour lines over the height range.
DEFAULT_LINE_COUNT = 25

#: Default smoothing slider position, 0..1.
DEFAULT_SMOOTHING = 0.6

#: The round steps that a contour interval may take, times a power of ten.
_NICE_STEPS = (1.0, 2.0, 2.5, 5.0)

#: Every fifth line is an index contour (the thicker one).
_INDEX_EVERY = 5

#: Peaks closer than this (normalized) are the same summit.
_PEAK_MERGE_DISTANCE = 0.03


@dataclass
class ContourLine:
    """One contour line: a height, a color position and its points."""

    level: float
    t: float
    points: np.ndarray
    closed: bool
    is_index: bool


@dataclass
class Peak:
    """A summit, drawn as a cross."""

    x: float
    y: float
    elevation: float
    t: float


@dataclass
class ContourSet:
    """Everything the renderer needs: the lines, the peaks and the range."""

    lines: list[ContourLine]
    peaks: list[Peak]
    levels: np.ndarray
    interval: float
    zmin: float
    zmax: float


def fill_nan(dem) -> np.ndarray:
    """Replace NaN in a grid with the value of the nearest valid cell."""
    z = np.array(dem, dtype=float, copy=True)
    holes = np.isnan(z)
    if not holes.any():
        return z
    if holes.all():
        return np.zeros_like(z)
    indices = ndimage.distance_transform_edt(
        holes, return_distances=False, return_indices=True
    )
    return z[tuple(indices)]


def smooth_dem(dem, smoothing: float) -> np.ndarray:
    """Blur a grid; `smoothing` 0..1, where 1 is a very coarse picture.

    The gaussian sigma is a fraction of the grid size, so the same slider
    position gives the same amount of generalization at any tile resolution.
    """
    z = np.array(dem, dtype=float, copy=True)
    if z.ndim != 2 or z.size == 0:
        return z
    sigma = max(0.0, float(smoothing)) * 0.025 * max(z.shape)
    if sigma <= 0.0:
        return z
    return ndimage.gaussian_filter(z, sigma=sigma, mode='nearest')


def nice_interval(span: float, count: int) -> float:
    """A round contour interval for `count` lines over `span` meters.

    The candidates are 1, 2, 2.5 and 5 times a power of ten; the one closest
    to span / count wins. A span of zero or less gives 1.0.
    """
    if not math.isfinite(span) or span <= 0.0:
        return 1.0
    count = max(1, int(count))
    target = span / count
    if not math.isfinite(target) or target <= 0.0:
        return 1.0
    exponent = math.floor(math.log10(target))
    best_distance = math.inf
    best_step = 1.0
    for k in (exponent, exponent + 1):
        for factor in _NICE_STEPS:
            step = factor * 10.0 ** k
            distance = abs(step - target)
            if distance < best_distance or (
                distance == best_distance and step > best_step
            ):
                best_distance = distance
                best_step = step
    return float(best_step)

def auto_levels(zmin: float, zmax: float, count: int) -> tuple[np.ndarray, float]:
    """The contour levels (multiples of the interval) strictly inside the range.

    Returns the levels and the interval that was used for them.
    """
    interval = nice_interval(float(zmax) - float(zmin), count)
    if not math.isfinite(float(zmin)) or not math.isfinite(float(zmax)):
        return np.zeros(0), interval
    if float(zmax) <= float(zmin):
        return np.zeros(0), interval
    # A hair of slack so that a level that happens to sit on the edge of the
    # range falls outside, as "strictly inside" says.
    slack = 1e-9
    first = math.floor(float(zmin) / interval + slack) + 1
    last = math.ceil(float(zmax) / interval - slack) - 1
    if last < first:
        return np.zeros(0), interval
    numbers = np.arange(first, last + 1, dtype=float)
    return numbers * interval, interval


def chaikin(points: np.ndarray, closed: bool, iterations: int = 2) -> np.ndarray:
    """Round the corners of a line by cutting them off.

    Each pass replaces every corner with two points at a quarter and three
    quarters of its edges, so the point count roughly doubles. A closed line
    stays closed and keeps its orientation; an open line keeps both ends.
    """
    out = np.array(points, dtype=float, copy=True)
    if out.ndim != 2 or out.shape[0] < 3 or out.shape[1] != 2:
        return out
    for _ in range(max(0, int(iterations))):
        if closed:
            following = np.roll(out, -1, axis=0)
            first = 0.75 * out + 0.25 * following
            second = 0.25 * out + 0.75 * following
            cut = np.empty((2 * out.shape[0], 2), dtype=float)
            cut[0::2] = first
            cut[1::2] = second
        else:
            first = 0.75 * out[:-1] + 0.25 * out[1:]
            second = 0.25 * out[:-1] + 0.75 * out[1:]
            cut = np.empty((2 * (out.shape[0] - 1) + 2, 2), dtype=float)
            cut[1:-1:2] = first
            cut[2:-1:2] = second
            cut[0] = out[0]
            cut[-1] = out[-1]
        out = cut
    return out


def find_peaks(
    z: np.ndarray,
    lines: list[ContourLine],
    interval: float,
    zmin: float,
    zmax: float,
    max_peaks: int = 12,
) -> list[Peak]:
    """The summits of a smoothed grid, highest first, at most `max_peaks`.

    A summit is a local maximum of the grid that stands at least one contour
    interval above the lowest cell of its neighborhood and that lies inside a
    closed contour line of the highest level below its height. A 5 % border is
    skipped, and two summits closer than 0.03 are one summit: the higher wins.

    The neighborhood of the prominence test is the eighth of the grid rather
    than the 5 % of the local maximum window: a dozen cells of a smoothed grid
    hold noise, not a contour interval, so a broad hill would lose its cross.
    """
    grid = np.asarray(z, dtype=float)
    if grid.ndim != 2 or max_peaks <= 0 or not np.isfinite(grid).all():
        return []
    nrows, ncols = grid.shape
    if nrows < 3 or ncols < 3:
        return []

    size = max(3, max(grid.shape) // 20)
    neighborhood = max(size, min(grid.shape) // 8)
    highest = ndimage.maximum_filter(grid, size=size)
    lowest = ndimage.minimum_filter(grid, size=neighborhood)
    candidates = (grid == highest) & (grid - lowest >= interval)

    rows, cols = np.nonzero(candidates)
    if rows.size == 0:
        return []
    x = cols / (ncols - 1)
    y = rows / (nrows - 1)
    elevation = grid[rows, cols]

    # A cross in the margin would be cut by the wallpaper edge.
    inside_frame = (x > 0.05) & (x < 0.95) & (y > 0.05) & (y < 0.95)
    x = x[inside_frame]
    y = y[inside_frame]
    elevation = elevation[inside_frame]
    if x.size == 0:
        return []

    rings: dict[float, list[np.ndarray]] = {}
    for line in lines:
        if line.closed and len(line.points) >= 3:
            rings.setdefault(line.level, []).append(line.points)
    ring_levels = sorted(rings, reverse=True)

    zspan = float(zmax) - float(zmin)
    peaks: list[Peak] = []
    for index in np.argsort(-elevation):
        # The topmost closed level below the summit has to surround it.
        level = next((level for level in ring_levels if level < elevation[index]), None)
        if level is None:
            continue
        if not any(
            _inside_polygon(x[index], y[index], ring) for ring in rings[level]
        ):
            continue
        if any(
            math.hypot(peak.x - x[index], peak.y - y[index]) < _PEAK_MERGE_DISTANCE
            for peak in peaks
        ):
            continue
        t = (elevation[index] - zmin) / zspan if zspan > 0.0 else 0.0
        peaks.append(
            Peak(
                x=float(x[index]),
                y=float(y[index]),
                elevation=float(elevation[index]),
                t=float(np.clip(t, 0.0, 1.0)),
            )
        )
        if len(peaks) >= max_peaks:
            break
    return peaks


def generate_contours(
    dem,
    line_count: int = DEFAULT_LINE_COUNT,
    smoothing: float = DEFAULT_SMOOTHING,
    chaikin_iterations: int = 2,
    min_length: float = 0.01,
) -> ContourSet:
    """Trace the contour lines and find the peaks of a height grid.

    A grid without relief (or a tiny one) gives an empty result instead of an
    exception, so a placeholder picture can be drawn while the tiles load.
    """
    grid = np.asarray(dem, dtype=float)
    if grid.ndim != 2 or min(grid.shape) < 2:
        return _empty_set()

    filled = fill_nan(grid)
    smoothed = smooth_dem(filled, smoothing)
    lowest, highest = np.percentile(smoothed, [1.0, 99.5])
    zmin = float(lowest)
    zmax = float(highest)
    if zmax - zmin < 1e-6:
        return _empty_set(zmin, zmax)

    levels, interval = auto_levels(zmin, zmax, line_count)
    if levels.size == 0:
        return _empty_set(zmin, zmax, interval)

    nrows, ncols = smoothed.shape
    scale = np.array([ncols - 1, nrows - 1], dtype=float)
    zspan = zmax - zmin
    generator = contourpy.contour_generator(
        z=smoothed, line_type=contourpy.LineType.Separate
    )

    lines: list[ContourLine] = []
    for level in levels:
        for segment in generator.lines(float(level)):
            pixel_points = np.asarray(segment, dtype=float)
            if pixel_points.shape[0] < 2:
                continue
            closed = bool(
                pixel_points.shape[0] > 3
                and np.allclose(pixel_points[0], pixel_points[-1], rtol=0.0, atol=1e-9)
            )
            if closed:
                pixel_points = pixel_points[:-1]
            # Clipped: contourpy can overshoot the last cell by an ulp, and a
            # point at 1.0000000000000002 lands outside the wallpaper.
            points = np.clip(
                chaikin(pixel_points / scale, closed=closed, iterations=chaikin_iterations),
                0.0,
                1.0,
            )
            if _line_length(points, closed) < min_length:
                continue
            lines.append(
                ContourLine(
                    level=float(level),
                    t=float(np.clip((float(level) - zmin) / zspan, 0.0, 1.0)),
                    points=points,
                    closed=closed,
                    is_index=_is_index(float(level), interval),
                )
            )

    peaks = find_peaks(smoothed, lines, interval, zmin, zmax)
    return ContourSet(
        lines=lines,
        peaks=peaks,
        levels=levels,
        interval=interval,
        zmin=zmin,
        zmax=zmax,
    )


def _empty_set(zmin: float = 0.0, zmax: float = 0.0, interval: float = 1.0) -> ContourSet:
    """An empty result, for a grid without relief."""
    return ContourSet(
        lines=[],
        peaks=[],
        levels=np.zeros(0),
        interval=float(interval),
        zmin=float(zmin),
        zmax=float(zmax),
    )


def _is_index(level: float, interval: float) -> bool:
    """Whether a level is an index contour, a multiple of five intervals."""
    if interval <= 0.0:
        return False
    return int(round(level / interval)) % _INDEX_EVERY == 0


def _line_length(points: np.ndarray, closed: bool) -> float:
    """Length of a line in normalized units, including the closing edge."""
    if points.shape[0] < 2:
        return 0.0
    steps = np.diff(points, axis=0)
    total = float(np.hypot(steps[:, 0], steps[:, 1]).sum())
    if closed:
        total += float(math.hypot(*(points[-1] - points[0])))
    return total


def _inside_polygon(x: float, y: float, polygon: np.ndarray) -> bool:
    """Point-in-polygon by ray casting: count the edges a ray to the east cuts.

    The ray is horizontal and goes right; an odd count means inside. A vertex
    counts for the edge above it only, so a summit on a vertex is not counted
    twice.
    """
    x1 = polygon[:, 0]
    y1 = polygon[:, 1]
    x2 = np.roll(x1, -1)
    y2 = np.roll(y1, -1)
    crosses = (y1 > y) != (y2 > y)
    if not crosses.any():
        return False
    with np.errstate(divide='ignore', invalid='ignore'):
        hit = x1 + (y - y1) * (x2 - x1) / np.where(crosses, y2 - y1, 1.0)
    return bool(np.count_nonzero(crosses & (x < hit)) % 2)
