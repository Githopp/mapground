# framing.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Framing: the box in the middle of the map, the zoom that fits it, and its labels."""

import math

from .geo import EARTH_RADIUS_M, TILE_SIZE

# The box is square and BOX_FRACTION of the smaller side of the map widget.
BOX_FRACTION = 0.75
DEFAULT_BOX_WIDTH_M = 10_000.0


def box_side_px(width: float, height: float) -> float:
    """Side of the box in pixels for a map widget of width x height pixels."""
    return BOX_FRACTION * min(width, height)


def ground_m_per_px(zoom: float, lat: float, tile_size: int = TILE_SIZE) -> float:
    """Ground meters per pixel of the Web Mercator map at a latitude and a zoom."""
    scale = 2.0 * math.pi * EARTH_RADIUS_M * math.cos(math.radians(lat))
    return scale / (tile_size * 2 ** zoom)


def width_for_zoom(zoom: float, side_px: float, lat: float) -> float:
    """Ground width in meters that a box of side_px pixels shows at a zoom."""
    return ground_m_per_px(zoom, lat) * side_px


def zoom_for_width(width_m: float, side_px: float, lat: float) -> float:
    """Inverse of width_for_zoom: the zoom that makes the box width_m meters wide."""
    if width_m <= 0.0 or side_px <= 0.0:
        raise ValueError('width and side must be positive')
    return math.log2(ground_m_per_px(0.0, lat) * side_px / width_m)


def format_width(width_m: float) -> str:
    """A short label for a ground width: "850 m", "1.0 km", "10.0 km", "25 km"."""
    if width_m < 1000.0:
        return f'{width_m:.0f} m'
    kilometres = width_m / 1000.0
    if kilometres < 20.0:
        return f'{kilometres:.1f} km'
    return f'{kilometres:.0f} km'


def format_position(lat: float, lon: float) -> str:
    """A short label for a point: "51.533° N, 9.935° E", to about 100 meters."""
    north = 'N' if lat >= 0.0 else 'S'
    east = 'E' if lon >= 0.0 else 'W'
    return f'{abs(lat):.3f}° {north}, {abs(lon):.3f}° {east}'
