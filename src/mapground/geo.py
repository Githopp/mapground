# geo.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Web Mercator (EPSG:3857) math: the projection, the tiles and the wallpaper box."""

import math
from dataclasses import dataclass

import numpy as np

EARTH_RADIUS_M = 6378137.0
MAX_LATITUDE = 85.0511287798
MIN_BOX_WIDTH_M = 1_000.0
MAX_BOX_WIDTH_M = 50_000.0
MINOR_ROADS_MAX_WIDTH_M = 10_000.0
# The width label rounds to 0.1 km, so a box up to this much wider than the
# maximum still reads as "10.0 km".
MINOR_ROADS_TOLERANCE_M = 50.0
TILE_SIZE = 256

# The Mercator square and the northing of MAX_LATITUDE: plus and minus these values.
WORLD_WIDTH_M = 2.0 * math.pi * EARTH_RADIUS_M
MAX_MERCATOR_Y_M = EARTH_RADIUS_M * math.pi

# Slack in tile indices, well above their rounding error and well below a pixel.
_INDEX_SLACK = 1e-9


def _scalar(value) -> float | np.ndarray:
    """A Python float for a scalar result, the numpy array otherwise."""
    array = np.asarray(value, dtype=float)
    return float(array) if array.ndim == 0 else array


def lonlat_to_mercator(lon, lat) -> tuple:
    """Project longitude and latitude in degrees to Mercator meters.

    Takes floats or numpy arrays; the latitude is clamped to MAX_LATITUDE.
    """
    easting = np.radians(np.asarray(lon, dtype=float))
    northing = np.radians(
        np.clip(np.asarray(lat, dtype=float), -MAX_LATITUDE, MAX_LATITUDE)
    )
    x = EARTH_RADIUS_M * easting
    y = EARTH_RADIUS_M * np.arcsinh(np.tan(northing))
    return _scalar(x), _scalar(y)


def mercator_to_lonlat(x, y) -> tuple:
    """Inverse of lonlat_to_mercator: Mercator meters to lon and lat in degrees.

    Takes floats or numpy arrays; the northing is clamped to the Mercator square.
    """
    easting = np.asarray(x, dtype=float)
    northing = np.clip(
        np.asarray(y, dtype=float), -MAX_MERCATOR_Y_M, MAX_MERCATOR_Y_M
    )
    lon = np.degrees(easting / EARTH_RADIUS_M)
    lat = np.degrees(np.arctan(np.sinh(northing / EARTH_RADIUS_M)))
    return _scalar(lon), _scalar(lat)


def ground_scale(lat: float) -> float:
    """Mercator meters per ground meter at a latitude.

    That is 1/cos(lat), with the latitude clamped to MAX_LATITUDE.
    """
    latitude = min(max(lat, -MAX_LATITUDE), MAX_LATITUDE)
    return 1.0 / math.cos(math.radians(latitude))


@dataclass(frozen=True)
class Box:
    """Square wallpaper area.

    lon/lat = center in degrees, width_m = ground width in meters at the center
    latitude.
    """

    lon: float
    lat: float
    width_m: float

    def clamped(self) -> 'Box':
        """The box with the width and the latitude in their allowed ranges."""
        return Box(
            lon=self.lon,
            lat=min(max(self.lat, -MAX_LATITUDE), MAX_LATITUDE),
            width_m=min(max(self.width_m, MIN_BOX_WIDTH_M), MAX_BOX_WIDTH_M),
        )

    def mercator_bounds(self) -> tuple[float, float, float, float]:
        """(min_x, min_y, max_x, max_y) in Mercator meters.

        A square of side width_m * ground_scale(lat).
        """
        box = self.clamped()
        center_x, center_y = lonlat_to_mercator(box.lon, box.lat)
        half = box.width_m * ground_scale(box.lat) / 2.0
        return (center_x - half, center_y - half, center_x + half, center_y + half)

    def lonlat_bounds(self) -> tuple[float, float, float, float]:
        """(west, south, east, north) of the box in degrees."""
        min_x, min_y, max_x, max_y = self.mercator_bounds()
        west, south = mercator_to_lonlat(min_x, min_y)
        east, north = mercator_to_lonlat(max_x, max_y)
        return (west, south, east, north)

    def includes_minor_roads(self) -> bool:
        """Whether a box this small still shows the minor roads of the streets style."""
        # The map page takes the width from the zoom level of the map, so the
        # default 10 km box comes out a hair above 10 000 m: the zoom is rounded
        # and the latitude of the center goes into the round trip. The label
        # (framing.format_width) still shows "10.0 km" up to 10 050 m, so the
        # rule follows what the user reads, not the exact meter count.
        return self.width_m < MINOR_ROADS_MAX_WIDTH_M + MINOR_ROADS_TOLERANCE_M

    def to_normalized(self, lon, lat) -> tuple:
        """(u, v) in 0..1 across the box, (0, 0) at the north-west corner.

        v grows southward. Takes floats or numpy arrays.
        """
        min_x, min_y, max_x, max_y = self.mercator_bounds()
        x, y = lonlat_to_mercator(lon, lat)
        u = (x - min_x) / (max_x - min_x)
        v = (max_y - y) / (max_y - min_y)
        return _scalar(u), _scalar(v)

    def to_pixels(self, lon, lat, size: int) -> tuple:
        """(u, v) of a point in pixels across a square image of size x size pixels."""
        u, v = self.to_normalized(lon, lat)
        return (u * size, v * size)

    def mercator_m_per_pixel(self, size: int) -> float:
        """Mercator meters per pixel for a square image of size x size pixels."""
        min_x, min_y, max_x, max_y = self.mercator_bounds()
        return (max_x - min_x) / size


