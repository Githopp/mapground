# test_contours.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the contour module, on synthetic height grids.

The grids are made with np.meshgrid on a normalized 0..1 axis, so the numbers
in the checks are the coordinates that the module hands out. A gaussian hill
stands for a mountain, a plane for a slope, and a constant grid for sea.
"""

import math

import numpy as np
import pytest

from mapground.contours import (
    DEFAULT_SMOOTHING,
    auto_levels,
    chaikin,
    fill_nan,
    find_peaks,
    generate_contours,
    nice_interval,
    smooth_dem,
)

SIZE = 256


def grid(size=SIZE):
    """Coordinates of every cell: x is the column, y is the row, both 0..1."""
    axis = np.linspace(0.0, 1.0, size)
    return np.meshgrid(axis, axis)


def hill(size=SIZE, cx=0.5, cy=0.5, height=1000.0, sigma=0.18):
    """A gaussian hill of `height` meters; `sigma` is in normalized units."""
    x, y = grid(size)
    return height * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2.0 * sigma**2))


def test_fill_nan_takes_the_nearest_valid_value():
    dem = np.full((5, 5), np.nan)
    dem[0, 0] = 1.0
    dem[4, 4] = 9.0
    filled = fill_nan(dem)
    assert np.isfinite(filled).all()
    assert filled[0, 0] == 1.0
    assert filled[4, 4] == 9.0
    # The hole next to a known cell takes that cell, the far one takes the other.
    assert filled[0, 1] == 1.0
    assert filled[1, 1] == 1.0
    assert filled[3, 3] == 9.0
    assert filled[4, 2] == 9.0


def test_fill_nan_of_a_grid_of_holes_gives_zeros():
    assert np.array_equal(fill_nan(np.full((4, 6), np.nan)), np.zeros((4, 6)))


def test_fill_nan_keeps_a_complete_grid_as_it_is():
    dem = hill()
    assert np.array_equal(fill_nan(dem), dem)


def test_smooth_dem_does_nothing_at_zero():
    dem = hill()
    assert np.array_equal(smooth_dem(dem, 0.0), dem)


def test_smooth_dem_flattens_the_grid():
    dem = hill()
    gentle = smooth_dem(dem, 0.3)
    coarse = smooth_dem(dem, 1.0)
    assert gentle.shape == dem.shape
    assert smooth_dem(dem, 0.0).max() > gentle.max() > coarse.max()


def test_smooth_dem_sigma_is_a_fraction_of_the_grid():
    """A single bump spreads as a gaussian of sigma = 0.025 * max(shape) px."""
    size = 201
    spike = np.zeros((size, size))
    spike[100, 100] = 1.0
    sigma = 0.025 * size

    blurred = smooth_dem(spike, 1.0)
    centre = blurred[100, 100]
    assert centre == pytest.approx(1.0 / (2.0 * math.pi * sigma**2), rel=0.02)
    # One sigma away the gaussian has dropped to exp(-1/2) of the centre.
    assert blurred[105, 100] == pytest.approx(
        centre * math.exp(-0.5 * (5.0 / sigma) ** 2), rel=0.02
    )
    # Half the slider gives half the sigma, so a much sharper bump.
    assert smooth_dem(spike, 0.5)[105, 100] < blurred[105, 100]


def test_nice_interval_is_the_nearest_round_step():
    """Rule: the candidates are 1, 2, 2.5 and 5 times a power of ten, and the
    one with the smallest absolute distance to span / count wins."""
    assert nice_interval(1000.0, 10) == 100.0  # target 100: exact hit
    assert nice_interval(230.0, 10) == 25.0  # target 23: |25 - 23| = 2 beats |20 - 23| = 3
    # Target 3.7: the distances are 2.7 to 1, 1.7 to 2, 1.2 to 2.5 and 1.3 to
    # 5, so the rule gives 2.5, not 5. Any other step needs a different ladder
    # (1, 2, 5 would give 5, but 2.5 is in the ladder the module documents).
    assert nice_interval(37.0, 10) == 2.5
    assert nice_interval(0.9, 3) == pytest.approx(0.25)  # target 0.3
    assert nice_interval(0.0, 10) == 1.0
    assert nice_interval(-5.0, 10) == 1.0
    assert nice_interval(100.0, 0) == 100.0  # a count below one is one line


def test_auto_levels_are_multiples_inside_the_range():
    levels, interval = auto_levels(100.0, 1000.0, 10)
    assert interval == 100.0
    assert levels.tolist() == [200.0, 300.0, 400.0, 500.0, 600.0, 700.0, 800.0, 900.0]
    assert np.allclose(np.mod(levels, interval), 0.0)


def test_auto_levels_works_below_sea_level():
    levels, interval = auto_levels(-120.0, 340.0, 10)
    assert interval == 50.0
    assert levels[0] > -120.0
    assert levels[-1] < 340.0
    assert np.allclose(np.diff(levels), interval)


def test_auto_levels_of_a_flat_range_is_empty():
    levels, interval = auto_levels(500.0, 500.0, 25)
    assert levels.size == 0
    assert interval == 1.0


def test_chaikin_keeps_the_ends_of_an_open_line():
    line = np.array([[0.0, 0.0], [0.5, 1.0], [1.0, 0.0]])
    once = chaikin(line, closed=False, iterations=1)
    assert np.array_equal(once[0], line[0])
    assert np.array_equal(once[-1], line[-1])
    assert once.shape == (2 * line.shape[0], 2)
    assert np.allclose(once[1], 0.75 * line[0] + 0.25 * line[1])
    assert np.allclose(once[2], 0.25 * line[0] + 0.75 * line[1])
    twice = chaikin(line, closed=False, iterations=2)
    assert twice.shape == (4 * line.shape[0], 2)
    assert np.array_equal(twice[0], line[0])
    assert np.array_equal(twice[-1], line[-1])


def test_chaikin_rounds_a_closed_ring():
    ring = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])
    out = chaikin(ring, closed=True, iterations=2)
    assert out.shape == (4 * ring.shape[0], 2)
    # Corner cutting stays inside the square and never keeps a sharp corner.
    assert (out >= 0.0).all() and (out <= 1.0).all()
    assert not any(np.allclose(point, corner) for point in out for corner in ring)
    assert np.array_equal(chaikin(ring, closed=True, iterations=0), ring)


def test_chaikin_of_two_points_is_not_touched():
    line = np.array([[0.0, 0.0], [1.0, 1.0]])
    assert np.array_equal(chaikin(line, closed=False), line)


def test_one_hill_gives_closed_rings_around_the_centre():
    contours = generate_contours(hill())
    assert contours.lines
    assert contours.levels.size == len({line.level for line in contours.lines})
    assert all(line.closed for line in contours.lines)
    for line in contours.lines:
        centre = line.points.mean(axis=0)
        assert abs(centre[0] - 0.5) < 0.02
        assert abs(centre[1] - 0.5) < 0.02
        # A circle around the centre is symmetric, so the ring is too.
        assert abs(line.points[:, 0].min() - (1.0 - line.points[:, 0].max())) < 0.02
        assert abs(line.points[:, 1].min() - (1.0 - line.points[:, 1].max())) < 0.02
    assert len(contours.peaks) == 1
    peak = contours.peaks[0]
    assert abs(peak.x - 0.5) < 0.02
    assert abs(peak.y - 0.5) < 0.02
    assert 900.0 < peak.elevation <= 1000.0
    # The summit of a lone hill stands above the 99.5th percentile, so its t is
    # clipped to the end of the gradient instead of running past it.
    expected = (peak.elevation - contours.zmin) / (contours.zmax - contours.zmin)
    assert peak.t == pytest.approx(min(1.0, expected))


def test_points_are_normalized_to_the_unit_square():
    for dem in (hill(), 100.0 + 900.0 * grid()[0]):
        for line in generate_contours(dem).lines:
            assert line.points.ndim == 2 and line.points.shape[1] == 2
            assert np.isfinite(line.points).all()
            assert line.points.min() >= 0.0
            assert line.points.max() <= 1.0


def test_t_follows_the_robust_height_range():
    contours = generate_contours(hill())
    assert contours.zmin < contours.zmax
    assert 0.0 <= contours.lines[0].t < contours.lines[-1].t <= 1.0
    for line in contours.lines:
        expected = (line.level - contours.zmin) / (contours.zmax - contours.zmin)
        assert line.t == pytest.approx(expected, abs=1e-9)
    for peak in contours.peaks:
        assert 0.0 <= peak.t <= 1.0


def test_two_hills_give_two_peaks():
    dem = hill(cx=0.3, cy=0.35, sigma=0.12) + hill(cx=0.72, cy=0.68, sigma=0.12)
    contours = generate_contours(dem)
    assert len(contours.peaks) == 2
    found = sorted((peak.x, peak.y) for peak in contours.peaks)
    assert abs(found[0][0] - 0.3) < 0.03 and abs(found[0][1] - 0.35) < 0.03
    assert abs(found[1][0] - 0.72) < 0.03 and abs(found[1][1] - 0.68) < 0.03
    # The higher summit comes first.
    assert contours.peaks[0].elevation >= contours.peaks[1].elevation


def test_tilted_plane_gives_open_lines_and_no_peaks():
    dem = 100.0 + 900.0 * grid()[0]
    contours = generate_contours(dem)
    assert contours.lines
    assert not any(line.closed for line in contours.lines)
    assert contours.peaks == []


def test_flat_grid_gives_an_empty_result():
    contours = generate_contours(np.full((SIZE, SIZE), 321.0))
    assert contours.lines == []
    assert contours.peaks == []
    assert contours.levels.size == 0
    assert contours.zmax - contours.zmin < 1e-6


def test_nan_holes_do_not_leak_into_the_result():
    dem = hill()
    dem[40:80, 100:150] = np.nan
    dem[200:210, :] = np.nan
    contours = generate_contours(dem)
    assert contours.lines
    for line in contours.lines:
        assert np.isfinite(line.points).all()
        assert line.points.min() >= 0.0
        assert line.points.max() <= 1.0
    for peak in contours.peaks:
        assert math.isfinite(peak.x) and math.isfinite(peak.y)
        assert math.isfinite(peak.elevation)


def test_index_lines_are_every_fifth_level():
    contours = generate_contours(hill())
    assert contours.interval > 0.0

    def multiple_of_five(level):
        steps = level / (5.0 * contours.interval)
        return math.isclose(steps, round(steps), abs_tol=1e-9)

    for line in contours.lines:
        assert line.is_index == multiple_of_five(line.level)
    assert any(line.is_index for line in contours.lines)
    assert any(not line.is_index for line in contours.lines)


@pytest.mark.parametrize('line_count', [10, 20, 25, 40])
def test_line_count_follows_the_request(line_count):
    contours = generate_contours(hill(), line_count=line_count)
    assert len(contours.levels) == len({line.level for line in contours.lines})
    assert 0.6 * line_count <= len(contours.levels) <= 1.4 * line_count


def test_more_lines_mean_a_smaller_interval():
    fine = generate_contours(hill(), line_count=40)
    coarse = generate_contours(hill(), line_count=10)
    assert fine.interval < coarse.interval


def test_smoothing_zero_still_draws_lines():
    contours = generate_contours(hill(), smoothing=0.0)
    assert contours.lines
    assert all(line.closed for line in contours.lines)
    assert len(contours.peaks) == 1


def test_chaikin_iterations_change_the_points_only():
    plain = generate_contours(hill(), chaikin_iterations=0)
    rounded = generate_contours(hill(), chaikin_iterations=2)
    assert len(plain.lines) == len(rounded.lines)
    assert rounded.lines[0].points.shape[0] > plain.lines[0].points.shape[0]
    assert np.allclose(plain.lines[0].level, rounded.lines[0].level)


def test_min_length_drops_short_lines():
    assert generate_contours(hill(), min_length=10.0).lines == []


def test_find_peaks_respects_max_peaks():
    dem = (
        hill(cx=0.22, cy=0.25, sigma=0.1)
        + hill(cx=0.72, cy=0.3, sigma=0.1)
        + hill(cx=0.45, cy=0.75, sigma=0.1)
    )
    contours = generate_contours(dem)
    assert len(contours.peaks) >= 2
    smoothed = smooth_dem(fill_nan(dem), DEFAULT_SMOOTHING)
    peaks = find_peaks(
        smoothed, contours.lines, contours.interval, contours.zmin, contours.zmax, max_peaks=2
    )
    assert len(peaks) == 2
    assert peaks[0].elevation >= peaks[1].elevation
    assert find_peaks(
        smoothed, contours.lines, contours.interval, contours.zmin, contours.zmax, max_peaks=0
    ) == []


def test_find_peaks_without_closed_lines_finds_nothing():
    dem = 100.0 + 900.0 * grid()[0]
    contours = generate_contours(dem)
    smoothed = smooth_dem(fill_nan(dem), DEFAULT_SMOOTHING)
    peaks = find_peaks(smoothed, contours.lines, contours.interval, contours.zmin, contours.zmax)
    assert peaks == []
