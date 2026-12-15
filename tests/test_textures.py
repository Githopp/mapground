# test_textures.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for `textures.py`: the pixels of a cairo surface in a Gdk texture,
and the band of the monitor on a preview.

A machine without the Gdk typelib skips these tests, so the suite still runs
where GTK is missing.
"""

import cairo
import pytest

gi = pytest.importorskip('gi')

try:
    gi.require_version('Gdk', '4.0')
    from gi.repository import Gdk
except (ImportError, ValueError):  # no Gdk typelib here
    pytest.skip('Gdk is not available', allow_module_level=True)

from mapground.textures import draw_screen_area, texture_from_surface  # noqa: E402

WIDTH = 7
HEIGHT = 5
#: The color of the test surface, and its bytes in BGRA with full alpha.
COLOR = (0.25, 0.5, 0.75)
BGRA = (191, 128, 64, 255)
#: The side of the surface of the screen area tests.
SIDE = 100


def filled_surface() -> cairo.ImageSurface:
    """A small opaque surface of one known color."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    context = cairo.Context(surface)
    context.set_source_rgb(*COLOR)
    context.paint()
    surface.flush()
    return surface


def white_surface() -> cairo.ImageSurface:
    """A 100 x 100 opaque surface of white, for the screen area."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, SIDE, SIDE)
    context = cairo.Context(surface)
    context.set_source_rgb(1.0, 1.0, 1.0)
    context.paint()
    surface.flush()
    return surface


def pixel(surface: cairo.ImageSurface, x: int, y: int) -> tuple[int, int, int]:
    """The red, green and blue of one pixel of a surface."""
    surface.flush()
    offset = y * surface.get_stride() + 4 * x
    blue, green, red, _alpha = surface.get_data()[offset : offset + 4]
    return (red, green, blue)


def downloaded(texture: Gdk.Texture) -> tuple[bytes, int] | None:
    """The pixels of a texture and their stride, or None when Gdk has no way here."""
    downloader = getattr(Gdk, 'TextureDownloader', None)
    if downloader is not None:
        result = downloader.new(texture).download_bytes()
        if hasattr(result, 'get_data'):  # the bytes alone, in the texture's format
            return bytes(result.get_data()), 4 * texture.get_width()
        data, stride = result
        return bytes(data.get_data()), stride
    download = getattr(texture, 'download', None)
    if download is None:
        return None
    stride = 4 * texture.get_width()
    data = bytearray(stride * texture.get_height())
    download(data, stride)
    return bytes(data), stride


def test_texture_has_the_size_of_the_surface():
    texture = texture_from_surface(filled_surface())
    assert isinstance(texture, Gdk.Texture)
    assert (texture.get_width(), texture.get_height()) == (WIDTH, HEIGHT)


def test_texture_has_the_pixels_of_the_surface():
    texture = texture_from_surface(filled_surface())
    pixels = downloaded(texture)
    if pixels is None:
        pytest.skip('this Gdk cannot download a texture')
    data, stride = pixels
    assert stride >= 4 * WIDTH
    for x, y in ((0, 0), (3, 2), (WIDTH - 1, HEIGHT - 1)):
        offset = y * stride + x * 4
        assert tuple(data[offset : offset + 4]) == pytest.approx(BGRA, abs=1)


def test_screen_area_draws_only_the_outline_of_the_band():
    """A 16:9 screen shows a horizontal band: no pixel but the outline changes."""
    surface = white_surface()
    draw_screen_area(surface, 1.0, 0.5, dark=False)
    assert pixel(surface, 50, 5) == (255, 255, 255)
    assert pixel(surface, 50, 50) == (255, 255, 255)
    assert pixel(surface, 50, 95) == (255, 255, 255)
    assert pixel(surface, 5, 26)[0] < 255


def test_screen_area_of_the_whole_picture_keeps_the_middle():
    """A square screen shows the whole picture: only the outline is left."""
    surface = white_surface()
    draw_screen_area(surface, 1.0, 1.0)
    assert pixel(surface, 50, 50) == (255, 255, 255)