def lonlat_to_tile(lon: float, lat: float, zoom: int) -> tuple[float, float]:
    """Fractional slippy-map tile coordinates (x, y) of a point, y growing southward."""
    x, y = lonlat_to_mercator(lon, lat)
    scale = 2 ** zoom / WORLD_WIDTH_M
    return ((x + WORLD_WIDTH_M / 2.0) * scale, (WORLD_WIDTH_M / 2.0 - y) * scale)


def tile_mercator_bounds(
    x: int, y: int, zoom: int
) -> tuple[float, float, float, float]:
    """(min_x, min_y, max_x, max_y) of one slippy-map tile in Mercator meters."""
    tile_span = WORLD_WIDTH_M / 2 ** zoom
    min_x = -WORLD_WIDTH_M / 2.0 + x * tile_span
    max_y = WORLD_WIDTH_M / 2.0 - y * tile_span
    return (min_x, max_y - tile_span, min_x + tile_span, max_y)


def _tile_index(value: int, count: int) -> int:
    """A tile index limited to the tiles of a zoom."""
    return min(max(value, 0), count - 1)


def tiles_covering(
    bounds: tuple[float, float, float, float], zoom: int
) -> list[tuple[int, int]]:
    """All tiles that touch Mercator bounds, sorted by y and x.

    The indices are clamped to the tiles of the zoom.
    """
    min_x, min_y, max_x, max_y = bounds
    count = 2 ** zoom
    tile_span = WORLD_WIDTH_M / count
    west = (min_x + WORLD_WIDTH_M / 2.0) / tile_span
    east = (max_x + WORLD_WIDTH_M / 2.0) / tile_span
    north = (WORLD_WIDTH_M / 2.0 - max_y) / tile_span
    south = (WORLD_WIDTH_M / 2.0 - min_y) / tile_span
    # A bound that lies on a tile edge touches only the tile inside it, so the
    # rounding error of the Mercator round trip must not add a row or a column.
    first_x = _tile_index(math.floor(west + _INDEX_SLACK), count)
    last_x = _tile_index(math.ceil(east - _INDEX_SLACK) - 1, count)
    first_y = _tile_index(math.floor(north + _INDEX_SLACK), count)
    last_y = _tile_index(math.ceil(south - _INDEX_SLACK) - 1, count)
    last_x = max(last_x, first_x)
    last_y = max(last_y, first_y)
    return [
        (x, y) for y in range(first_y, last_y + 1) for x in range(first_x, last_x + 1)
    ]


def _tile_resolution(zoom: int) -> float:
    """Mercator meters per pixel of a tile at a zoom."""
    return WORLD_WIDTH_M / (TILE_SIZE * 2 ** zoom)


def zoom_for_resolution(m_per_pixel: float, max_zoom: int = 15) -> int:
    """Smallest zoom whose pixels are not finer than m_per_pixel.

    The result is clamped to 0..max_zoom. A zoom counts as good enough when its
    resolution is at most a hair above m_per_pixel, so that a rounded tile
    resolution does not skip a zoom.
    """
    zoom = 0
    while zoom < max_zoom and _tile_resolution(zoom) > m_per_pixel * (1.0 + 1e-6):
        zoom += 1
    return zoom


def visible_fraction(screen_width: int, screen_height: int) -> tuple[float, float]:
    """Part (fx, fy) of a square image that picture-options "zoom" shows on a screen.

    The image is scaled to cover the screen, centered, and cropped.
    """
    return (
        min(1.0, screen_width / screen_height),
        min(1.0, screen_height / screen_width),
    )


def fullscreen_side(
    screen_width: int, screen_height: int, scale: float, limit: int
) -> int:
    """Side in pixels of the square picture that covers a screen, clamped to 1..limit.

    The picture is as wide as the wider edge of the screen in device pixels, so
    that picture-options "zoom" shows it without a gap around it, and it is
    never wider than `limit` pixels.
    """
    side = math.ceil(max(screen_width, screen_height) * scale)
    return min(max(side, 1), limit)
