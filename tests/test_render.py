# test_render.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the renderer, on a synthetic hill and synthetic streets.

The scene is a 256 x 256 grid with two gaussian hills near Göttingen and a few
ways inside the box, so nothing touches the network. cairo writes ARGB32 with
the bytes of a pixel in BGRA order on a little-endian machine, which is why the
helpers here compare the blue, the green and the red channel in that order.
"""

import shutil
import subprocess
from dataclasses import replace
from xml.etree import ElementTree

import cairo
import numpy as np
import pytest
from PIL import Image

from mapground.contours import DEFAULT_LINE_COUNT, DEFAULT_SMOOTHING
from mapground.data import MapFeatures, WaterArea, Way
from mapground.geo import Box
from mapground.palettes import (
    COLOR_BINS,
    DEFAULT_LIGHT_TONE,
    ColorMode,
    Palette,
    background_color,
    light_color,
    parse_hex,
)
from mapground.render import (
    CREDITS,
    FINAL_SIZE,
    SOFTWARE,
    STYLE_NAMES,
    RenderOptions,
    Scene,
    Style,
    draw,
    needs_features,
    needs_roads,
    render_surface,
    wallpaper_title,
    write_image,
    write_wallpaper,
)

SIZE = 256
BOX = Box(9.935181, 51.532833, 10000.0)
RED_TO_BLUE = Palette('test', 'Test', ('#ff0000', '#0000ff'))

SVG_NS = '{http://www.w3.org/2000/svg}'
CC_NS = '{http://creativecommons.org/ns#}'
DC_NS = '{http://purl.org/dc/elements/1.1/}'


def dem(size=SIZE, height=600.0):
    """Two gaussian hills of 0..height meters over a sea-level plain."""
    axis = np.linspace(0.0, 1.0, size)
    x, y = np.meshgrid(axis, axis)

    def hill(cx, cy, peak, sigma):
        return peak * np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2.0 * sigma**2))

    hills = hill(0.34, 0.42, 0.87 * height, 0.13) + hill(0.66, 0.62, height, 0.12)
    return np.clip(hills, 0.0, height)


def features():
    """A handful of roads, one river and one lake, all inside the box."""
    west, south, east, north = BOX.lonlat_bounds()

    def lon(t):
        return west + t * (east - west)

    def lat(t):
        return north - t * (north - south)

    def line(*pairs):
        return [(lon(t), lat(s)) for t, s in pairs]

    def way(kind, cls, major, coordinates):
        return Way(kind=kind, cls=cls, major=major, points=np.array(coordinates, dtype=float))

    lake = ((0.7, 0.1), (0.9, 0.1), (0.9, 0.3), (0.7, 0.3), (0.7, 0.1))
    roads = [
        way('road', 'motorway', True, line((0.02, 0.15), (0.4, 0.2), (0.98, 0.3))),
        way('road', 'primary', True, line((0.05, 0.8), (0.5, 0.75), (0.95, 0.85))),
        way('road', 'residential', False, line((0.1, 0.1), (0.2, 0.9))),
        way('road', 'residential', False, line((0.3, 0.05), (0.35, 0.95))),
        way('road', 'tertiary', False, line((0.5, 0.1), (0.6, 0.5), (0.7, 0.9))),
    ]
    water = [
        way('waterway', 'river', False, line((0.02, 0.5), (0.5, 0.55), (0.98, 0.5))),
        way('water', 'water', False, line(*lake)),
    ]
    return MapFeatures(roads=roads, water=water)


@pytest.fixture(scope='module')
def scene():
    """The scene of the box, shared by the tests because the caches make it cheap."""
    return Scene(BOX, dem(), features(), 'Göttingen')


def surface_pixels(surface):
    """The BGR bytes of a surface as an (height, width, 3) array."""
    surface.flush()
    stride = surface.get_stride() // 4
    data = np.ndarray(
        (surface.get_height(), stride, 4), dtype=np.uint8, buffer=surface.get_data()
    )
    return data[:, :surface.get_width(), :3].astype(np.int16)


def background_bytes(dark=True, options=None):
    """The BGR bytes of the background color of the dark or the light picture."""
    options = RenderOptions() if options is None else options
    tone = options.dark_tone if dark else options.light_tone
    red, green, blue = parse_hex(background_color(dark, tone))
    return np.array([round(blue * 255), round(green * 255), round(red * 255)], dtype=np.int16)


def ink(pixels, dark=True):
    """How far every pixel is from the background, as the largest channel step."""
    return np.abs(pixels - background_bytes(dark)).max(axis=2)


def height_mask(scene, size=SIZE):
    """The normalized height at the center of every pixel of the picture."""
    centres = (np.arange(size) + 0.5) / size
    u, v = np.meshgrid(centres, centres)
    return scene.height_t(u, v)


#: The water is the thinnest line of a picture, so only a picture of the final
#: size has water pixels that are fully covered and show the bare color.
WATER_SIZE = FINAL_SIZE


def color_count(scene, options, color, size=WATER_SIZE, dark=True):
    """How many pixels of one picture are exactly this '#rrggbb' color."""
    red, green, blue = (round(channel * 255) for channel in parse_hex(color))
    surface = render_surface(scene, options, size, dark)
    surface.flush()
    stride = surface.get_stride() // 4
    data = np.ndarray(
        (surface.get_height(), stride, 4), dtype=np.uint8, buffer=surface.get_data()
    )
    pixels = data[:, :surface.get_width()]
    return int(
        (
            (pixels[:, :, 2] == red)
            & (pixels[:, :, 1] == green)
            & (pixels[:, :, 0] == blue)
        ).sum()
    )


class StrokeCounter:
    """Wraps a cairo context to count how often one picture strokes a path."""

    def __init__(self, context):
        self._context = context
        self.strokes = 0

    def __getattr__(self, name):
        return getattr(self._context, name)

    def stroke(self):
        self.strokes += 1
        self._context.stroke()


@pytest.mark.parametrize('style', list(Style))
@pytest.mark.parametrize('dark', [True, False])
def test_every_style_fills_a_square_picture(scene, style, dark):
    surface = render_surface(scene, RenderOptions(style=style), SIZE, dark)

    assert (surface.get_width(), surface.get_height()) == (SIZE, SIZE)
    pixels = surface_pixels(surface)
    assert tuple(pixels[0, 0]) == tuple(background_bytes(dark))
    assert (ink(pixels, dark) > 8).sum() > 400


def test_the_default_corners_are_the_default_tones(scene):
    dark = surface_pixels(render_surface(scene, RenderOptions(), SIZE, True))
    light = surface_pixels(render_surface(scene, RenderOptions(), SIZE, False))

    assert tuple(dark[0, 0]) == (0x1e, 0x1e, 0x1e)
    assert tuple(reversed(light[0, 0])) == tuple(
        round(channel * 255)
        for channel in parse_hex(background_color(False, DEFAULT_LIGHT_TONE))
    )


def test_the_tones_run_to_black_and_white(scene):
    black = surface_pixels(render_surface(scene, RenderOptions(dark_tone=1.0), SIZE, True))
    white = surface_pixels(render_surface(scene, RenderOptions(light_tone=1.0), SIZE, False))

    assert tuple(black[0, 0]) == (0, 0, 0)
    assert tuple(white[0, 0]) == (255, 255, 255)


def test_angle_mode_runs_from_the_left_to_the_right(scene):
    options = RenderOptions(
        palette=RED_TO_BLUE, color_mode=ColorMode.ANGLE, angle_deg=0.0, fade=False, peaks=False
    )
    pixels = surface_pixels(render_surface(scene, options, SIZE))
    drawn = ink(pixels) > 30

    third = SIZE // 3
    left = pixels[:, :third][drawn[:, :third]]
    right = pixels[:, -third:][drawn[:, -third:]]
    assert left.shape[0] > 500 and right.shape[0] > 500
    # BGR order: channel 2 is red, channel 0 is blue.
    left_red = (left[:, 2] - left[:, 0]).mean()
    right_red = (right[:, 2] - right[:, 0]).mean()
    assert left_red > 20.0
    assert right_red < -20.0


def test_fade_dims_the_low_ground(scene):
    options = RenderOptions()
    faded = surface_pixels(render_surface(scene, options, SIZE))
    solid = surface_pixels(render_surface(scene, replace(options, fade=False), SIZE))

    changed = np.abs(faded - solid).max(axis=2)
    drawn = ink(faded)
    heights = height_mask(scene)
    low = heights < 0.1
    high = heights > 0.7
    # The plain reacts to the switch, the summits are drawn at full strength.
    assert (changed[low] > 2).sum() > 500
    assert (changed[high] > 2).mean() < 0.2
    # A line of the plain is much fainter than a line close to the summit.
    faint = drawn[low][drawn[low] > 8]
    strong = drawn[high][drawn[high] > 8]
    assert faint.size > 300 and strong.size > 300
    assert faint.mean() < 0.5 * strong.mean()


def test_streets_keep_their_strength_in_the_low_ground():
    """The low-elevation fade belongs to the contours, not to the streets."""
    west, south, east, north = BOX.lonlat_bounds()

    def lon(t):
        return west + t * (east - west)

    def lat(t):
        return north - t * (north - south)

    # A road through the southern plain, where both hills leave the ground low.
    road = Way(
        kind='road',
        cls='primary',
        major=True,
        points=np.array([(lon(0.02), lat(0.02)), (lon(0.98), lat(0.02))]),
    )
    valley = Scene(BOX, dem(), MapFeatures(roads=[road], water=[]), 'Göttingen')
    options = RenderOptions(style=Style.STREETS, water=False, peaks=False)

    faded = surface_pixels(render_surface(valley, options, SIZE))
    solid = surface_pixels(render_surface(valley, replace(options, fade=False), SIZE))

    drawn = ink(faded) > 8
    assert drawn.sum() > 200
    # The road runs through the part of the grid where the fade would dim it.
    assert height_mask(valley)[drawn].max() < 0.1
    assert np.array_equal(faded, solid)


def test_the_water_takes_the_color_the_user_picks(scene):
    """Every water way is one path in one color, at full opacity."""
    options = RenderOptions(water_color='#ff0000')

    assert color_count(scene, options, '#ff0000') > 1000
    # The red is the water: the same picture without its water has none of it.
    assert color_count(scene, replace(options, water=False), '#ff0000') == 0


def test_the_water_follows_the_palette_without_a_water_color(scene):
    """Only the water can paint a pure red, so a palette picture has none."""
    assert color_count(scene, RenderOptions(), '#ff0000') == 0
    assert color_count(scene, RenderOptions(color_mode=ColorMode.ANGLE), '#ff0000') == 0


def test_the_water_keeps_its_one_color_in_the_angle_color_mode(scene):
    """The gradient of the position mode does not take the water over."""
    options = RenderOptions(color_mode=ColorMode.ANGLE, water_color='#ff0000')

    assert color_count(scene, options, '#ff0000') > 1000


def water_scene(width=0.2):
    """A lake of two halves that touch at u = 0.5, with an island, and a sea in the east.

    The center line of the river runs through the lake, and a street crosses it.
    """
    west, south, east, north = BOX.lonlat_bounds()

    def ring(*pairs):
        return np.array([(west + u * (east - west), north - v * (north - south)) for u, v in pairs])

    def square(left, top, right, bottom):
        return ring((left, top), (right, top), (right, bottom), (left, bottom))

    areas = [
        # The halves run in opposite directions, as they do in the real data.
        WaterArea([square(0.5 - width, 0.3, 0.5, 0.7)], [square(0.35, 0.35, 0.45, 0.45)]),
        WaterArea([square(0.5, 0.3, 0.5 + width, 0.7)[::-1]], []),
    ]
    water = [
        Way('waterway', 'river', False, ring((0.1, 0.6), (0.9, 0.6))),
        # The water is on the right of a coastline: this one runs south to north.
        Way('coastline', 'coastline', False, ring((0.9, 1.2), (0.9, -0.2))),
    ]
    roads = [Way('road', 'motorway', True, ring((0.2, 0.5), (0.8, 0.5)))]
    return Scene(BOX, dem(), MapFeatures(roads, water, areas), 'Hamburg')


def pixel(surface, u, v):
    """The RGB bytes of the pixel at a normalized position."""
    pixels = surface_pixels(surface)
    row, column = int(v * pixels.shape[0]), int(u * pixels.shape[1])
    return tuple(int(channel) for channel in pixels[row, column][::-1])


def test_the_filled_water_is_one_shape_with_its_islands():
    options = RenderOptions(water_color='#ff0000', water_fill=True)
    surface = render_surface(water_scene(), options, SIZE)
    paper = tuple(int(channel) for channel in background_bytes()[::-1])

    assert pixel(surface, 0.32, 0.5) == (255, 0, 0)
    assert pixel(surface, 0.6, 0.65) == (255, 0, 0)
    assert pixel(surface, 0.95, 0.05) == (255, 0, 0), 'the sea'
    assert pixel(surface, 0.4, 0.4) != (255, 0, 0), 'the island'
    assert pixel(surface, 0.02, 0.98) == paper, 'the land'
    # Not a trace of the border between the halves, nor of the river line.
    joint = surface_pixels(surface)[int(0.32 * SIZE):int(0.68 * SIZE), int(0.47 * SIZE):int(0.53 * SIZE)]
    assert (joint == (0, 0, 255)).all()


def test_the_water_is_smooth_and_the_streets_are_not():
    """The corners of the lake are rounded, in its outline as well as in its fill."""
    west, south, east, north = BOX.lonlat_bounds()
    corners = [(0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6), (0.2, 0.2)]
    square = np.array(
        [(west + u * (east - west), north - v * (north - south)) for u, v in corners]
    )
    scene = Scene(
        BOX,
        dem(),
        MapFeatures(
            roads=[Way('road', 'residential', False, square)],
            water=[Way('water', 'water', False, square)],
            areas=[WaterArea([square[:-1]], [])],
        ),
    )
    (_, road, _), (_, outline, _) = scene.projected()
    assert road == pytest.approx(np.array(corners), abs=1e-3)
    distances = np.hypot(*(outline - road[2]).T)
    assert 0.0005 < distances.min() < 0.005
    ((ring,), _), = scene.water_shapes()
    assert {tuple(point) for point in ring.tolist()} == {
        tuple(point) for point in outline.tolist()
    }


def test_the_joint_of_two_areas_is_filled_between_the_pixels():
    """A joint in the middle of a pixel is where two separate fills leave a line."""
    options = RenderOptions(water_color='#ff0000', water_fill=True)
    surface = render_surface(water_scene(), options, SIZE + 1)
    assert pixel(surface, 0.5, 0.65) == (255, 0, 0)


def test_the_water_is_not_filled_by_default():
    surface = render_surface(water_scene(), RenderOptions(water_color='#ff0000'), SIZE)
    assert pixel(surface, 0.6, 0.65) != (255, 0, 0)
    assert pixel(surface, 0.95, 0.5) != (255, 0, 0)


def test_the_fill_goes_with_the_water():
    options = RenderOptions(water=False, water_color='#ff0000', water_fill=True)
    assert color_count(water_scene(), options, '#ff0000') == 0


@pytest.mark.parametrize('color_mode', list(ColorMode))
@pytest.mark.parametrize('dark', [True, False])
def test_the_streets_stay_visible_on_water_in_the_palette_colors(color_mode, dark):
    """A bridge takes the color of the water below it, so the fill is muted."""
    options = RenderOptions(
        style=Style.STREETS, palette=RED_TO_BLUE, color_mode=color_mode, water_fill=True
    )
    surface = render_surface(water_scene(), options, FINAL_SIZE // 4, dark)
    bridge, water = pixel(surface, 0.6, 0.5), pixel(surface, 0.6, 0.55)
    paper = tuple(int(channel) for channel in background_bytes(dark)[::-1])

    assert max(abs(a - b) for a, b in zip(water, paper)) > 30
    assert max(abs(a - b) for a, b in zip(bridge, water)) > 30


def test_the_water_color_is_lightened_on_the_light_paper(scene):
    """The light variant caps the lightness of the water, as the palettes do."""
    options = RenderOptions(water_color='#c0e4f6')

    assert color_count(scene, options, '#c0e4f6', dark=False) == 0
    assert color_count(scene, options, light_color('#c0e4f6'), dark=False) > 1000


def test_streets_without_features_draws_the_background_only():
    options = RenderOptions(style=Style.STREETS, water=True)
    pixels = surface_pixels(render_surface(Scene(BOX, dem()), options, SIZE))

    assert (ink(pixels) > 0).sum() == 0


def test_contours_are_cached_and_height_t_stays_normalized(scene):
    first = scene.contours(DEFAULT_LINE_COUNT, DEFAULT_SMOOTHING)
    second = scene.contours(DEFAULT_LINE_COUNT, 0.6004)
    assert first is second
    assert scene.contours(DEFAULT_LINE_COUNT, 0.2) is not first
    assert first.lines

    heights = height_mask(scene)
    assert heights.shape == (SIZE, SIZE)
    assert heights.min() >= 0.0 and heights.max() <= 1.0
    # The summit of the taller hill stands above the corner of the plain.
    assert scene.height_t(0.66, 0.62) > scene.height_t(0.02, 0.02)
    assert 0.0 <= float(scene.height_t(0.5, 0.5)) <= 1.0


def test_with_features_keeps_the_heights_and_shares_the_contours(scene):
    street_map = features()

    new = scene.with_features(street_map)

    assert new is not scene
    assert new.dem is scene.dem
    assert new.box == scene.box
    assert new.place_name == scene.place_name
    assert new.features is street_map
    # The gallery renders the contours before the streets arrive, so both
    # scenes hand out the same lines instead of computing them twice.
    assert scene.contours(25, 0.6) is new.contours(25, 0.6)
    assert float(new.height_t(0.66, 0.62)) == float(scene.height_t(0.66, 0.62))
    assert len(new.projected()) == len(street_map.roads) + len(street_map.water)


def test_batching_strokes_few_paths_for_many_lines(scene):
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, SIZE, SIZE)
    counter = StrokeCounter(cairo.Context(surface))

    draw(counter, scene, RenderOptions(style=Style.CONTOURS), SIZE)

    lines = scene.contours(DEFAULT_LINE_COUNT, DEFAULT_SMOOTHING).lines
    assert len(lines) > 20
    assert counter.strokes <= 4 * COLOR_BINS
    assert counter.strokes < len(lines)


def test_write_image_png_carries_the_metadata(scene, tmp_path):
    path = tmp_path / 'picture.png'

    write_image(scene, RenderOptions(), path, 'png', size=512, dark=True)

    with Image.open(path) as picture:
        assert picture.size == (512, 512)
        assert picture.mode == 'RGB'
        assert 'OpenStreetMap' in picture.text['Copyright']
        assert picture.text['Copyright'] == CREDITS
        assert picture.text['Software'] == SOFTWARE
        assert picture.text['Title'] == wallpaper_title(scene, RenderOptions())
        xmp = picture.text['XML:com.adobe.xmp']
    assert 'dc:title' in xmp and 'dc:rights' in xmp and 'OpenStreetMap' in xmp


def test_write_image_svg_is_valid_and_has_the_metadata(scene, tmp_path):
    path = tmp_path / 'picture.svg'

    write_image(scene, RenderOptions(), path, 'svg', size=512, dark=True)

    root = ElementTree.parse(path).getroot()
    assert root.tag == f'{SVG_NS}svg'
    assert root.get('width') in ('512', '512pt')
    assert root.get('height') in ('512', '512pt')
    assert root.find(f'{SVG_NS}title') is not None
    metadata = root.find(f'{SVG_NS}metadata')
    assert metadata is not None
    # ElementTree renames the prefixes, so the tree is read by namespace.
    assert metadata.find(f'.//{CC_NS}Work') is not None
    assert metadata.find(f'.//{DC_NS}source') is not None
    assert metadata.find(f'.//{DC_NS}rights') is not None
    text = path.read_text(encoding='utf-8')
    assert 'OpenStreetMap' in text and 'cc:Work' in text and 'dc:source' in text


def test_write_image_jxl_has_the_signature(scene, tmp_path):
    if shutil.which('cjxl') is None:
        pytest.skip('cjxl is not installed')
    path = tmp_path / 'picture.jxl'

    write_image(scene, RenderOptions(), path, 'jxl', size=512, dark=True)

    start = path.read_bytes()[:12]
    assert start.startswith((b'\xff\x0a', b'\x00\x00\x00\x0cJXL '))


def test_write_image_jxl_is_lossless(scene, tmp_path):
    if shutil.which('cjxl') is None or shutil.which('djxl') is None:
        pytest.skip('cjxl or djxl is not installed')
    png = tmp_path / 'picture.png'
    jxl = tmp_path / 'picture.jxl'
    decoded = tmp_path / 'decoded.png'
    write_image(scene, RenderOptions(), png, 'png', size=512, dark=False)
    write_image(scene, RenderOptions(), jxl, 'jxl', size=512, dark=False)

    subprocess.run(['djxl', str(jxl), str(decoded), '--quiet'], check=True)

    with Image.open(png) as expected, Image.open(decoded) as actual:
        assert np.array_equal(
            np.asarray(expected.convert('RGB')), np.asarray(actual.convert('RGB'))
        )


def test_write_wallpaper_writes_the_light_and_the_dark_picture(scene, tmp_path):
    light = tmp_path / 'picture-l.png'
    dark = tmp_path / 'picture-d.png'

    write_wallpaper(scene, RenderOptions(), 'png', light, dark, size=256)

    for path in (light, dark):
        assert path.exists() and path.stat().st_size > 0
    with Image.open(light) as picture:
        assert picture.convert('RGB').getpixel((0, 0)) == tuple(reversed(background_bytes(False)))
    with Image.open(dark) as picture:
        assert picture.convert('RGB').getpixel((0, 0)) == tuple(reversed(background_bytes(True)))


def test_wallpaper_title_names_the_place_the_style_and_the_palette(scene):
    assert wallpaper_title(scene, RenderOptions()) == 'Göttingen – Contours (Lab)'
    streets = RenderOptions(style=Style.STREETS, palette=RED_TO_BLUE)
    assert wallpaper_title(scene, streets) == 'Göttingen – Streets (Test)'
    assert STYLE_NAMES[Style.COMBINED] == 'Contours and Streets'


def test_needs_roads_and_needs_features_follow_the_options():
    contours = RenderOptions(style=Style.CONTOURS, water=False)
    assert not needs_roads(contours) and not needs_features(contours)
    assert needs_features(replace(contours, water=True))
    for style in (Style.STREETS, Style.COMBINED):
        options = RenderOptions(style=style, water=False)
        assert needs_roads(options) and needs_features(options)


def test_write_image_rejects_an_unknown_format(scene, tmp_path):
    with pytest.raises(ValueError):
        write_image(scene, RenderOptions(), tmp_path / 'picture.bmp', 'bmp')
