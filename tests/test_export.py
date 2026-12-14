# test_export.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for saving a wallpaper, on a synthetic hill and a temporary data folder.

Everything happens in tmp_path: neither the picture files nor the wallpaper list
of the real user are touched. The scene is a 256 x 256 grid with one gaussian
hill near Göttingen, so nothing goes to the network.
"""

import shutil
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from mapground.export import export_image, export_wallpaper
from mapground.geo import Box
from mapground.palettes import background_color, parse_hex
from mapground.render import STYLE_NAMES, RenderOptions, Scene, Style
from mapground.wallpaper import backgrounds_dir, list_saved, properties_file

#: Small enough to render in a test, large enough to keep the lines apart.
SIZE = 256

BOX = Box(9.935181, 51.532833, 10000.0)
MOMENT = datetime(2026, 3, 7, 14, 5, 9)
OPTIONS = RenderOptions(style=Style.CONTOURS)


def dem(size: int = SIZE, height: float = 600.0) -> np.ndarray:
    """A plain with one gaussian hill of 0..height meters over it."""
    axis = np.linspace(0.0, 1.0, size)
    x, y = np.meshgrid(axis, axis)
    hill = height * np.exp(-((x - 0.5) ** 2 + (y - 0.5) ** 2) / (2.0 * 0.18**2))
    return np.clip(hill, 0.0, height)


@pytest.fixture(scope='module')
def scene() -> Scene:
    """The scene of the box, shared by the tests because the caches make it cheap."""
    return Scene(BOX, dem(), None, 'Göttingen')


def export(folder: Path, scene: Scene, fmt: str):
    """Save the scene into the temporary data folder, under the fixed moment."""
    return export_wallpaper(
        scene, OPTIONS, fmt, size=SIZE, data_dir=folder, now=MOMENT
    )


@pytest.mark.parametrize('fmt', ['svg', 'png'])
def test_export_writes_the_pair(tmp_path, scene, fmt):
    saved = export(tmp_path, scene, fmt)

    folder = backgrounds_dir(tmp_path)
    assert saved.light_path == folder / f'2026-03-07-140509-goettingen-contours-l.{fmt}'
    assert saved.dark_path == folder / f'2026-03-07-140509-goettingen-contours-d.{fmt}'
    assert saved.light_path.is_file()
    assert saved.dark_path.is_file()
    assert saved.light_path.stat().st_size > 0
    assert saved.dark_path.stat().st_size > 0
    assert saved.background == background_color(True, OPTIONS.dark_tone)


def test_the_saved_background_follows_the_dark_tone(tmp_path, scene):
    options = replace(OPTIONS, dark_tone=0.0)
    saved = export_wallpaper(
        scene, options, 'png', size=SIZE, data_dir=tmp_path, now=MOMENT
    )

    assert saved.background == '#3c3c3c'
    assert list_saved(tmp_path) == [saved]


@pytest.mark.parametrize('fmt', ['svg', 'png'])
def test_export_registers_the_wallpaper(tmp_path, scene, fmt):
    saved = export(tmp_path, scene, fmt)

    assert properties_file(tmp_path).is_file()
    assert list_saved(tmp_path) == [saved]
    assert saved.name == f'Göttingen – {STYLE_NAMES[Style.CONTOURS]} (Lab)'


def test_export_writes_the_jxl_pair(tmp_path, scene):
    if shutil.which('cjxl') is None:
        pytest.skip('cjxl is not installed')

    saved = export(tmp_path, scene, 'jxl')

    assert saved.light_path.suffix == '.jxl'
    assert saved.dark_path.suffix == '.jxl'
    assert saved.light_path.is_file()
    assert saved.dark_path.is_file()
    assert list_saved(tmp_path) == [saved]


def corner(path: Path) -> tuple[int, int, int]:
    """The RGB color of the top left pixel of a picture."""
    with Image.open(path) as picture:
        return picture.convert('RGB').getpixel((0, 0))


def expected_corner(dark: bool, tone: float) -> tuple[int, int, int]:
    """The RGB color that the background of a variant with a tone should have."""
    return tuple(round(channel * 255) for channel in parse_hex(background_color(dark, tone)))


@pytest.mark.parametrize(
    'name, fmt, expected',
    [
        ('picture', 'svg', 'picture.svg'),
        ('picture', 'png', 'picture.png'),
        ('picture.svg', 'png', 'picture.svg'),
        ('picture.png', 'svg', 'picture.png'),
        ('picture.bmp', 'png', 'picture.bmp.png'),
        ('picture.png.bak', 'svg', 'picture.png.bak.svg'),
    ],
)
def test_export_image_suffix_rules(tmp_path, scene, name, fmt, expected):
    path = export_image(scene, OPTIONS, fmt, tmp_path / name, False, size=SIZE)

    assert path == tmp_path / expected
    assert path.is_file() and path.stat().st_size > 0


def test_export_image_takes_the_format_of_a_jxl_suffix(tmp_path, scene):
    if shutil.which('cjxl') is None:
        pytest.skip('cjxl is not installed')

    path = export_image(scene, OPTIONS, 'png', tmp_path / 'picture.jxl', True, size=SIZE)

    assert path == tmp_path / 'picture.jxl'
    assert path.read_bytes()[:12].startswith((b'\xff\x0a', b'\x00\x00\x00\x0cJXL '))


@pytest.mark.parametrize('dark', [True, False])
def test_export_image_corner_follows_the_default_tone(tmp_path, scene, dark):
    path = export_image(scene, OPTIONS, 'png', tmp_path / 'picture', dark, size=SIZE)

    assert corner(path) == expected_corner(dark, OPTIONS.dark_tone if dark else OPTIONS.light_tone)


@pytest.mark.parametrize('dark', [True, False])
def test_export_image_corner_follows_a_changed_tone(tmp_path, scene, dark):
    options = replace(OPTIONS, dark_tone=1.0, light_tone=0.0)
    path = export_image(scene, options, 'png', tmp_path / 'picture', dark, size=SIZE)

    assert corner(path) == ((0, 0, 0) if dark else (0xe6, 0xd7, 0xb9))
