"""Tests for the box framing math in `framing.py`."""

import math

import pytest

from mapground.framing import (
    BOX_FRACTION,
    DEFAULT_BOX_WIDTH_M,
    box_side_px,
    format_position,
    format_width,
    ground_m_per_px,
    width_for_zoom,
    zoom_for_width,
)

GOETTINGEN_LAT = 51.532833


def test_ground_m_per_px_at_equator_and_zoom_zero():
    assert ground_m_per_px(0, 0) == pytest.approx(156543.03, abs=0.01)


def test_ground_m_per_px_at_goettingen():
    expected = 156543.0339 * math.cos(math.radians(GOETTINGEN_LAT))
    assert ground_m_per_px(0, GOETTINGEN_LAT) == pytest.approx(expected, rel=1e-9)


def test_ground_m_per_px_halves_per_zoom_level():
    for zoom in range(0, 18):
        coarse = ground_m_per_px(zoom, GOETTINGEN_LAT)
        fine = ground_m_per_px(zoom + 1, GOETTINGEN_LAT)
        assert fine == pytest.approx(coarse / 2.0, rel=1e-12)


def test_ground_m_per_px_tile_size():
    assert ground_m_per_px(0, 0, tile_size=512) == pytest.approx(
        ground_m_per_px(0, 0) / 2.0
    )


def test_box_side_px_uses_the_smaller_side():
    assert box_side_px(1000, 600) == pytest.approx(600 * BOX_FRACTION)
    assert box_side_px(600, 1000) == pytest.approx(600 * BOX_FRACTION)


def test_box_side_px_of_a_square_map():
    assert box_side_px(800, 800) == pytest.approx(600)


def test_box_side_px_before_the_first_allocation():
    assert box_side_px(0, 0) == 0


def test_width_for_zoom_at_zoom_zero_covers_the_world():
    world_width = 2 * math.pi * 6378137.0
    assert width_for_zoom(0, 256, 0) == pytest.approx(world_width, rel=1e-12)


def test_width_for_zoom_shrinks_with_the_zoom():
    close = width_for_zoom(12, 500, GOETTINGEN_LAT)
    farther = width_for_zoom(13, 500, GOETTINGEN_LAT)
    assert farther == pytest.approx(close / 2.0, rel=1e-12)


@pytest.mark.parametrize('zoom', [0, 3, 7.5, 12, 12.3, 18])
@pytest.mark.parametrize('lat', [0.0, GOETTINGEN_LAT, -33.9])
def test_zoom_and_width_round_trip(zoom, lat):
    side_px = 517
    width_m = width_for_zoom(zoom, side_px, lat)
    assert zoom_for_width(width_m, side_px, lat) == pytest.approx(zoom, abs=1e-9)


def test_zoom_for_default_width():
    side_px = 517
    zoom = zoom_for_width(DEFAULT_BOX_WIDTH_M, side_px, GOETTINGEN_LAT)
    assert width_for_zoom(zoom, side_px, GOETTINGEN_LAT) == pytest.approx(
        DEFAULT_BOX_WIDTH_M, rel=1e-12
    )


def test_zoom_for_width_rejects_zero():
    with pytest.raises(ValueError):
        zoom_for_width(0, 500, GOETTINGEN_LAT)
    with pytest.raises(ValueError):
        zoom_for_width(DEFAULT_BOX_WIDTH_M, 0, GOETTINGEN_LAT)


@pytest.mark.parametrize(
    ('width_m', 'label'),
    [
        (850, '850 m'),
        (999, '999 m'),
        (1000, '1.0 km'),
        (1500, '1.5 km'),
        (10_000, '10.0 km'),
        (19_999, '20.0 km'),
        (20_000, '20 km'),
        (25_000, '25 km'),
        (50_000, '50 km'),
    ],
)
def test_format_width(width_m, label):
    assert format_width(width_m) == label


@pytest.mark.parametrize(
    ('lat', 'lon', 'label'),
    [
        (51.532833, 9.935181, '51.533° N, 9.935° E'),
        (-33.8688, 151.2093, '33.869° S, 151.209° E'),
        (40.7128, -74.006, '40.713° N, 74.006° W'),
        (0.0, 0.0, '0.000° N, 0.000° E'),
    ],
)
def test_format_position(lat, lon, label):
    assert format_position(lat, lon) == label
