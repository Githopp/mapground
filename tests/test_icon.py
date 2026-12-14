"""Tests for the icon generator: the SVG is valid, stable and up to date.

`tools/make_icon.py` is the source of the scalable icon, so the committed file
has to be exactly what the script writes. The script is loaded by its path,
because `tools/` is not an importable package.
"""

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'tools' / 'make_icon.py'
ICON = (
    ROOT
    / 'data'
    / 'icons'
    / 'hicolor'
    / 'scalable'
    / 'apps'
    / 'io.github.Githopp.Mapground.svg'
)
SVG = '{http://www.w3.org/2000/svg}'


def load_make_icon():
    """The generator module, loaded from the path of the script."""
    spec = importlib.util.spec_from_file_location('make_icon', SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_icon = load_make_icon()


@pytest.fixture(scope='module')
def svg():
    """The document, built once: tracing the contours is the slow part."""
    return make_icon.build_svg()


def test_the_icon_is_xml(svg):
    root = ET.fromstring(svg)
    assert root.tag == f'{SVG}svg'


def test_the_canvas_is_128_pixels(svg):
    root = ET.fromstring(svg)
    assert root.get('width') == '128'
    assert root.get('height') == '128'
    assert root.get('viewBox') == '0 0 128 128'


def test_two_builds_write_the_same_icon():
    assert make_icon.build_svg() == make_icon.build_svg()


def test_the_committed_icon_is_the_generated_one(svg):
    assert ICON.read_text(encoding='utf-8') == svg


def test_the_face_has_contour_lines(svg):
    root = ET.fromstring(svg)
    assert len(list(root.iter(f'{SVG}path'))) >= 6
