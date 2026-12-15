"""Tests for the Web Mercator math in `geo.py`."""

import math

import numpy as np
import pytest

from mapground.geo import (
    EARTH_RADIUS_M,
    MAX_BOX_WIDTH_M,
    MAX_LATITUDE,
    MIN_BOX_WIDTH_M,
    TILE_SIZE,
    Box,
    fullscreen_side,
    ground_scale,
    lonlat_to_mercator,
    lonlat_to_tile,
    mercator_to_lonlat,
    tile_mercator_bounds,
    tiles_covering,
    visible_fraction,
    zoom_for_resolution,
)

GOETTINGEN_LON = 9.935181
GOETTINGEN_LAT = 51.532833
WORLD_WIDTH_M = 2 * math.pi * EARTH_RADIUS_M


def goettingen_box(width_m=10000):
    """A box around Göttingen, 10 km wide unless told otherwise."""
    return Box(GOETTINGEN_LON, GOETTINGEN_LAT, width_m)


def test_lonlat_to_mercator_origin():
    assert lonlat_to_mercator(0, 0) == (0, 0)


def test_lonlat_to_mercator_east_edge():
    x, y = lonlat_to_mercator(180, 0)
    assert x == pytest.approx(20037508.34, abs=0.01)
    assert y == pytest.approx(0.0, abs=1e-9)


def test_lonlat_to_mercator_goettingen():
    x, y = lonlat_to_mercator(GOETTINGEN_LON, GOETTINGEN_LAT)
    assert x == pytest.approx(1105979.30, abs=0.1)
    assert y == pytest.approx(6716092.44, abs=0.1)


def test_lonlat_to_mercator_clamps_latitude():
    x, y = lonlat_to_mercator(0, MAX_LATITUDE)
    assert lonlat_to_mercator(0, 90) == pytest.approx((x, y))
    assert lonlat_to_mercator(0, -90) == pytest.approx((x, -y))


@pytest.mark.parametrize(
    ('lon', 'lat'),
    [
        (0.0, 0.0),
        (GOETTINGEN_LON, GOETTINGEN_LAT),
        (-180.0, -84.0),
        (179.5, 84.5),
    ],
)
def test_round_trip(lon, lat):
    back_lon, back_lat = mercator_to_lonlat(*lonlat_to_mercator(lon, lat))
    assert back_lon == pytest.approx(lon, abs=1e-9)
    assert back_lat == pytest.approx(lat, abs=1e-9)


def test_arrays_round_trip():
    lon = np.array([0.0, GOETTINGEN_LON, -45.0])
    lat = np.array([0.0, GOETTINGEN_LAT, 20.0])
    expected_x = [lonlat_to_mercator(l, b)[0] for l, b in zip(lon, lat)]
    expected_y = [lonlat_to_mercator(l, b)[1] for l, b in zip(lon, lat)]
    x, y = lonlat_to_mercator(lon, lat)
    assert x == pytest.approx(expected_x)
    assert y == pytest.approx(expected_y)
    back_lon, back_lat = mercator_to_lonlat(x, y)
    assert back_lon == pytest.approx(lon)
    assert back_lat == pytest.approx(lat)


def test_ground_scale():
    assert ground_scale(0) == pytest.approx(1.0)
    assert ground_scale(60) == pytest.approx(2.0)
    assert ground_scale(GOETTINGEN_LAT) == pytest.approx(1.6075463, abs=1e-6)


def test_lonlat_to_tile():
    x, y = lonlat_to_tile(GOETTINGEN_LON, GOETTINGEN_LAT, 10)
    assert x == pytest.approx(540.260, abs=1e-3)
    assert y == pytest.approx(340.390, abs=1e-3)
    x, y = lonlat_to_tile(GOETTINGEN_LON, GOETTINGEN_LAT, 12)
    assert x == pytest.approx(2161.040, abs=1e-3)
    assert y == pytest.approx(1361.559, abs=1e-3)


def test_tile_mercator_bounds():
    min_x, min_y, max_x, max_y = tile_mercator_bounds(540, 340, 10)
    assert max_x - min_x == pytest.approx(WORLD_WIDTH_M / 2 ** 10)
    assert max_y - min_y == pytest.approx(max_x - min_x)
    center = mercator_to_lonlat((min_x + max_x) / 2, (min_y + max_y) / 2)
    assert lonlat_to_tile(*center, 10) == pytest.approx((540.5, 340.5), abs=1e-6)


def test_tiles_covering_one_tile():
    min_x, min_y, max_x, max_y = tile_mercator_bounds(540, 340, 10)
    bounds = (min_x + 1.0, min_y + 1.0, max_x - 1.0, max_y - 1.0)
    assert tiles_covering(bounds, 10) == [(540, 340)]


def test_tiles_covering_sorts_by_y_and_x():
    min_x, min_y, _, _ = tile_mercator_bounds(540, 341, 10)
    _, _, max_x, max_y = tile_mercator_bounds(541, 340, 10)
    assert tiles_covering((min_x, min_y, max_x, max_y), 10) == [
        (540, 340),
        (541, 340),
        (540, 341),
        (541, 341),
    ]


