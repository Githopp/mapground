"""Tests for palettes: hex codes, OKLab, gradients, angles and the light variant."""

import numpy as np
import pytest

from mapground.palettes import (
    BLACK_BACKGROUND,
    COLOR_BINS,
    DARK_BACKGROUND,
    DEFAULT_DARK_TONE,
    DEFAULT_LIGHT_TONE,
    DEFAULT_WATER_COLOR,
    GREY_BACKGROUND,
    LIGHT_BACKGROUND,
    PRESETS,
    SEPIA_BACKGROUND,
    WHITE_BACKGROUND,
    ColorMode,
    Palette,
    angle_gradient_endpoints,
    angle_t,
    background_color,
    bin_colors,
    bin_index,
    contrast_ratio,
    fade_alpha,
    light_color,
    light_variant,
    oklab_to_srgb,
    parse_hex,
    preset,
    sample,
    srgb_to_oklab,
    to_hex,
)

COLORS = [
    '#000000',
    '#ffffff',
    '#1e1e1e',
    '#c9a03c',
    '#a84c37',
    '#3584e4',
    '#2ec27e',
    '#f6d32d',
    '#c0e4f6',
    '#77767b',
]


def test_constants():
    assert DARK_BACKGROUND == '#1e1e1e'
    assert LIGHT_BACKGROUND == '#f6f5f4'
    assert SEPIA_BACKGROUND == '#e6d7b9'
    assert WHITE_BACKGROUND == '#ffffff'
    assert GREY_BACKGROUND == '#3c3c3c'
    assert BLACK_BACKGROUND == '#000000'
    assert DEFAULT_LIGHT_TONE == 0.25
    assert DEFAULT_DARK_TONE == 0.5
    assert DEFAULT_WATER_COLOR == '#62a0ea'
    assert DARK_BACKGROUND == background_color(True, DEFAULT_DARK_TONE)
    assert COLOR_BINS == 32
    assert ColorMode.HEIGHT.value == 'height'
    assert ColorMode.ANGLE.value == 'angle'


def test_parse_hex_accepts_the_two_forms():
    assert parse_hex('#c9a03c') == (201 / 255, 160 / 255, 60 / 255)
    assert parse_hex('c9a03c') == parse_hex('#c9a03c')
    assert parse_hex('#C9A03C') == parse_hex('#c9a03c')
    assert parse_hex('#000000') == (0.0, 0.0, 0.0)
    assert parse_hex('#ffffff') == (1.0, 1.0, 1.0)


@pytest.mark.parametrize(
    'color',
    ['', '#', 'red', '#fff', '#12345', '#1234567', '#gggggg', '##123456', '#12345g', '#-12345'],
)
def test_parse_hex_rejects_bad_colors(color):
    with pytest.raises(ValueError):
        parse_hex(color)


def test_to_hex_round_trip():
    for color in COLORS:
        assert to_hex(parse_hex(color)) == color


def test_to_hex_lowercases_and_clamps():
    assert to_hex(parse_hex('#C9A03C')) == '#c9a03c'
    assert to_hex((2.0, 0.25, -1.0)) == '#ff4000'


def test_oklab_of_white_black_and_grey():
    assert srgb_to_oklab((1.0, 1.0, 1.0)) == pytest.approx((1.0, 0.0, 0.0), abs=1e-5)
    assert srgb_to_oklab((0.0, 0.0, 0.0)) == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    lightness, a, b = srgb_to_oklab((0.5, 0.5, 0.5))
    assert lightness == pytest.approx(0.5982, abs=1e-3)
    assert (a, b) == pytest.approx((0.0, 0.0), abs=1e-6)


@pytest.mark.parametrize('color', COLORS)
def test_oklab_round_trip(color):
    rgb = parse_hex(color)
    assert oklab_to_srgb(srgb_to_oklab(rgb)) == pytest.approx(rgb, abs=1e-4)


def test_sample_returns_the_stops_exactly():
    palette = preset('lab')
    assert sample(palette, 0.0) == parse_hex(palette.stops[0])
    assert sample(palette, 1.0) == parse_hex(palette.stops[-1])


def test_sample_clamps_outside_the_range():
    palette = preset('seminar')
    assert sample(palette, -3.0) == parse_hex(palette.stops[0])
    assert sample(palette, 3.0) == parse_hex(palette.stops[-1])


def test_sample_hits_every_stop():
    for item in PRESETS:
        last = len(item.stops) - 1
        for index, stop in enumerate(item.stops):
            assert sample(item, index / last) == pytest.approx(parse_hex(stop), abs=1e-6)


