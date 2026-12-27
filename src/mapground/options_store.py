# options_store.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The remembered options of the preview page, between GSettings and RenderOptions.

The keys are the keys of data/io.github.Githopp.Mapground.gschema.xml. Reading
is forgiving: a value that is missing or wrong falls back to the default of the
schema, a number is clamped into its range, the angle is taken modulo 360 and
the custom palette keeps its two to six valid colors, so the preview page always
gets options that it can draw.
"""

import math
from dataclasses import dataclass, replace
from typing import Mapping

from gi.repository import Gio, GLib

from .contours import DEFAULT_LINE_COUNT, DEFAULT_SMOOTHING
from .palettes import (
    DEFAULT_DARK_TONE,
    DEFAULT_LIGHT_TONE,
    DEFAULT_WATER_COLOR,
    PRESETS,
    ColorMode,
    Palette,
    parse_hex,
    preset,
    to_hex,
)
from .render import RenderOptions, Style
from .wallpaper import FORMATS

#: The palette id of the palette that the user picks the colors of.
CUSTOM_ID = 'custom'
#: The colors of the custom palette when the settings hold none that work.
DEFAULT_CUSTOM_COLORS = ('#c9a03c', '#3ead82', '#16a6be')
#: The bounds of the line count slider, as in the schema.
LINE_COUNT_RANGE = (5, 60)
#: The bounds of the smoothing slider, as in the schema.
SMOOTHING_RANGE = (0.0, 1.0)
#: The bounds of the two background tone sliders, as in the schema.
TONE_RANGE = (0.0, 1.0)

#: The palette id of a settings value that names no palette.
FALLBACK_PALETTE_ID = 'lab'
#: The format of a settings value that names no wallpaper format.
FALLBACK_FORMAT = 'svg'
#: The two water color modes of the schema: the palette, or one color of its own.
WATER_MODE_PALETTE = 'palette'
WATER_MODE_CUSTOM = 'custom'

#: A custom palette has 2 to 6 colors.
MIN_CUSTOM_COLORS = 2
MAX_CUSTOM_COLORS = 6

#: Every key with the type of its GLib.Variant, in the order of `save`.
_KEYS = (
    ('style', 's'),
    ('palette', 's'),
    ('custom-colors', 'as'),
    ('color-mode', 's'),
    ('angle', 'd'),
    ('line-count', 'i'),
    ('smoothing', 'd'),
    ('peaks', 'b'),
    ('index-lines', 'b'),
    ('fade', 'b'),
    ('water', 'b'),
    ('water-fill', 'b'),
    ('water-color-mode', 's'),
    ('water-color', 's'),
    ('light-tone', 'd'),
    ('dark-tone', 'd'),
    ('format', 's'),
    ('show-screen-area', 'b'),
)

_STYLES = {style.value: style for style in Style}
_COLOR_MODES = {color_mode.value: color_mode for color_mode in ColorMode}
_PALETTE_IDS = frozenset(palette.id for palette in PRESETS)


@dataclass(frozen=True)
class StoredOptions:
    """The options that the app remembers: what it draws and how it saves it."""

    options: RenderOptions
    palette_id: str
    custom_colors: tuple[str, ...]
    water_custom_color: str
    fmt: str
    show_screen_area: bool


def from_values(values: Mapping[str, object]) -> StoredOptions:
    """The options of the settings values; a missing or invalid value takes the default."""
    custom_colors = _custom_colors(values.get('custom-colors'))
    palette_id = _palette_id(values.get('palette'))
    water_custom_color = _water_color(values.get('water-color'))
    options = RenderOptions(
        style=_STYLES.get(_text(values.get('style')), Style.CONTOURS),
        palette=_palette(palette_id, custom_colors),
        color_mode=_COLOR_MODES.get(_text(values.get('color-mode')), ColorMode.HEIGHT),
        angle_deg=_angle(values.get('angle')),
        line_count=_clamped_int(
            values.get('line-count'), LINE_COUNT_RANGE, DEFAULT_LINE_COUNT
        ),
        smoothing=_clamped_float(
            values.get('smoothing'), SMOOTHING_RANGE, DEFAULT_SMOOTHING
        ),
        peaks=_flag(values.get('peaks'), True),
        index_lines=_flag(values.get('index-lines'), False),
        fade=_flag(values.get('fade'), True),
        water=_flag(values.get('water'), True),
        water_fill=_flag(values.get('water-fill'), False),
        light_tone=_clamped_float(
            values.get('light-tone'), TONE_RANGE, DEFAULT_LIGHT_TONE
        ),
        dark_tone=_clamped_float(
            values.get('dark-tone'), TONE_RANGE, DEFAULT_DARK_TONE
        ),
        # A mode other than custom leaves the water in the colors of the palette.
        water_color=(
            water_custom_color
            if _text(values.get('water-color-mode')) == WATER_MODE_CUSTOM
            else None
        ),
    )
    return StoredOptions(
        options=options,
        palette_id=palette_id,
        custom_colors=custom_colors,
        water_custom_color=water_custom_color,
        fmt=_format(values.get('format')),
        show_screen_area=_flag(values.get('show-screen-area'), True),
    )


def to_values(stored: StoredOptions) -> dict[str, object]:
    """The settings values of the options, as plain Python values."""
    options = stored.options
    return {
        'style': options.style.value,
        'palette': stored.palette_id,
        'custom-colors': list(stored.custom_colors),
        'color-mode': options.color_mode.value,
        'angle': float(options.angle_deg),
        'line-count': int(options.line_count),
        'smoothing': float(options.smoothing),
        'peaks': options.peaks,
        'index-lines': options.index_lines,
        'fade': options.fade,
        'water': options.water,
        'water-fill': options.water_fill,
        'water-color-mode': (
            WATER_MODE_CUSTOM
            if options.water_color is not None
            else WATER_MODE_PALETTE
        ),
        'water-color': stored.water_custom_color,
        'light-tone': float(options.light_tone),
        'dark-tone': float(options.dark_tone),
        'format': stored.fmt,
        'show-screen-area': stored.show_screen_area,
    }


def with_choice(stored: StoredOptions, style: Style, palette_id: str) -> StoredOptions:
    """The remembered options with the style and palette of the clicked gallery entry."""
    chosen = _palette_id(palette_id)
    return replace(
        stored,
        options=replace(
            stored.options,
            style=style,
            palette=_palette(chosen, stored.custom_colors),
        ),
        palette_id=chosen,
    )


def with_palette(stored: StoredOptions, palette_id: str) -> StoredOptions:
    """The remembered options with another palette picked on the preview page.

    The custom palette starts as a copy of the palette that it replaces, so the
    user adjusts the colors that are on the screen. The copy takes the place of
    the custom colors of before.
    """
    chosen = _palette_id(palette_id)
    custom_colors = stored.custom_colors
    if chosen == CUSTOM_ID:
        custom_colors = stored.options.palette.stops
    return replace(
        stored,
        options=replace(stored.options, palette=_palette(chosen, custom_colors)),
        palette_id=chosen,
        custom_colors=custom_colors,
    )


def load(settings: Gio.Settings) -> StoredOptions:
    """The remembered options of the settings, read key by key."""
    return from_values(
        {key: settings.get_value(key).unpack() for key, _type in _KEYS}
    )


def save(settings: Gio.Settings, stored: StoredOptions) -> None:
    """Write every key of the options into the settings."""
    values = to_values(stored)
    for key, type_string in _KEYS:
        settings.set_value(key, GLib.Variant(type_string, values[key]))


def _palette(palette_id: str, custom_colors: tuple[str, ...]) -> Palette:
    """The palette of an id: a preset, or the custom colors."""
    if palette_id == CUSTOM_ID:
        return Palette.custom(list(custom_colors))
    return preset(palette_id)


def _palette_id(value: object) -> str:
    """The palette id of the value: a preset id, CUSTOM_ID or the fallback."""
    text = _text(value)
    if text == CUSTOM_ID or text in _PALETTE_IDS:
        return text
    return FALLBACK_PALETTE_ID


def _format(value: object) -> str:
    """The wallpaper format of the value, or the fallback."""
    text = _text(value)
    return text if text in FORMATS else FALLBACK_FORMAT


def _custom_colors(value: object) -> tuple[str, ...]:
    """The valid colors of the value as '#rrggbb', at most six.

    Fewer than two valid colors leave nothing to draw a gradient with, so the
    defaults come back instead.
    """
    colors = []
    for entry in value if isinstance(value, (list, tuple)) else ():
        try:
            colors.append(to_hex(parse_hex(entry)))
        except (TypeError, ValueError):
            continue
    colors = colors[:MAX_CUSTOM_COLORS]
    return tuple(colors) if len(colors) >= MIN_CUSTOM_COLORS else DEFAULT_CUSTOM_COLORS


def _water_color(value: object) -> str:
    """The water color of the value as '#rrggbb', or the default for a bad one."""
    try:
        return to_hex(parse_hex(value))
    except (TypeError, ValueError):
        return DEFAULT_WATER_COLOR


def _angle(value: object) -> float:
    """The angle in degrees, taken modulo 360, or 0 for a non-number."""
    number = _number(value)
    return 0.0 if number is None else number % 360.0


def _clamped_int(value: object, bounds: tuple[int, int], default: int) -> int:
    """The value rounded and clamped into the bounds, or the default for a non-number."""
    number = _number(value)
    if number is None:
        return default
    low, high = bounds
    return min(max(round(number), low), high)


def _clamped_float(value: object, bounds: tuple[float, float], default: float) -> float:
    """The value clamped into the bounds, or the default for a non-number."""
    number = _number(value)
    if number is None:
        return default
    low, high = bounds
    return min(max(number, low), high)


def _flag(value: object, default: bool) -> bool:
    """The value when it is a bool, else the default."""
    return value if isinstance(value, bool) else default


def _number(value: object) -> float | None:
    """The value as a finite number, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: object) -> str:
    """The value when it is a string, else ''."""
    return value if isinstance(value, str) else ''
