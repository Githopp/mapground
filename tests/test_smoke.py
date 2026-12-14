"""Smoke tests: the package imports and the frame is defined.

The window class needs the compiled GResource of the template, which only
exists after a build; the test skips when the build directory is absent.
"""

import importlib
from pathlib import Path

import gi
import pytest

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Gio, Gtk  # noqa: E402

RESOURCE = Path(__file__).parent.parent / '_build' / 'src' / 'mapground.gresource'


def test_package_imports():
    module = importlib.import_module('mapground')
    assert module is not None


def test_main_defines_main():
    module = importlib.import_module('mapground.main')
    assert callable(module.main)


def test_window_class():
    if not RESOURCE.exists():
        pytest.skip('window.ui is not compiled yet, run meson setup _build first')

    Gio.Resource.load(str(RESOURCE))._register()
    module = importlib.import_module('mapground.window')
    assert issubclass(module.MapgroundWindow, Gtk.Window)
