# test_options_store.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the remembered options.

The settings tests compile the real schema file into tmp_path and use a memory
backend, so they check the schema and the module against each other without
reading or writing the settings of the user.
"""

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from gi.repository import Gio

from mapground.contours import DEFAULT_LINE_COUNT, DEFAULT_SMOOTHING
from mapground.options_store import (
    CUSTOM_ID,
    DEFAULT_CUSTOM_COLORS,
    LINE_COUNT_RANGE,
    SMOOTHING_RANGE,
    TONE_RANGE,
    StoredOptions,
    from_values,
    load,
    save,
    to_values,
    with_choice,
    with_palette,
)
from mapground.palettes import (
    DEFAULT_DARK_TONE,
    DEFAULT_LIGHT_TONE,
    DEFAULT_WATER_COLOR,
    PRESETS,
    ColorMode,
    Palette,
    preset,
)
from mapground.render import RenderOptions, Style
from mapground.wallpaper import FORMATS

APP_ID = 'io.github.Githopp.Mapground'
SCHEMA_FILE = Path(__file__).resolve().parent.parent / 'data' / f'{APP_ID}.gschema.xml'


def app_settings(folder: Path) -> Gio.Settings:
    """A settings object for the app schema, compiled from the schema file."""
    compiler = shutil.which('glib-compile-schemas')
    if compiler is None:
        pytest.skip('glib-compile-schemas is not installed')

    shutil.copy(SCHEMA_FILE, folder / SCHEMA_FILE.name)
    subprocess.run([compiler, str(folder)], check=True, capture_output=True)
    source = Gio.SettingsSchemaSource.new_from_directory(str(folder), None, False)
    schema = source.lookup(APP_ID, True)
    return Gio.Settings.new_full(schema, Gio.memory_settings_backend_new(), None)


def test_defaults_from_an_empty_mapping():
    remembered = from_values({})

    assert remembered.options == RenderOptions()
    assert remembered.palette_id == PRESETS[0].id
    assert remembered.custom_colors == DEFAULT_CUSTOM_COLORS
    assert remembered.water_custom_color == DEFAULT_WATER_COLOR
    assert remembered.options.water_color is None
    assert remembered.fmt == 'svg'
    assert remembered.show_screen_area is True


def test_the_module_defaults_are_the_schema_defaults():
    assert DEFAULT_LINE_COUNT == 25
    assert DEFAULT_SMOOTHING == 0.6
    assert DEFAULT_LIGHT_TONE == 0.25
    assert DEFAULT_DARK_TONE == 0.5
    assert LINE_COUNT_RANGE == (5, 60)
    assert SMOOTHING_RANGE == (0.0, 1.0)
    assert TONE_RANGE == (0.0, 1.0)
    assert RenderOptions().line_count == DEFAULT_LINE_COUNT
    assert RenderOptions().smoothing == DEFAULT_SMOOTHING
    assert RenderOptions().light_tone == DEFAULT_LIGHT_TONE
    assert RenderOptions().dark_tone == DEFAULT_DARK_TONE
    assert RenderOptions().water_color is None
    assert DEFAULT_WATER_COLOR == '#62a0ea'
    assert 'svg' in FORMATS


def test_the_schema_carries_the_tone_defaults(tmp_path):
    settings = app_settings(tmp_path)

    for key, default in (('light-tone', DEFAULT_LIGHT_TONE), ('dark-tone', DEFAULT_DARK_TONE)):
        assert settings.get_value(key).unpack() == default


def test_the_schema_carries_the_water_color_defaults(tmp_path):
    settings = app_settings(tmp_path)

    assert settings.get_value('water-color-mode').unpack() == 'palette'
    assert settings.get_value('water-color').unpack() == DEFAULT_WATER_COLOR


def test_the_schema_leaves_the_water_unfilled(tmp_path):
    settings = app_settings(tmp_path)

    assert settings.get_value('water-fill').unpack() is RenderOptions().water_fill is False


@pytest.mark.parametrize(
    'remembered',
    [
        from_values({}),
        StoredOptions(
            options=RenderOptions(
                style=Style.STREETS,
                palette=preset('seminar'),
                color_mode=ColorMode.HEIGHT,
                line_count=12,
                smoothing=0.9,
                peaks=False,
                fade=False,
                light_tone=0.0,
                dark_tone=0.9,
            ),
            palette_id='seminar',
            custom_colors=DEFAULT_CUSTOM_COLORS,
            water_custom_color='#123456',
            fmt='png',
            show_screen_area=False,
        ),
        StoredOptions(
            options=RenderOptions(
                style=Style.COMBINED,
                palette=Palette.custom(['#c9a03c', '#16a6be']),
                color_mode=ColorMode.ANGLE,
                angle_deg=135.0,
                line_count=LINE_COUNT_RANGE[1],
                smoothing=SMOOTHING_RANGE[0],
                index_lines=True,
                water=False,
                dark_tone=1.0,
            ),
            palette_id=CUSTOM_ID,
            custom_colors=('#c9a03c', '#16a6be'),
            water_custom_color=DEFAULT_WATER_COLOR,
            fmt='jxl',
            show_screen_area=True,
        ),
        StoredOptions(
            options=RenderOptions(
                style=Style.STREETS,
                palette=preset('glacier'),
                color_mode=ColorMode.ANGLE,
                angle_deg=270.0,
                water_color='#ff0000',
                water_fill=True,
                light_tone=1.0,
            ),
            palette_id='glacier',
            custom_colors=('#c9a03c', '#16a6be'),
            water_custom_color='#ff0000',
            fmt='svg',
            show_screen_area=True,
        ),
    ],
)
def test_round_trip(remembered):
    assert from_values(to_values(remembered)) == remembered


def test_to_values_are_plain_python_values():
    values = to_values(from_values({}))

    assert list(values) == [
        'style',
        'palette',
        'custom-colors',
        'color-mode',
        'angle',
        'line-count',
        'smoothing',
        'peaks',
        'index-lines',
        'fade',
        'water',
        'water-fill',
        'water-color-mode',
        'water-color',
        'light-tone',
        'dark-tone',
        'format',
        'show-screen-area',
    ]
    assert values['style'] == 'contours'
    assert values['custom-colors'] == list(DEFAULT_CUSTOM_COLORS)
    assert values['water-color-mode'] == 'palette'
    assert values['water-color'] == DEFAULT_WATER_COLOR
    assert isinstance(values['angle'], float)
    assert isinstance(values['line-count'], int)
    assert isinstance(values['format'], str)


def test_invalid_values_fall_back():
    remembered = from_values(
        {
            'style': 'nope',
            'palette': 'nope',
            'color-mode': 'nope',
            'angle': 725,
            'line-count': 999,
            'smoothing': -1,
            'peaks': 'yes',
            'index-lines': None,
            'fade': 1,
            'water': 'no',
            'water-fill': 'yes',
            'water-color-mode': 'nope',
            'water-color': 'red',
            'light-tone': 'sepia',
            'dark-tone': None,
            'format': 'gif',
            'show-screen-area': 'yes',
            'custom-colors': 'junk',
        }
    )

    assert remembered.options.style is Style.CONTOURS
    assert remembered.palette_id == 'lab'
    assert remembered.options.palette == preset('lab')
    assert remembered.options.color_mode is ColorMode.HEIGHT
    assert remembered.options.angle_deg == 5.0
    assert remembered.options.line_count == LINE_COUNT_RANGE[1]
    assert remembered.options.smoothing == SMOOTHING_RANGE[0]
    assert remembered.options.peaks is True
    assert remembered.options.index_lines is False
    assert remembered.options.fade is True
    assert remembered.options.water is True
    assert remembered.options.water_fill is False
    assert remembered.options.water_color is None
    assert remembered.water_custom_color == DEFAULT_WATER_COLOR
    assert remembered.options.light_tone == DEFAULT_LIGHT_TONE
    assert remembered.options.dark_tone == DEFAULT_DARK_TONE
    assert remembered.custom_colors == DEFAULT_CUSTOM_COLORS
    assert remembered.fmt == 'svg'
    assert remembered.show_screen_area is True


def test_numbers_are_clamped_and_the_angle_wraps():
    remembered = from_values(
        {'line-count': 1, 'smoothing': 7.5, 'angle': 359.5}
    )
    assert remembered.options.line_count == LINE_COUNT_RANGE[0]
    assert remembered.options.smoothing == SMOOTHING_RANGE[1]
    assert remembered.options.angle_deg == pytest.approx(359.5)

    assert from_values({'angle': 360}).options.angle_deg == 0.0
    assert from_values({'angle': -90}).options.angle_deg == 270.0
    assert from_values({'line-count': 5.4}).options.line_count == 5
    assert from_values({'line-count': 25.6}).options.line_count == 26


def test_the_tones_are_clamped_and_kept():
    assert from_values({'light-tone': -1}).options.light_tone == TONE_RANGE[0]
    assert from_values({'dark-tone': 2}).options.dark_tone == TONE_RANGE[1]
    assert from_values({'light-tone': 0.4}).options.light_tone == pytest.approx(0.4)
    assert from_values({'dark-tone': 0}).options.dark_tone == 0.0


def test_one_custom_color_falls_back_to_the_defaults():
    remembered = from_values(
        {'palette': CUSTOM_ID, 'custom-colors': ['#123456', 'junk', 'nope']}
    )

    assert remembered.palette_id == CUSTOM_ID
    assert remembered.custom_colors == DEFAULT_CUSTOM_COLORS
    assert remembered.options.palette == Palette.custom(list(DEFAULT_CUSTOM_COLORS))


def test_custom_colors_keep_the_valid_ones_and_stop_at_six():
    remembered = from_values(
        {
            'palette': CUSTOM_ID,
            'custom-colors': [
                '#AA0000',
                'junk',
                '#00ff00',
                'bad',
                '#0000FF',
                '#abcdef',
                '#fedcba',
                '#123123',
                '#ffffff',
            ],
        }
    )

    assert remembered.custom_colors == (
        '#aa0000',
        '#00ff00',
        '#0000ff',
        '#abcdef',
        '#fedcba',
        '#123123',
    )
    assert remembered.options.palette == Palette.custom(list(remembered.custom_colors))


def test_custom_colors_are_remembered_for_a_preset():
    remembered = from_values({'palette': 'mono', 'custom-colors': ['#123456', '#abcdef']})

    assert remembered.palette_id == 'mono'
    assert remembered.options.palette == preset('mono')
    assert remembered.custom_colors == ('#123456', '#abcdef')


def test_a_custom_water_color_becomes_the_water_color():
    remembered = from_values({'water-color-mode': 'custom', 'water-color': '#FF0000'})

    assert remembered.water_custom_color == '#ff0000'
    assert remembered.options.water_color == '#ff0000'


def test_the_palette_mode_leaves_the_water_to_the_palette():
    """The palette mode draws by height, but the picked color stays remembered."""
    remembered = from_values({'water-color-mode': 'palette', 'water-color': '#123456'})

    assert remembered.options.water_color is None
    assert remembered.water_custom_color == '#123456'


def test_an_invalid_water_color_falls_back_to_the_default():
    for bad in ('red', '#12345', '#1234567', None, 42, ['#123456']):
        remembered = from_values({'water-color-mode': 'custom', 'water-color': bad})

        assert remembered.water_custom_color == DEFAULT_WATER_COLOR
        assert remembered.options.water_color == DEFAULT_WATER_COLOR


def test_with_choice_keeps_the_water_color():
    remembered = from_values({'water-color-mode': 'custom', 'water-color': '#123456'})
    chosen = with_choice(remembered, Style.STREETS, 'ember')

    assert chosen.options.water_color == '#123456'
    assert chosen.water_custom_color == '#123456'


def test_with_choice_takes_a_preset():
    remembered = from_values(
        {'style': 'streets', 'palette': CUSTOM_ID, 'custom-colors': ['#123456', '#abcdef']}
    )
    chosen = with_choice(remembered, Style.COMBINED, 'seminar')

    assert chosen.options.style is Style.COMBINED
    assert chosen.options.palette == preset('seminar')
    assert chosen.palette_id == 'seminar'
    assert chosen.custom_colors == ('#123456', '#abcdef')
    assert chosen.fmt == remembered.fmt
    assert chosen.show_screen_area == remembered.show_screen_area
    assert remembered.options.style is Style.STREETS


def test_with_choice_takes_the_custom_colors():
    remembered = from_values(
        {'palette': 'lab', 'custom-colors': ['#123456', '#abcdef', '#fedcba']}
    )
    chosen = with_choice(remembered, Style.CONTOURS, CUSTOM_ID)

    assert chosen.palette_id == CUSTOM_ID
    assert chosen.options.palette == Palette.custom(
        ['#123456', '#abcdef', '#fedcba']
    )
    assert chosen.options.style is Style.CONTOURS


def test_with_choice_falls_back_on_an_unknown_palette():
    remembered = from_values({})
    chosen = with_choice(remembered, Style.STREETS, 'nope')

    assert chosen.palette_id == 'lab'
    assert chosen.options.palette == preset('lab')


@pytest.mark.parametrize('before', PRESETS, ids=lambda palette: palette.id)
def test_with_palette_starts_custom_from_the_palette_before(before):
    remembered = from_values(
        {'palette': before.id, 'custom-colors': ['#123456', '#abcdef']}
    )
    chosen = with_palette(remembered, CUSTOM_ID)

    assert chosen.palette_id == CUSTOM_ID
    assert chosen.custom_colors == before.stops
    assert chosen.options.palette == Palette.custom(list(before.stops))
    # The same stops draw the same picture, so the page skips the render.
    assert chosen.options.palette.stops == remembered.options.palette.stops
    # The copy survives a restart.
    assert from_values(to_values(chosen)) == chosen


def test_with_palette_takes_a_preset_and_keeps_the_rest():
    remembered = from_values(
        {
            'style': 'streets',
            'palette': CUSTOM_ID,
            'custom-colors': ['#123456', '#abcdef'],
            'line-count': 40,
            'format': 'png',
        }
    )
    chosen = with_palette(remembered, 'ember')

    assert chosen.palette_id == 'ember'
    assert chosen.options == replace(remembered.options, palette=preset('ember'))
    assert chosen.custom_colors == ('#123456', '#abcdef')
    assert chosen.fmt == 'png'


def test_with_palette_keeps_the_custom_colors_when_custom_stays():
    remembered = from_values(
        {'palette': CUSTOM_ID, 'custom-colors': ['#123456', '#abcdef']}
    )

    assert with_palette(remembered, CUSTOM_ID) == remembered


def test_save_and_load_round_trip(tmp_path):
    settings = app_settings(tmp_path)
    remembered = StoredOptions(
        options=RenderOptions(
            style=Style.COMBINED,
            palette=Palette.custom(['#c9a03c', '#16a6be', '#1e6fa6']),
            color_mode=ColorMode.ANGLE,
            angle_deg=45.0,
            line_count=40,
            smoothing=0.25,
            peaks=False,
            index_lines=True,
            fade=False,
            water=False,
            water_fill=True,
            water_color='#ff0000',
        ),
        palette_id=CUSTOM_ID,
        custom_colors=('#c9a03c', '#16a6be', '#1e6fa6'),
        water_custom_color='#ff0000',
        fmt='jxl',
        show_screen_area=False,
    )

    save(settings, remembered)

    assert load(settings) == remembered
    assert {key: settings.get_value(key).unpack() for key in to_values(remembered)} == (
        to_values(remembered)
    )


def test_save_writes_the_types_of_the_schema(tmp_path):
    settings = app_settings(tmp_path)
    save(settings, from_values({}))

    keys = to_values(from_values({}))
    types = {key: settings.get_value(key).get_type_string() for key in keys}
    assert types == {
        'style': 's',
        'palette': 's',
        'custom-colors': 'as',
        'color-mode': 's',
        'angle': 'd',
        'line-count': 'i',
        'smoothing': 'd',
        'peaks': 'b',
        'index-lines': 'b',
        'fade': 'b',
        'water': 'b',
        'water-fill': 'b',
        'water-color-mode': 's',
        'water-color': 's',
        'light-tone': 'd',
        'dark-tone': 'd',
        'format': 's',
        'show-screen-area': 'b',
    }


def test_fresh_settings_hold_the_defaults(tmp_path):
    settings = app_settings(tmp_path)

    assert load(settings) == from_values({})
    assert load(settings).options == RenderOptions()