def test_sample_mixes_in_oklab():
    # Mixing black and white in sRGB would give lightness 0.6, not 0.5.
    palette = Palette.custom(['#000000', '#ffffff'])
    for t in (0.25, 0.5, 0.75):
        lightness, a, b = srgb_to_oklab(sample(palette, t))
        assert lightness == pytest.approx(t, abs=1e-4)
        assert (a, b) == pytest.approx((0.0, 0.0), abs=1e-5)


def test_sample_is_the_midpoint_between_two_stops():
    palette = Palette.custom(['#1a5fb4', '#62a0ea'])
    middle = srgb_to_oklab(sample(palette, 0.5))
    low = srgb_to_oklab(parse_hex(palette.stops[0]))
    high = srgb_to_oklab(parse_hex(palette.stops[1]))
    assert middle == pytest.approx(
        tuple((one + other) / 2 for one, other in zip(low, high)), abs=2e-3
    )


def test_bin_colors_length():
    palette = preset('aurora')
    assert len(bin_colors(palette)) == COLOR_BINS
    assert len(bin_colors(palette, 7)) == 7
    assert len(bin_colors(palette, 1)) == 1


def test_bin_colors_use_the_bin_centers():
    palette = preset('aurora')
    colors = bin_colors(palette, 12)
    for index, color in enumerate(colors):
        assert color == sample(palette, (index + 0.5) / 12)


def test_bins_follow_the_gradient():
    palette = preset('ember')
    colors = bin_colors(palette)
    assert colors[0] == pytest.approx(parse_hex(palette.stops[0]), abs=0.1)
    assert colors[-1] == pytest.approx(parse_hex(palette.stops[-1]), abs=0.1)
    steps = [
        max(abs(one - other) for one, other in zip(color, next_color))
        for color, next_color in zip(colors, colors[1:])
    ]
    assert all(step > 0.0 for step in steps)
    assert max(steps) < 0.12


def test_bin_index_ends():
    assert bin_index(0.0) == 0
    assert bin_index(1.0) == COLOR_BINS - 1
    assert bin_index(-0.5) == 0
    assert bin_index(1.5) == COLOR_BINS - 1
    assert bin_index(0.0, 4) == 0
    assert bin_index(0.5, 4) == 2
    assert bin_index(1.0, 4) == 3


def test_bin_index_uses_every_bin():
    indices = [bin_index(index / 64) for index in range(65)]
    assert set(indices) == set(range(COLOR_BINS))
    assert indices == sorted(indices)


@pytest.mark.parametrize('n', [0, -1])
def test_bin_count_must_be_positive(n):
    with pytest.raises(ValueError):
        bin_colors(PRESETS[0], n)
    with pytest.raises(ValueError):
        bin_index(0.5, n)


def test_custom_palette():
    palette = Palette.custom(['#C9A03C', '1e6fa6'])
    assert palette.id == 'custom'
    assert palette.name == 'Custom'
    assert palette.stops == ('#c9a03c', '#1e6fa6')
    assert palette == Palette('custom', 'Custom', ('#c9a03c', '#1e6fa6'))


def test_custom_palette_takes_six_stops():
    assert len(Palette.custom(['#000000'] * 6).stops) == 6


@pytest.mark.parametrize(
    'stops',
    [[], ['#000000'], ['#000000'] * 7, ['#000000', 'red'], ['#000000', '#12345']],
)
def test_custom_palette_rejects_bad_stops(stops):
    with pytest.raises(ValueError):
        Palette.custom(stops)


def test_presets_are_unique_and_valid():
    assert len(PRESETS) == 6
    ids = [item.id for item in PRESETS]
    assert len(set(ids)) == len(ids)
    for item in PRESETS:
        assert item.name
        assert 2 <= len(item.stops) <= 6
        for stop in item.stops:
            assert to_hex(parse_hex(stop)) == stop


def test_presets_are_the_spec_colors():
    assert [item.id for item in PRESETS] == [
        'lab',
        'seminar',
        'aurora',
        'ember',
        'glacier',
        'mono',
    ]
    assert preset('lab').stops == ('#c9a03c', '#3ead82', '#16a6be', '#1e6fa6')
    assert preset('seminar').stops == ('#a84c37', '#b94165', '#8928b6')
    assert preset('aurora').stops == ('#2ec27e', '#26a1b8', '#3584e4', '#9141ac')
    assert preset('ember').stops == ('#a51d2d', '#e66100', '#f6d32d')
    assert preset('glacier').stops == ('#1a5fb4', '#62a0ea', '#c0e4f6')
    assert preset('mono').stops == ('#77767b', '#c0bfbc', '#f6f5f4')


