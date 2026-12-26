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

from mapground.water import clip_ring, join_rings, oriented, sea_rings, signed_area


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
