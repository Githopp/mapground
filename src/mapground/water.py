# water.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The geometry of filled water: closed rings from the lines of OpenStreetMap.

A lake is one closed way, but a big river is a chain of areas whose outlines are
cut into many ways, and the sea has no area at all, only a coastline with the
water on its right. This module joins such lines to rings and closes the sea
along the edge of the picture.

The rings are made for one fill of a single path with the nonzero winding rule:
the water runs clockwise on the picture and the islands run counter-clockwise.
So areas that touch or overlap melt into one, and an island stays open.

The shores are smoothed before that, see `SmoothLines`: OpenStreetMap has every
step of a quay, which is only a rough edge at the size of a picture.

The normalized coordinates are those of `Box.to_normalized`: 0..1 across the
picture, with v growing southward.
"""

from itertools import pairwise

import numpy as np
from scipy import ndimage

#: How far the smoothing of a shore reaches along it, as a share of the picture:
#: the sigma of a gaussian, 14 pixels at 4096. It rounds off quay steps and piers,
#: and the basins of a harbor keep their shape.
SMOOTH_SIGMA = 0.0035

#: The sigma is at most this share of the length of a line, so that a pond or a
#: small island stays what it is.
SMOOTH_MAX_SHARE = 0.04

#: Points per sigma on a smoothed line.
SMOOTH_SAMPLES = 3

#: A smoothed point that bends the line by less than this, in 0..1, is left out:
#: a long straight quay needs no points, and they would only make the SVG larger.
SMOOTH_MIN_BEND = 1e-7

#: Lines are smoothed up to this far outside of the picture. A lake comes whole,
#: and the far shore of a large one would cost time for nothing.
SMOOTH_MARGIN = 0.05

#: A coastline that ends this close to the edge of the picture ends on it: the
#: bbox of the query is rounded, so it is not exactly the box.
EDGE_TOLERANCE = 1e-4

#: The picture as a clockwise ring, for a sea that no coastline cuts.
UNIT_RING = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])


Node = tuple[float, float]


class SmoothLines:
    """The smooth course of lines that share nodes.

    The lines are smoothed as a network and not one by one: a line runs smoothly
    through the ends of its ways, and lines that share an edge or a node share
    it afterwards too, so the pieces of a river still fit together.

    `rings` are the outlines of the water with the water on their right. An edge
    that two of them pass in opposite directions is a joint inside the water, and
    the shore passes by its ends as if it was not there.
    """

    def __init__(self, lines: list[np.ndarray], rings: list[np.ndarray] = ()):
        directed = {edge for ring in rings for edge in _near_edges(ring)}
        edges = directed.union(*(_near_edges(line) for line in lines))
        neighbors: dict[Node, set[Node]] = {}
        for start, end in edges:
            if (start, end) in directed and (end, start) in directed:
                continue
            neighbors.setdefault(start, set()).add(end)
            neighbors.setdefault(end, set()).add(start)
        self._nodes: dict[Node, Node] = {}
        self._curves: dict[tuple[Node, Node], list[Node]] = {}
        for chain in _chains(neighbors):
            self._smooth(chain)

    def apply(self, line: np.ndarray) -> np.ndarray:
        """The smooth course of a line; an edge that is not in the network stays."""
        nodes = _nodes(line)
        course = []
        for start, end in pairwise(nodes):
            course.append(self._nodes.get(start, start))
            if (start, end) in self._curves:
                course.extend(self._curves[start, end])
            elif (end, start) in self._curves:
                course.extend(reversed(self._curves[end, start]))
        course.append(self._nodes.get(nodes[-1], nodes[-1]))
        return np.array(course)

    def _smooth(self, chain: list[Node]) -> None:
        """Smooth one chain of nodes and store the curve of each of its edges."""
        points = np.array(chain)
        is_ring = chain[0] == chain[-1]
        steps = np.hypot(*np.diff(points, axis=0).T)
        places = np.concatenate(([0.0], np.cumsum(steps)))
        length = places[-1]
        sigma = min(SMOOTH_SIGMA, SMOOTH_MAX_SHARE * length)
        count = int(np.ceil(length / sigma * SMOOTH_SAMPLES))
        samples = np.linspace(0.0, length, count + 1)
        course = np.column_stack(
            [np.interp(samples, places, points[:, axis]) for axis in (0, 1)]
        )
        course = _blurred(course, sigma * count / length, is_ring)

        moved = np.column_stack(
            [np.interp(places, samples, course[:, axis]) for axis in (0, 1)]
        )
        self._nodes.update(zip(chain, _nodes(moved)))

        bends = np.abs(course[:-2] - 2.0 * course[1:-1] + course[2:]).max(axis=1)
        kept = np.concatenate(([True], bends > SMOOTH_MIN_BEND, [True]))
        samples, course_nodes = samples[kept], _nodes(course[kept])
        # A sample on a node, up to the rounding, would be the same point twice.
        firsts = np.searchsorted(samples, places[:-1] + 1e-9).tolist()
        lasts = np.searchsorted(samples, places[1:] - 1e-9).tolist()
        for edge, first, last in zip(pairwise(chain), firsts, lasts):
            self._curves[edge] = course_nodes[first:last]


def signed_area(ring: np.ndarray) -> float:
    """The area of a ring, positive when it runs clockwise on a picture (v down)."""
    # The origin moves to the first point: lon and lat are large next to the size
    # of a pond, and their products would eat the digits that the area needs.
    x = ring[:, 0] - ring[0, 0]
    y = ring[:, 1] - ring[0, 1]
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)) / 2.0


def oriented(ring: np.ndarray, clockwise: bool) -> np.ndarray:
    """The ring in the asked direction on the picture."""
    return ring if (signed_area(ring) > 0.0) is clockwise else ring[::-1]


def join_rings(lines: list[np.ndarray]) -> list[np.ndarray]:
    """Join the lines of an area to closed rings; the direction of a line is free.

    The ends must be equal to the last digit, as they are when two ways share a
    node. A chain that does not close is dropped: it has no inside.
    """
    by_end: dict[tuple[float, float], list[int]] = {}
    for index, line in enumerate(lines):
        for end in (line[0], line[-1]):
            by_end.setdefault(_key(end), []).append(index)

    used = [False] * len(lines)
    rings = []
    for index, line in enumerate(lines):
        if used[index]:
            continue
        used[index] = True
        parts = [line]
        start, end = _key(line[0]), _key(line[-1])
        while end != start:
            follower = next((i for i in by_end[end] if not used[i]), None)
            if follower is None:
                break
            used[follower] = True
            part = lines[follower]
            if _key(part[0]) != end:
                part = part[::-1]
            parts.append(part[1:])
            end = _key(part[-1])
        if end == start:
            _add_ring(rings, np.concatenate(parts))
    return rings


def clip_ring(ring: np.ndarray, margin: float = 0.0) -> np.ndarray | None:
    """The part of a normalized ring inside the picture and a margin around it.

    Parts that hang together only outside the picture stay one ring: the piece
    between them runs along the clip edge and has no area.
    """
    low, high = -margin, 1.0 + margin
    for axis in (0, 1):
        ring = _clip_half_plane(ring, ring[:, axis] - low)
        if ring.shape[0] < 3:
            return None
        ring = _clip_half_plane(ring, high - ring[:, axis])
        if ring.shape[0] < 3:
            return None
    return ring


def sea_rings(coastlines: list[np.ndarray]) -> list[np.ndarray]:
    """The sea of the picture from its coastlines, in normalized coordinates.

    A coastline has the land on its left and the water on its right. The rings
    are empty when there is no coastline, and also when the coastline has a gap
    inside the picture: then the sides are unknown, and a sea on the land is
    worse than none.
    """
    closed, pieces = [], []
    for chain in _join_directed(coastlines):
        is_ring = _key(chain[0]) == _key(chain[-1])
        if is_ring and _inside(chain):
            _add_ring(closed, chain)
        else:
            pieces.extend(_clip_line(chain, is_ring))

    if not pieces:
        if not closed:
            return []
        outermost = max(closed, key=lambda ring: abs(signed_area(ring)))
        if signed_area(outermost) < 0.0:  # an island, so the sea is around it
            closed.append(UNIT_RING)
        return closed

    outer = _close_along_edge(pieces)
    return outer + closed if outer else []


def _key(point: np.ndarray) -> Node:
    """A point as a dictionary key."""
    return (float(point[0]), float(point[1]))


def _nodes(line: np.ndarray) -> list[Node]:
    """All points of a line as dictionary keys."""
    return list(map(tuple, line.tolist()))


def _near_edges(line: np.ndarray) -> list[tuple[Node, Node]]:
    """The edges of a line in the picture and SMOOTH_MARGIN around it."""
    low = np.minimum(line[:-1], line[1:])
    high = np.maximum(line[:-1], line[1:])
    near = np.all((high >= -SMOOTH_MARGIN) & (low <= 1.0 + SMOOTH_MARGIN), axis=1)
    near &= np.any(high > low, axis=1)  # a repeated point is no edge
    nodes = _nodes(line)
    return [(nodes[index], nodes[index + 1]) for index in np.flatnonzero(near).tolist()]


def _chains(neighbors: dict[Node, set[Node]]) -> list[list[Node]]:
    """Cut a network into chains at its ends and forks; a ring repeats its start.

    The order does not depend on the hashes, so a picture is always the same.
    """
    ends = sorted(node for node, others in neighbors.items() if len(others) != 2)
    left = {node: sorted(others) for node, others in neighbors.items()}
    chains = []
    # What is left after the chains between the ends are rings without an end.
    for start in ends + sorted(neighbors):
        while left[start]:
            chain = [start]
            while left[chain[-1]]:
                node = chain[-1]
                following = left[node].pop()
                left[following].remove(node)
                chain.append(following)
                if following == start or len(neighbors[following]) != 2:
                    break
            chains.append(chain)
    return chains


def _blurred(course: np.ndarray, sigma: float, is_ring: bool) -> np.ndarray:
    """Evenly spaced points after a gaussian; an open line keeps both of its ends.

    A gaussian pulls every bend inward, which shortens a canal and shrinks a lake.
    So what it took away is smoothed as well and put back.
    """
    reach = int(np.ceil(4.0 * sigma))

    def blur(values: np.ndarray) -> np.ndarray:
        if is_ring:
            ring = ndimage.gaussian_filter1d(values[:-1], sigma, axis=0, mode='wrap')
            return np.concatenate((ring, ring[:1]))
        # Mirrored through its end, a line stays where it is at the end.
        padding = ((reach, reach), (0, 0))
        padded = np.pad(values, padding, mode='reflect', reflect_type='odd')
        return ndimage.gaussian_filter1d(padded, sigma, axis=0)[reach:-reach]

    smooth = blur(course)
    return smooth + blur(course - smooth)


def _add_ring(rings: list[np.ndarray], ring: np.ndarray) -> None:
    """Add a closed line as a ring, without the repeated last point."""
    if ring.shape[0] >= 4:
        rings.append(ring[:-1])


def _inside(line: np.ndarray) -> bool:
    """Whether a whole line lies in the picture."""
    return bool(line.min() >= 0.0 and line.max() <= 1.0)


def _clip_half_plane(ring: np.ndarray, distance: np.ndarray) -> np.ndarray:
    """The part of a ring where the distance to a clip edge is not negative."""
    inside = distance >= 0.0
    if inside.all():
        return ring
    after = np.roll(distance, -1)
    crosses = inside != np.roll(inside, -1)
    share = np.zeros(distance.shape)
    share[crosses] = distance[crosses] / (distance[crosses] - after[crosses])
    cuts = ring + share[:, None] * (np.roll(ring, -1, axis=0) - ring)
    # Each point is followed by the cut of its edge, and the mask keeps the order.
    pairs = np.stack((ring, cuts), axis=1)
    return pairs[np.stack((inside, crosses), axis=1)]


def _join_directed(lines: list[np.ndarray]) -> list[np.ndarray]:
    """Join the coastlines end to start into chains; none of them is turned around."""
    by_start: dict[tuple[float, float], list[int]] = {}
    for index, line in enumerate(lines):
        by_start.setdefault(_key(line[0]), []).append(index)
    ends = {_key(line[-1]) for line in lines}

    used = [False] * len(lines)
    chains = []
    # The lines without a predecessor go first, so that every chain is whole;
    # the rest are rings, and a ring may start anywhere.
    order = sorted(range(len(lines)), key=lambda i: _key(lines[i][0]) in ends)
    for index in order:
        if used[index]:
            continue
        used[index] = True
        parts = [lines[index]]
        start, end = _key(lines[index][0]), _key(lines[index][-1])
        while end != start:
            follower = next((i for i in by_start.get(end, ()) if not used[i]), None)
            if follower is None:
                break
            used[follower] = True
            parts.append(lines[follower][1:])
            end = _key(lines[follower][-1])
        chains.append(np.concatenate(parts))
    return chains


def _clip_line(line: np.ndarray, is_ring: bool) -> list[np.ndarray]:
    """The pieces of a line inside the picture, cut exactly at its edge."""
    start = line[:-1]
    step = line[1:] - start
    first = np.zeros(step.shape[0])
    last = np.ones(step.shape[0])
    for axis in (0, 1):
        moves = step[:, axis] != 0.0
        divisor = np.where(moves, step[:, axis], 1.0)
        to_low = (0.0 - start[:, axis]) / divisor
        to_high = (1.0 - start[:, axis]) / divisor
        first = np.where(moves, np.maximum(first, np.minimum(to_low, to_high)), first)
        last = np.where(moves, np.minimum(last, np.maximum(to_low, to_high)), last)
        outside = ~moves & ((start[:, axis] < 0.0) | (start[:, axis] > 1.0))
        last = np.where(outside, -1.0, last)

    pieces: list[list[np.ndarray]] = []
    connected, previous = False, -1
    for index in np.flatnonzero(first < last).tolist():
        begin = start[index] + first[index] * step[index]
        finish = start[index] + last[index] * step[index]
        if connected and first[index] == 0.0 and previous == index - 1:
            pieces[-1].append(finish)
        else:
            pieces.append([begin, finish])
        connected = last[index] == 1.0
        previous = index

    found = [np.array(piece) for piece in pieces]
    # A ring that starts inside the picture was cut at its start as well.
    if (
        is_ring
        and len(found) >= 2
        and _key(found[-1][-1]) == _key(found[0][0]) == _key(line[0])
    ):
        found[0] = np.concatenate((found.pop(), found[0][1:]))
    return found


def _edge_position(point: np.ndarray) -> float | None:
    """Where a point lies on the edge: 0..4 clockwise from the top left corner.

    None for a point that is not on the edge.
    """
    u, v = np.clip(point, 0.0, 1.0).tolist()
    distances = (v, 1.0 - u, 1.0 - v, u)
    side = int(np.argmin(distances))
    if distances[side] > EDGE_TOLERANCE:
        return None
    return side + (u, v, 1.0 - u, 1.0 - v)[side]


def _close_along_edge(pieces: list[np.ndarray]) -> list[np.ndarray]:
    """Close the coastline pieces to clockwise rings of water along the edge.

    The water is on the right of a coastline, so from the point where a piece
    leaves the picture the shore of the sea follows the edge clockwise, to the
    next point where a piece comes in.
    """
    events = []
    for index, piece in enumerate(pieces):
        entry, leave = _edge_position(piece[0]), _edge_position(piece[-1])
        if entry is None or leave is None:
            return []
        events.append((entry, True, index))
        events.append((leave, False, index))
    events.sort()
    # Land and water take turns along the edge, or a piece is missing.
    if any(a[1] == b[1] for a, b in zip(events, events[1:] + events[:1])):
        return []

    follower = {}
    for (leave, is_entry, index), (entry, _, target) in zip(
        events, events[1:] + events[:1]
    ):
        if not is_entry:
            follower[index] = (target, _corners_between(leave, entry))

    rings = []
    waiting = set(range(len(pieces)))
    while waiting:
        index = min(waiting)
        parts = []
        while index in waiting:
            waiting.remove(index)
            parts.append(pieces[index])
            index, corners = follower[index]
            parts.append(corners)
        rings.append(np.concatenate(parts))
    return rings


def _corners_between(leave: float, entry: float) -> np.ndarray:
    """The corners of the picture on the clockwise way between two edge positions."""
    if entry < leave:
        entry += 4.0
    corners = range(int(np.floor(leave)) + 1, int(np.ceil(entry)))
    return np.array([UNIT_RING[corner % 4] for corner in corners]).reshape(-1, 2)
