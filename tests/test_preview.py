# test_preview.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the preview page: the file name that Save To proposes.

The page reads its template from the compiled GResource, which only exists after
a build, so the test registers the first resource that it finds and skips when
there is none. Nothing here opens a window.
"""

from pathlib import Path

import gi
import pytest

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Gio  # noqa: E402

from mapground.render import Style  # noqa: E402

# The resource of a meson build folder, and the one of `nix build`.
_BUILD = Path(__file__).parent.parent / '_build' / 'src'
_RESULT = Path(__file__).parent.parent / 'result' / 'share' / 'mapground'
RESOURCES = (_BUILD / 'mapground.gresource', _RESULT / 'mapground.gresource')


def preview_module():
    """The preview module, with its template from the first resource that exists."""
    for resource in RESOURCES:
        if resource.exists():
            Gio.Resource.load(str(resource))._register()
            from mapground import preview

            return preview
    pytest.skip('preview.ui is not compiled yet, run meson setup _build first')


def test_save_name_carries_the_place_the_style_and_the_variant():
    preview = preview_module()
    assert (
        preview.save_name('Göttingen', Style.STREETS, True, 'png')
        == 'goettingen-streets-dark.png'
    )


def test_save_name_of_a_light_combined_wallpaper():
    preview = preview_module()
    assert (
        preview.save_name('São Paulo', Style.COMBINED, False, 'jxl')
        == 'sao-paulo-contours-and-streets-light.jxl'
    )


def test_save_name_falls_back_to_map():
    preview = preview_module()
    assert (
        preview.save_name('···', Style.CONTOURS, False, 'svg')
        == 'map-contours-light.svg'
    )