def test_preset_of_an_unknown_id():
    with pytest.raises(KeyError):
        preset('nope')


@pytest.mark.parametrize('item', PRESETS, ids=[item.id for item in PRESETS])
def test_light_variant_is_readable(item):
    variant = light_variant(item)
    assert variant.id == f'{item.id}-light'
    assert variant.name == item.name
    assert len(variant.stops) == len(item.stops)
    floor = 2.0 if item.id == 'mono' else 3.0
    for stop in variant.stops:
        assert contrast_ratio(parse_hex(stop), parse_hex(LIGHT_BACKGROUND)) >= floor


@pytest.mark.parametrize(
    'item',
    [item for item in PRESETS if item.id != 'mono'],
    ids=[item.id for item in PRESETS if item.id != 'mono'],
)
def test_light_variant_stays_readable_on_sepia(item):
    """The light picture starts on sepia, the darkest light background."""
    sepia = background_color(False, 0.0)
    for stop in light_variant(item).stops:
        assert contrast_ratio(parse_hex(stop), parse_hex(sepia)) >= 2.5


def test_light_variant_lowers_the_lightness():
    for item in PRESETS:
        for stop in light_variant(item).stops:
            assert srgb_to_oklab(parse_hex(stop))[0] <= 0.62


def test_light_color_caps_a_light_color():
    assert srgb_to_oklab(parse_hex('#c0e4f6'))[0] > 0.58
    assert light_color('#c0e4f6') == '#5f8090'
    assert srgb_to_oklab(parse_hex(light_color('#c0e4f6')))[0] == pytest.approx(
        0.58, abs=0.01
    )


def test_light_color_leaves_a_dark_color():
    assert srgb_to_oklab(parse_hex('#1a5fb4'))[0] < 0.58
    assert light_color('#1a5fb4') == '#1a5fb4'


def test_light_variant_caps_the_lightness_with_the_rule_of_light_color():
    """The variant is exactly what the rule of light_color gives for every stop."""
    for item in PRESETS:
        expected = []
        for stop in item.stops:
            lightness, a, b = srgb_to_oklab(parse_hex(stop))
            expected.append(to_hex(oklab_to_srgb((min(lightness, 0.58), a, b))))
        assert light_variant(item).stops == tuple(expected)
        assert light_variant(item).stops == tuple(
            light_color(stop) for stop in item.stops
        )


def test_contrast_ratio_of_black_and_white():
    assert contrast_ratio('#000000', '#ffffff') == pytest.approx(21.0, abs=1e-6)
    assert contrast_ratio('#ffffff', '#000000') == pytest.approx(21.0, abs=1e-6)
    assert contrast_ratio('#1e1e1e', '#1e1e1e') == pytest.approx(1.0)
    assert contrast_ratio(parse_hex('#000000'), (1.0, 1.0, 1.0)) == pytest.approx(21.0, abs=1e-6)


def test_background_color_at_the_ends_of_both_ranges():
    assert background_color(False, 0.0) == SEPIA_BACKGROUND
    assert background_color(False, 1.0) == WHITE_BACKGROUND
    assert background_color(True, 0.0) == GREY_BACKGROUND
    assert background_color(True, 1.0) == BLACK_BACKGROUND


def test_background_color_of_the_default_dark_tone():
    assert background_color(True, DEFAULT_DARK_TONE) == '#1e1e1e'
    assert DARK_BACKGROUND == background_color(True, DEFAULT_DARK_TONE)


def test_background_color_clamps_the_tone():
    for dark in (False, True):
        assert background_color(dark, -2.0) == background_color(dark, 0.0)
        assert background_color(dark, 4.0) == background_color(dark, 1.0)


@pytest.mark.parametrize('dark', [False, True])
def test_background_color_mixes_the_ends_linearly(dark):
    low = parse_hex(GREY_BACKGROUND if dark else SEPIA_BACKGROUND)
    high = parse_hex(BLACK_BACKGROUND if dark else WHITE_BACKGROUND)
    for tone in (0.0, DEFAULT_LIGHT_TONE, 0.5, 0.75, 1.0):
        mixed = parse_hex(background_color(dark, tone))
        assert mixed == pytest.approx(
            [one + (other - one) * tone for one, other in zip(low, high)],
            abs=0.5 / 255,
        )


