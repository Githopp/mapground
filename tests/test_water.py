# test_water.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the geometry of filled water, checked by the winding number of points.

A point is water when the rings run around it, and land when they do not or when
an island takes the turn back: that is what the nonzero fill of cairo paints.
"""

import numpy as np
import pytest

from mapground.water import (
    SMOOTH_SIGMA,
    SmoothLines,
    clip_ring,
    join_rings,
    oriented,
    sea_rings,
    signed_area,
)


def line(*pairs):
    """A line of (u, v) points."""
    return np.array(pairs, dtype=float)


def winding(rings, u, v):
    """How often the rings run clockwise around a point of the picture."""
    total = 0.0
    for ring in rings:
        angles = np.arctan2(ring[:, 1] - v, ring[:, 0] - u)
        steps = np.diff(np.append(angles, angles[0]))
        total += np.sum((steps + np.pi) % (2.0 * np.pi) - np.pi)
    return round(total / (2.0 * np.pi))


#: An island in the middle: counter-clockwise on the picture, land on the left.
ISLAND = line((0.4, 0.4), (0.4, 0.6), (0.6, 0.6), (0.6, 0.4), (0.4, 0.4))


def test_oriented_turns_a_ring_only_when_it_has_to():
    ring = line((0, 0), (1, 0), (1, 1), (0, 1))
    assert signed_area(ring) == pytest.approx(1.0)
    assert oriented(ring, True) is ring
    assert signed_area(oriented(ring, False)) == pytest.approx(-1.0)


def test_join_rings_turns_the_lines_as_needed():
    rings = join_rings(
        [line((0, 0), (1, 0)), line((0, 1), (1, 1), (1, 0)), line((0, 1), (0, 0))]
    )
    assert [ring.tolist() for ring in rings] == [[[0, 0], [1, 0], [1, 1], [0, 1]]]


def test_join_rings_drops_an_open_chain_and_keeps_the_rest():
    closed = line((5, 5), (6, 5), (6, 6), (5, 5))
    rings = join_rings([line((0, 0), (1, 0)), line((1, 0), (1, 1)), closed])
    assert [ring.tolist() for ring in rings] == [closed[:-1].tolist()]


def test_clip_ring_cuts_a_large_lake_to_the_picture():
    ring = clip_ring(line((-9, 0.5), (0.5, -9), (9, 0.5), (0.5, 9)))
    assert ring.min() >= 0.0 and ring.max() <= 1.0
    assert signed_area(ring) == pytest.approx(1.0)


def test_clip_ring_outside_the_picture_is_nothing():
    assert clip_ring(line((2, 2), (3, 2), (3, 3))) is None


def test_the_sea_is_on_the_right_of_the_coastline():
    north = line((0.3, 1.5), (0.3, 0.5), (0.3, -0.5))
    rings = sea_rings([north])
    assert winding(rings, 0.6, 0.5) == 1
    assert winding(rings, 0.99, 0.01) == 1
    assert winding(rings, 0.1, 0.5) == 0

    rings = sea_rings([north[::-1]])
    assert winding(rings, 0.6, 0.5) == 0
    assert winding(rings, 0.1, 0.5) == 1


def test_a_coastline_of_several_ways_is_joined_in_any_order():
    rings = sea_rings(
        [
            line((0.3, 0.6), (0.4, 0.4)),
            line((0.4, 0.4), (0.3, -0.5)),
            line((0.3, 1.5), (0.3, 0.6)),
        ]
    )
    assert len(rings) == 1
    assert winding(rings, 0.6, 0.5) == 1
    assert winding(rings, 0.1, 0.5) == 0


def test_a_strait_has_land_on_both_sides():
    rings = sea_rings([line((0.3, 1.5), (0.3, -0.5)), line((0.7, -0.5), (0.7, 1.5))])
    assert [winding(rings, u, 0.5) for u in (0.1, 0.5, 0.9)] == [0, 1, 0]


def test_a_spit_of_land_leaves_two_seas():
    rings = sea_rings([line((0.7, 1.5), (0.7, -0.5)), line((0.3, -0.5), (0.3, 1.5))])
    assert [winding(rings, u, 0.5) for u in (0.1, 0.5, 0.9)] == [1, 0, 1]


def test_an_island_alone_has_the_sea_all_around_it():
    rings = sea_rings([ISLAND])
    assert winding(rings, 0.5, 0.5) == 0
    assert winding(rings, 0.05, 0.95) == 1


def test_an_inland_sea_ends_at_its_coastline():
    rings = sea_rings([ISLAND[::-1]])
    assert winding(rings, 0.5, 0.5) == 1
    assert winding(rings, 0.05, 0.95) == 0


def test_an_island_in_a_cut_sea_stays_land():
    rings = sea_rings([line((0.3, 1.5), (0.3, -0.5)), ISLAND])
    assert winding(rings, 0.5, 0.5) == 0
    assert winding(rings, 0.8, 0.5) == 1


@pytest.mark.parametrize('start', range(4))
def test_an_island_over_the_edge_can_start_anywhere(start):
    """A ring that starts inside the picture is cut there, and must not get a gap."""
    corners = [(0.4, 0.4), (0.4, 1.4), (0.6, 1.4), (0.6, 0.4)]
    ring = corners[start:] + corners[:start]
    rings = sea_rings([line(*ring, ring[0])])
    assert winding(rings, 0.5, 0.8) == 0
    assert winding(rings, 0.5, 0.2) == 1
    assert winding(rings, 0.1, 0.9) == 1


def test_a_coastline_that_ends_in_the_picture_fills_nothing():
    assert sea_rings([line((0.3, 1.5), (0.3, 0.5))]) == []


def test_coastlines_that_contradict_each_other_fill_nothing():
    """Two coastlines side by side in the same direction leave no side for the sea."""
    lines = [line((0.3, 1.5), (0.3, -0.5)), line((0.7, 1.5), (0.7, -0.5))]
    assert sea_rings(lines) == []


def test_no_coastline_is_no_sea():
    assert sea_rings([]) == []


def sharpest_turn(course):
    """The largest change of direction along a line, in degrees."""
    steps = np.diff(course, axis=0)
    angles = np.unwrap(np.arctan2(steps[:, 1], steps[:, 0]))
    return np.degrees(np.abs(np.diff(angles)).max())


def test_smoothing_rounds_a_quay_step_and_keeps_the_ends():
    step = SMOOTH_SIGMA
    quay = line((0.1, 0.5), (0.5, 0.5), (0.5, 0.5 + step), (0.9, 0.5 + step))
    course = SmoothLines([quay]).apply(quay)
    assert sharpest_turn(quay) == pytest.approx(90.0)
    assert sharpest_turn(course) < 30.0
    assert course[0].tolist() == [0.1, 0.5]
    assert course[-1].tolist() == [0.9, 0.5 + step]


def test_smoothing_leaves_a_straight_line_without_new_points():
    straight = line((0.1, 0.2), (0.5, 0.4), (0.9, 0.6))
    assert SmoothLines([straight]).apply(straight) == pytest.approx(straight)


def test_a_line_is_smooth_where_two_ways_meet():
    """The ends of the two ways are one node, and not a corner that stays."""
    first, second = line((0.1, 0.5), (0.5, 0.5)), line((0.5, 0.5), (0.5, 0.9))
    network = SmoothLines([first, second])
    start, end = network.apply(first), network.apply(second)
    assert start[-1].tolist() == end[0].tolist() != [0.5, 0.5]
    assert sharpest_turn(np.concatenate((start, end[1:]))) < 30.0


def test_a_fork_stays_connected():
    trunk = line((0.1, 0.5), (0.5, 0.5), (0.9, 0.6))
    branch = line((0.5, 0.5), (0.6, 0.9))
    network = SmoothLines([trunk, branch])
    assert [0.5, 0.5] in network.apply(trunk).tolist()
    assert network.apply(branch)[0].tolist() == [0.5, 0.5]


def test_a_shared_edge_is_the_same_curve_in_both_directions():
    bend = line((0.1, 0.5), (0.5, 0.5), (0.5, 0.9))
    network = SmoothLines([bend])
    assert network.apply(bend[::-1]).tolist() == network.apply(bend)[::-1].tolist()


def test_the_shore_passes_the_joint_of_two_river_pieces():
    """Two pieces with a small step at their joint, both with the water on the right."""
    low, high = 0.6, 0.6 + SMOOTH_SIGMA
    west = line((0.1, 0.4), (0.5, 0.4), (0.5, low), (0.1, low), (0.1, 0.4))
    east = line(
        (0.5, 0.4), (0.9, 0.4), (0.9, high), (0.5, high), (0.5, low), (0.5, 0.4)
    )
    network = SmoothLines([], [west, east])
    pieces = [network.apply(west), network.apply(east)]

    # The joint has the same ends in both of the pieces, so no gap opens there.
    shared = set(map(tuple, pieces[0].tolist())) & set(map(tuple, pieces[1].tolist()))
    assert len(shared) == 2
    for u in (0.45, 0.499, 0.501, 0.55):
        assert [winding(pieces, u, v) for v in (0.39, 0.41, 0.59, 0.62)] == [0, 1, 1, 0]
    # The straight shore on the other side does not notice the joint.
    top = np.concatenate(pieces)
    top = top[(top[:, 1] < 0.5) & (np.abs(top[:, 0] - 0.5) < 0.3)]
    assert top[:, 1] == pytest.approx(0.4)


def test_smoothing_keeps_the_size_of_a_small_round_pond():
    angles = np.linspace(0.0, 2.0 * np.pi, 41)
    pond = 0.5 + 0.004 * np.column_stack((np.cos(angles), np.sin(angles)))
    pond[-1] = pond[0]
    course = SmoothLines([], [pond]).apply(pond)
    assert course[0].tolist() == course[-1].tolist()
    assert signed_area(course) == pytest.approx(signed_area(pond), rel=0.02)


def test_a_narrow_canal_stays_open_and_long():
    """It is narrower than the smoothing reaches, and its end is hardly shorter."""
    half = SMOOTH_SIGMA / 4.0
    canal = line(
        (0.2, 0.5 - half), (0.8, 0.5 - half), (0.8, 0.5 + half), (0.2, 0.5 + half),
        (0.2, 0.5 - half),
    )
    course = SmoothLines([], [canal]).apply(canal)
    assert all(winding([course], u, 0.5) == 1 for u in (0.21, 0.5, 0.79))
    assert course[:, 0].max() > 0.8 - SMOOTH_SIGMA


def test_the_far_shore_of_a_large_lake_is_left_alone():
    lake = line((0.5, 0.5), (9.0, 0.5), (9.0, 9.0), (0.5, 9.0), (0.5, 0.5))
    course = SmoothLines([], [lake]).apply(lake).tolist()
    assert [9.0, 9.0] in course
    assert [0.5, 0.5] not in course