def test_tiles_covering_at_the_edges():
    assert tiles_covering(tile_mercator_bounds(0, 0, 3), 3) == [(0, 0)]
    outside = (WORLD_WIDTH_M, -WORLD_WIDTH_M, 2 * WORLD_WIDTH_M, 0.0)
    for x, y in tiles_covering(outside, 2):
        assert 0 <= x < 4
        assert 0 <= y < 4


def test_tiles_covering_of_the_world():
    world = WORLD_WIDTH_M / 2
    tiles = tiles_covering((-world, -world, world, world), 2)
    assert len(tiles) == 16
    assert tiles[0] == (0, 0)
    assert tiles[-1] == (3, 3)
    assert tiles == sorted(tiles, key=lambda tile: (tile[1], tile[0]))


def test_zoom_for_resolution():
    assert zoom_for_resolution(WORLD_WIDTH_M / (TILE_SIZE * 2 ** 10)) == 10
    assert zoom_for_resolution(156543.03 / 2 ** 10) == 10
    assert zoom_for_resolution(156543.03) == 0
    assert zoom_for_resolution(WORLD_WIDTH_M) == 0
    assert zoom_for_resolution(1.0) == 15
    assert zoom_for_resolution(0.001, max_zoom=5) == 5


def test_visible_fraction():
    assert visible_fraction(3840, 2160) == pytest.approx((1.0, 0.5625))
    assert visible_fraction(1080, 1920) == pytest.approx((0.5625, 1.0))
    assert visible_fraction(2000, 2000) == pytest.approx((1.0, 1.0))


def test_fullscreen_side_of_a_landscape_screen():
    assert fullscreen_side(1920, 1080, 1, 4096) == 1920


def test_fullscreen_side_of_a_portrait_screen():
    assert fullscreen_side(1080, 1920, 1, 4096) == 1920


def test_fullscreen_side_of_a_4k_screen():
    assert fullscreen_side(3840, 2160, 1, 4096) == 3840


def test_fullscreen_side_is_clamped_to_the_limit():
    assert fullscreen_side(2560, 1440, 2, 4096) == 4096


def test_fullscreen_side_follows_the_scale_factor():
    assert fullscreen_side(1280, 800, 1.5, 4096) == 1920


def test_fullscreen_side_of_an_empty_screen():
    assert fullscreen_side(0, 0, 1, 4096) == 1


def test_clamped():
    assert Box(0, 0, 2000).clamped() == Box(0, 0, 2000)
    assert Box(0, 0, 10).clamped().width_m == MIN_BOX_WIDTH_M
    assert Box(0, 0, 10 ** 9).clamped().width_m == MAX_BOX_WIDTH_M
    assert Box(0, 89.0, 2000).clamped().lat == MAX_LATITUDE
    assert Box(0, -89.0, 2000).clamped().lat == -MAX_LATITUDE


def test_box_mercator_side():
    min_x, min_y, max_x, max_y = goettingen_box().mercator_bounds()
    assert max_x - min_x == pytest.approx(16075.46, abs=0.01)
    assert max_y - min_y == pytest.approx(16075.46, abs=0.01)


def test_box_lonlat_bounds():
    west, south, east, north = goettingen_box().lonlat_bounds()
    assert west < GOETTINGEN_LON < east
    assert south < GOETTINGEN_LAT < north


def test_box_center_and_corners():
    box = goettingen_box()
    assert box.to_normalized(GOETTINGEN_LON, GOETTINGEN_LAT) == pytest.approx(
        (0.5, 0.5), abs=1e-12
    )
    west, south, east, north = box.lonlat_bounds()
    assert box.to_normalized(west, north) == pytest.approx((0.0, 0.0), abs=1e-9)
    assert box.to_normalized(east, south) == pytest.approx((1.0, 1.0), abs=1e-9)


def test_box_to_normalized_arrays():
    box = goettingen_box()
    west, south, east, north = box.lonlat_bounds()
    u, v = box.to_normalized(np.array([west, east]), np.array([north, south]))
    assert u == pytest.approx(np.array([0.0, 1.0]), abs=1e-9)
    assert v == pytest.approx(np.array([0.0, 1.0]), abs=1e-9)


def test_box_to_pixels():
    u, v = goettingen_box().to_pixels(GOETTINGEN_LON, GOETTINGEN_LAT, 4096)
    assert (u, v) == pytest.approx((2048.0, 2048.0), abs=1e-6)


def test_box_mercator_m_per_pixel():
    assert goettingen_box().mercator_m_per_pixel(4096) == pytest.approx(
        16075.46 / 4096, abs=1e-6
    )


def test_includes_minor_roads():
    # The map page rounds the width of the box, and the label still says
    # "10.0 km" up to 10 050 m, so the minor roads have to stay in.
    assert goettingen_box(10000).includes_minor_roads()
    assert goettingen_box(10000.0001).includes_minor_roads()
    assert goettingen_box(10049).includes_minor_roads()
    assert not goettingen_box(10050).includes_minor_roads()