def test_fade_alpha_ends():
    assert fade_alpha(0.0, True) == pytest.approx(0.08)
    assert fade_alpha(-1.0, True) == pytest.approx(0.08)
    assert fade_alpha(0.5, True) == pytest.approx(1.0)
    assert fade_alpha(1.0, True) == pytest.approx(1.0)
    assert fade_alpha(0.0, False) == 1.0
    assert fade_alpha(0.3, False) == 1.0


def test_fade_alpha_is_a_smoothstep():
    assert fade_alpha(0.3, True, low=0.2, high=0.6, min_alpha=0.2) == pytest.approx(
        0.2 + 0.8 * 0.25 * 0.25 * 2.5
    )


def test_fade_alpha_is_monotonic():
    values = [fade_alpha(index / 40, True) for index in range(41)]
    assert values == sorted(values)
    assert values[0] == pytest.approx(0.08)
    assert values[-1] == pytest.approx(1.0)


def test_angle_t_left_to_right():
    for y in (0.0, 0.25, 0.5, 1.0):
        assert angle_t(0.0, y, 0) == pytest.approx(0.0)
        assert angle_t(1.0, y, 0) == pytest.approx(1.0)
    assert angle_t(0.5, 0.5, 0) == pytest.approx(0.5)


def test_angle_t_bottom_to_top():
    for x in (0.0, 0.5, 1.0):
        assert angle_t(x, 1.0, 90) == pytest.approx(0.0)
        assert angle_t(x, 0.0, 90) == pytest.approx(1.0)
    assert angle_t(0.5, 0.5, 90) == pytest.approx(0.5)


def test_angle_t_diagonal():
    assert angle_t(0.0, 1.0, 45) == pytest.approx(0.0)
    assert angle_t(1.0, 0.0, 45) == pytest.approx(1.0)
    assert angle_t(0.5, 0.5, 45) == pytest.approx(0.5)


@pytest.mark.parametrize('angle', [0, 17, 30, 45, 90, 135, 180, 200, 270, 315])
def test_angle_t_spans_the_unit_square(angle):
    corners = [angle_t(x, y, angle) for x in (0.0, 1.0) for y in (0.0, 1.0)]
    assert min(corners) == pytest.approx(0.0)
    assert max(corners) == pytest.approx(1.0)


def test_angle_t_on_numpy_arrays():
    x = np.array([[0.0, 0.5, 1.0], [0.0, 0.5, 1.0]])
    y = np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]])
    result = angle_t(x, y, 0)
    assert isinstance(result, np.ndarray)
    assert result == pytest.approx(x)


def test_angle_t_on_a_numpy_meshgrid():
    xs, ys = np.meshgrid(np.linspace(0, 1, 5), np.linspace(0, 1, 5))
    result = angle_t(xs, ys, 90)
    assert result.shape == xs.shape
    assert result.min() == pytest.approx(0.0)
    assert result.max() == pytest.approx(1.0)
    assert np.allclose(result, 1.0 - ys)


def test_gradient_endpoints_of_zero_degrees():
    assert angle_gradient_endpoints(0, 100.0) == pytest.approx((0.0, 0.0, 100.0, 0.0))


@pytest.mark.parametrize('angle', [0, 30, 90, 135, 200])
def test_gradient_endpoints_agree_with_angle_t(angle):
    size = 512.0
    x0, y0, x1, y1 = angle_gradient_endpoints(angle, size)
    assert angle_t(x0 / size, y0 / size, angle) == pytest.approx(0.0, abs=1e-9)
    assert angle_t(x1 / size, y1 / size, angle) == pytest.approx(1.0, abs=1e-9)


def _cairo_t(px, py, endpoints):
    """The t of a point in a cairo LinearGradient, as cairo computes it."""
    x0, y0, x1, y1 = endpoints
    dx, dy = x1 - x0, y1 - y0
    return ((px - x0) * dx + (py - y0) * dy) / (dx * dx + dy * dy)


@pytest.mark.parametrize('angle', [0, 30, 90, 135, 200])
def test_gradient_covers_the_image_like_angle_t(angle):
    size = 400.0
    endpoints = angle_gradient_endpoints(angle, size)
    for px in np.linspace(0, size, 5):
        for py in np.linspace(0, size, 5):
            assert _cairo_t(px, py, endpoints) == pytest.approx(
                angle_t(px / size, py / size, angle), abs=1e-9
            )
