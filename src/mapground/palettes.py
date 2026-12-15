# palettes.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Palettes, gradients and the position angle.

A palette is a short list of sRGB stops. `sample` spaces the stops evenly and
mixes neighbours in OKLab, so a gradient is even in perceived lightness.
`angle_t` places the same kind of gradient along an angle for the position
color mode, `angle_gradient_endpoints` gives the cairo endpoints to draw it.
`background_color` mixes the two ends of the background tone of a variant.
All colors are (r, g, b) tuples of floats in 0..1, in sRGB.
"""

import math
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

# The background of the dark wallpaper, sampled from the reference images.
DARK_BACKGROUND = '#1e1e1e'
# The GNOME light background; light palettes are made dark enough for it.
LIGHT_BACKGROUND = '#f6f5f4'
# The ends of the background tone of each variant; 0 to 1 mixes them.
SEPIA_BACKGROUND = '#e6d7b9'  # light tone 0: old map paper
WHITE_BACKGROUND = '#ffffff'  # light tone 1
GREY_BACKGROUND = '#3c3c3c'  # dark tone 0
BLACK_BACKGROUND = '#000000'  # dark tone 1
# The tone of a fresh picture: soft paper for light, the reference grey for dark.
DEFAULT_LIGHT_TONE = 0.25
DEFAULT_DARK_TONE = 0.5  # gives exactly #1e1e1e
# The water color of a fresh picture when the water does not follow the palette.
DEFAULT_WATER_COLOR = '#62a0ea'  # GNOME blue
# Height mode groups the contour segments into this many color bins.
COLOR_BINS = 32
# A light palette lowers the lightness of every stop to at most this value.
_LIGHT_MAX_LIGHTNESS = 0.58


class ColorMode(Enum):
    """What the gradient is applied to."""

    HEIGHT = 'height'
    ANGLE = 'angle'


@dataclass(frozen=True)
class Palette:
    """A named gradient of hex stops, from the low (start) to the high (end)."""

    id: str
    name: str
    stops: tuple[str, ...]

    @staticmethod
    def custom(stops: list[str]) -> 'Palette':
        """A palette of 2 to 6 hex colors, with the fixed id and name."""
        if not 2 <= len(stops) <= 6:
            raise ValueError(f'a palette needs 2 to 6 stops, got {len(stops)}')
        colors = [parse_hex(stop) for stop in stops]
        return Palette(
            id='custom',
            name='Custom',
            stops=tuple(to_hex(color) for color in colors),
        )


# In gallery order: Lab and Seminar are the palettes of the reference images.
PRESETS: tuple[Palette, ...] = (
    Palette('lab', 'Lab', ('#c9a03c', '#3ead82', '#16a6be', '#1e6fa6')),
    Palette('seminar', 'Seminar', ('#a84c37', '#b94165', '#8928b6')),
    Palette('aurora', 'Aurora', ('#2ec27e', '#26a1b8', '#3584e4', '#9141ac')),
    Palette('ember', 'Ember', ('#a51d2d', '#e66100', '#f6d32d')),
    Palette('glacier', 'Glacier', ('#1a5fb4', '#62a0ea', '#c0e4f6')),
    Palette('mono', 'Mono', ('#77767b', '#c0bfbc', '#f6f5f4')),
)

_HEX_DIGITS = frozenset('0123456789abcdefABCDEF')


def preset(palette_id: str) -> Palette:
    """The preset with this id; KeyError when there is none."""
    for palette in PRESETS:
        if palette.id == palette_id:
            return palette
    raise KeyError(palette_id)


def parse_hex(color: str) -> tuple[float, float, float]:
    """Parse '#rrggbb' or 'rrggbb', in any case, into sRGB floats."""
    text = color[1:] if isinstance(color, str) and color.startswith('#') else color
    if not isinstance(text, str) or len(text) != 6 or any(
        digit not in _HEX_DIGITS for digit in text
    ):
        raise ValueError(f'not a hex color: {color!r}')
    return (
        int(text[0:2], 16) / 255,
        int(text[2:4], 16) / 255,
        int(text[4:6], 16) / 255,
    )


def to_hex(rgb) -> str:
    """Format an sRGB color as '#rrggbb', clamped to 0..1."""
    return '#' + ''.join(f'{round(_clamp(channel) * 255):02x}' for channel in rgb)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    """Keep value within low..high."""
    return low if value < low else high if value > high else value


def background_color(dark: bool, tone: float) -> str:
    """The background of a variant at a tone from 0 to 1, as '#rrggbb'.

    The light variant runs from sepia paper to white and the dark one from grey
    to black. The tone is clamped and the channels are mixed linearly in sRGB.
    """
    if dark:
        low, high = GREY_BACKGROUND, BLACK_BACKGROUND
    else:
        low, high = SEPIA_BACKGROUND, WHITE_BACKGROUND
    start, end = parse_hex(low), parse_hex(high)
    position = _clamp(tone)
    return to_hex(
        tuple(one + (other - one) * position for one, other in zip(start, end))
    )


def _to_linear(channel: float) -> float:
    """An sRGB channel to linear light."""
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def _to_srgb(channel: float) -> float:
    """A linear light channel to sRGB, not yet clamped."""
    if channel <= 0.0031308:
        return 12.92 * channel
    return 1.055 * channel ** (1 / 2.4) - 0.055


def srgb_to_oklab(rgb) -> tuple[float, float, float]:
    """Convert an sRGB color to OKLab."""
    red, green, blue = (_to_linear(channel) for channel in rgb)
    long = 0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue
    medium = 0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue
    short = 0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue
    long, medium, short = (
        math.copysign(abs(channel) ** (1 / 3), channel)
        for channel in (long, medium, short)
    )
    return (
        0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short,
        1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short,
        0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short,
    )


def oklab_to_srgb(lab) -> tuple[float, float, float]:
    """Convert an OKLab color to sRGB, clamped into the gamut."""
    lightness, a, b = lab
    long = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    medium = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    short = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return tuple(
        _clamp(_to_srgb(channel))
        for channel in (
            4.0767416621 * long - 3.3077115913 * medium + 0.2309699292 * short,
            -1.2684380046 * long + 2.6097574011 * medium - 0.3413193965 * short,
            -0.0041960863 * long - 0.7034186147 * medium + 1.7076147010 * short,
        )
    )


@lru_cache(maxsize=64)
def _stop_colors(stops: tuple[str, ...]) -> tuple[tuple[float, float, float], ...]:
    """The stops as sRGB colors, cached because a palette is sampled often."""
    return tuple(parse_hex(stop) for stop in stops)


@lru_cache(maxsize=64)
def _stop_labs(stops: tuple[str, ...]) -> tuple[tuple[float, float, float], ...]:
    """The stops as OKLab colors, cached like `_stop_colors`."""
    return tuple(srgb_to_oklab(color) for color in _stop_colors(stops))


def sample(palette: Palette, t: float) -> tuple[float, float, float]:
    """The color at t, 0 at the first stop and 1 at the last, mixed in OKLab."""
    colors = _stop_colors(palette.stops)
    if len(colors) == 1 or t <= 0.0:
        return colors[0]
    if t >= 1.0:
        return colors[-1]
    position = t * (len(colors) - 1)
    index = min(int(position), len(colors) - 2)
    fraction = position - index
    if fraction == 0.0:
        return colors[index]
    low, high = _stop_labs(palette.stops)[index:index + 2]
    return oklab_to_srgb(
        tuple(one + (other - one) * fraction for one, other in zip(low, high))
    )


def _check_bins(n: int) -> None:
    """Reject a bin count that cannot be used."""
    if n < 1:
        raise ValueError(f'need at least one color bin, got {n}')


def bin_colors(palette: Palette, n: int = COLOR_BINS) -> list[tuple[float, float, float]]:
    """One color per bin, sampled at the center of the bin."""
    _check_bins(n)
    return [sample(palette, (index + 0.5) / n) for index in range(n)]


def bin_index(t: float, n: int = COLOR_BINS) -> int:
    """The index of the bin that holds t, from 0 to n - 1."""
    _check_bins(n)
    return min(int(_clamp(t) * n), n - 1)


def light_color(color: str) -> str:
    """The hex color with its lightness capped for the light paper, as '#rrggbb'."""
    lightness, a, b = srgb_to_oklab(parse_hex(color))
    return to_hex(oklab_to_srgb((min(lightness, _LIGHT_MAX_LIGHTNESS), a, b)))


def light_variant(palette: Palette) -> Palette:
    """The palette for the light background: same hues, lighter than they look."""
    return Palette(
        id=f'{palette.id}-light',
        name=palette.name,
        stops=tuple(light_color(stop) for stop in palette.stops),
    )


def _as_rgb(color) -> tuple[float, float, float]:
    """An sRGB color from a hex string or from an (r, g, b) triple."""
    if isinstance(color, str):
        return parse_hex(color)
    return tuple(float(channel) for channel in color)


def _luminance(color) -> float:
    """The relative luminance of an sRGB color, as WCAG 2 defines it."""
    red, green, blue = (_to_linear(channel) for channel in _as_rgb(color))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(a, b) -> float:
    """The WCAG 2 contrast ratio of two sRGB colors, hex strings or triples."""
    first, second = _luminance(a), _luminance(b)
    if first < second:
        first, second = second, first
    return (first + 0.05) / (second + 0.05)


def fade_alpha(
    t: float,
    enabled: bool,
    low: float = 0.0,
    high: float = 0.5,
    min_alpha: float = 0.08,
) -> float:
    """The line opacity at t: lines fade out at low elevation when enabled."""
    if not enabled:
        return 1.0
    if high <= low:
        return 1.0 if t >= high else min_alpha
    u = _clamp((t - low) / (high - low))
    return min_alpha + (1.0 - min_alpha) * u * u * (3.0 - 2.0 * u)


def _angle_axis(angle_deg: float) -> tuple[float, float, float, float]:
    """The projection of an angle: (a, b, span, low) with p = a * x + b * y.

    y points down, so the direction of the angle is (cos, -sin); the four
    corners of the unit square project to low..low + span.
    """
    radians = math.radians(angle_deg)
    a = math.cos(radians)
    b = -math.sin(radians)
    # Snap the cardinal angles, so that the edges of the square are exact.
    a = 0.0 if abs(a) < 1e-12 else a
    b = 0.0 if abs(b) < 1e-12 else b
    return a, b, abs(a) + abs(b), min(a, 0.0) + min(b, 0.0)


def angle_t(x, y, angle_deg: float):
    """The position of x, y along the angle, 0..1 over the unit square.

    x and y are normalized, y pointing down. 0° runs from the left edge to the
    right edge and 90° from the bottom edge to the top edge, so the angle is
    counted counter-clockwise as it is seen on the screen. Floats and numpy
    arrays work alike.
    """
    a, b, span, low = _angle_axis(angle_deg)
    return (a * x + b * y - low) / span


def angle_gradient_endpoints(
    angle_deg: float,
    size: float,
) -> tuple[float, float, float, float]:
    """Cairo endpoints (x0, y0, x1, y1) for the gradient of `angle_t`.

    The gradient covers a size × size image: it is transparent at t = 0 at
    (x0, y0) and full at t = 1 at (x1, y1).
    """
    a, b, span, low = _angle_axis(angle_deg)
    x0 = low * size * a
    y0 = low * size * b
    return (x0, y0, x0 + size * span * a, y0 + size * span * b)
