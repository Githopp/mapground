# textures.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Turning a finished preview into a texture that a widget can show.

`draw_screen_area` adds the band that the monitor shows to a preview: the
picture keeps all of its pixels, everything outside the band is dimmed and the
band is outlined.
"""

import cairo
import gi

gi.require_version('Gdk', '4.0')

from gi.repository import Gdk, GLib  # noqa: E402

#: The alpha of the dimming outside the band that the monitor shows.
SCREEN_AREA_DIM = 0.45
#: The dashes and the gaps of the outline of the band, in pixels.
SCREEN_AREA_DASH = (12.0, 8.0)
#: The width of the outline of the band, in pixels.
SCREEN_AREA_WIDTH = 3.0
#: The outline is white on the dark wallpaper, #3d3846 on the light one.
SCREEN_AREA_ALPHA = 0.85
SCREEN_AREA_LIGHT = (0x3D / 255, 0x38 / 255, 0x46 / 255)


def texture_from_surface(surface: cairo.ImageSurface) -> Gdk.Texture:
    """A texture with the pixels of a cairo surface, for a Gtk.Picture.

    A cairo ARGB32 surface holds BGRA bytes in premultiplied alpha on a
    little-endian machine, which is exactly what `Gdk.MemoryTexture` takes.
    """
    surface.flush()
    return Gdk.MemoryTexture.new(
        surface.get_width(),
        surface.get_height(),
        Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        GLib.Bytes.new(bytes(surface.get_data())),
        surface.get_stride(),
    )


def draw_screen_area(
    surface: cairo.ImageSurface, fx: float, fy: float, dark: bool = True
) -> None:
    """Dim what the monitor does not show of a preview and outline the band it does.

    The band is centered and takes fx * width by fy * height of the picture,
    which is where `geo.visible_fraction` puts the part of a square wallpaper
    that picture-options "zoom" shows on a screen. One for both fractions means
    that the whole picture is visible, so only the outline at its border is left.
    """
    width = surface.get_width()
    height = surface.get_height()
    band_width = min(max(fx, 0.0), 1.0) * width
    band_height = min(max(fy, 0.0), 1.0) * height
    left = (width - band_width) / 2.0
    top = (height - band_height) / 2.0
    right = left + band_width
    bottom = top + band_height

    ctx = cairo.Context(surface)

    # Everything outside the band.
    ctx.set_source_rgba(0.0, 0.0, 0.0, SCREEN_AREA_DIM)
    for rect in (
        (0.0, 0.0, width, top),
        (0.0, bottom, width, height - bottom),
        (0.0, top, left, band_height),
        (right, top, width - right, band_height),
    ):
        ctx.rectangle(*rect)
    ctx.fill()

    # The band, dashed and inset by half its line, so the line stays inside.
    if dark:
        ctx.set_source_rgba(1.0, 1.0, 1.0, SCREEN_AREA_ALPHA)
    else:
        ctx.set_source_rgba(*SCREEN_AREA_LIGHT, SCREEN_AREA_ALPHA)
    ctx.set_line_width(SCREEN_AREA_WIDTH)
    ctx.set_dash(SCREEN_AREA_DASH)
    inset = SCREEN_AREA_WIDTH / 2.0
    ctx.rectangle(
        left + inset,
        top + inset,
        band_width - SCREEN_AREA_WIDTH,
        band_height - SCREEN_AREA_WIDTH,
    )
    ctx.stroke()
    ctx.set_dash(())
    surface.flush()
