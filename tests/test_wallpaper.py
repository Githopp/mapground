"""Tests for the saved wallpapers.

Everything happens in tmp_path: the tests never read or write the files and the
settings of the real user.
"""

import shutil
import subprocess
import xml.etree.ElementTree as ElementTree
from datetime import datetime
from pathlib import Path

import pytest

from gi.repository import Gio

from mapground.wallpaper import (
    APP_ID,
    SavedWallpaper,
    backgrounds_dir,
    list_saved,
    new_paths,
    properties_file,
    register,
    set_wallpaper,
    slugify,
)

BACKGROUND_SCHEMA = """<?xml version="1.0" encoding="UTF-8"?>
<schemalist>
  <enum id="org.gnome.desktop.background.PictureOptions">
    <value nick="none" value="0"/>
    <value nick="wallpaper" value="1"/>
    <value nick="centered" value="2"/>
    <value nick="scaled" value="3"/>
    <value nick="stretched" value="4"/>
    <value nick="zoom" value="5"/>
    <value nick="spanned" value="6"/>
  </enum>
  <schema id="org.gnome.desktop.background" path="/org/gnome/desktop/background/">
    <key name="picture-uri" type="s">
      <default>''</default>
    </key>
    <key name="picture-uri-dark" type="s">
      <default>''</default>
    </key>
    <key name="primary-color" type="s">
      <default>'#000000'</default>
    </key>
    <key name="picture-options" enum="org.gnome.desktop.background.PictureOptions">
      <default>'zoom'</default>
    </key>
  </schema>
</schemalist>
"""


def make_wallpaper(folder: Path, name: str, background: str = '#1e1e1e') -> SavedWallpaper:
    """Create the two picture files of a wallpaper and return its entry."""
    folder.mkdir(parents=True, exist_ok=True)
    light = folder / f'{slugify(name)}-l.svg'
    dark = folder / f'{slugify(name)}-d.svg'
    light.write_text('<svg/>', encoding='utf-8')
    dark.write_text('<svg/>', encoding='utf-8')
    return SavedWallpaper(name=name, light_path=light, dark_path=dark, background=background)


def background_settings(folder: Path) -> Gio.Settings:
    """A settings object for the background schema, on a memory backend."""
    compiler = shutil.which('glib-compile-schemas')
    if compiler is None:
        pytest.skip('glib-compile-schemas is not installed')

    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'org.gnome.desktop.background.gschema.xml').write_text(
        BACKGROUND_SCHEMA, encoding='utf-8'
    )
    subprocess.run([compiler, str(folder)], check=True, capture_output=True)
    source = Gio.SettingsSchemaSource.new_from_directory(str(folder), None, False)
    schema = source.lookup('org.gnome.desktop.background', True)
    return Gio.Settings.new_full(schema, Gio.memory_settings_backend_new(), None)


def test_paths_live_in_the_data_dir(tmp_path):
    assert backgrounds_dir(tmp_path) == tmp_path / 'backgrounds' / 'mapground'
    assert properties_file(tmp_path) == tmp_path / 'gnome-background-properties' / f'{APP_ID}.xml'


def test_slugify_transliterates():
    assert slugify('Göttingen') == 'goettingen'
    assert slugify('Göttingen Süd') == 'goettingen-sued'
    assert slugify('Straße 12') == 'strasse-12'
    assert slugify('Ñandú') == 'nandu'


def test_slugify_cleans_up():
    assert slugify('  ') == 'map'
    assert slugify('--') == 'map'
    assert slugify(' Contours (Lab) ') == 'contours-lab'


def test_new_paths_names_the_files(tmp_path):
    light, dark = new_paths(
        'Göttingen', 'Contours', 'svg', now=datetime(2026, 3, 7, 14, 5, 9), data_dir=tmp_path
    )
    folder = backgrounds_dir(tmp_path)
    assert light == folder / '2026-03-07-140509-goettingen-contours-l.svg'
    assert dark == folder / '2026-03-07-140509-goettingen-contours-d.svg'
    assert folder.is_dir()


def test_new_paths_avoids_a_collision(tmp_path):
    moment = datetime(2026, 3, 7, 14, 5, 9)
    first, _dark = new_paths('Place', 'Streets', 'png', now=moment, data_dir=tmp_path)
    first.write_text('', encoding='utf-8')

    second, second_dark = new_paths('Place', 'Streets', 'png', now=moment, data_dir=tmp_path)
    assert second.name == '2026-03-07-140509-place-streets-2-l.png'
    assert second_dark.name == '2026-03-07-140509-place-streets-2-d.png'

    second.write_text('', encoding='utf-8')
    third, _third_dark = new_paths('Place', 'Streets', 'png', now=moment, data_dir=tmp_path)
    assert third.name == '2026-03-07-140509-place-streets-3-l.png'


def test_new_paths_rejects_a_bad_format(tmp_path):
    with pytest.raises(ValueError):
        new_paths('Place', 'Contours', 'jpg', data_dir=tmp_path)


def test_register_and_list_saved(tmp_path):
    first = make_wallpaper(backgrounds_dir(tmp_path), 'Lab')
    second = make_wallpaper(backgrounds_dir(tmp_path), 'Seminar', background='#a84c37')

    register(first, tmp_path)
    register(second, tmp_path)

    assert list_saved(tmp_path) == [first, second]


def test_register_prunes_entries_without_files(tmp_path):
    folder = backgrounds_dir(tmp_path)
    gone = make_wallpaper(folder, 'Gone')
    kept = make_wallpaper(folder, 'Kept')
    register(gone, tmp_path)
    register(kept, tmp_path)

    gone.light_path.unlink()
    later = make_wallpaper(folder, 'Later')
    register(later, tmp_path)

    assert list_saved(tmp_path) == [kept, later]


def test_register_replaces_the_same_light_path(tmp_path):
    wallpaper = make_wallpaper(backgrounds_dir(tmp_path), 'Same')
    register(wallpaper, tmp_path)
    register(wallpaper, tmp_path)

    assert list_saved(tmp_path) == [wallpaper]


def test_written_xml_matches_the_gnome_format(tmp_path):
    wallpaper = make_wallpaper(backgrounds_dir(tmp_path), 'Lab', background='#c9a03c')
    register(wallpaper, tmp_path)

    path = properties_file(tmp_path)
    text = path.read_text(encoding='utf-8')
    assert '<!DOCTYPE wallpapers SYSTEM "gnome-wp-list.dtd">' in text

    root = ElementTree.parse(path).getroot()
    assert root.tag == 'wallpapers'
    (node,) = root.findall('wallpaper')
    assert node.get('deleted') == 'false'
    assert node.findtext('name') == 'Lab'
    assert node.findtext('filename') == str(wallpaper.light_path)
    assert node.findtext('filename-dark') == str(wallpaper.dark_path)
    assert node.findtext('options') == 'zoom'
    assert node.findtext('shade_type') == 'solid'
    assert node.findtext('pcolor') == '#c9a03c'
    assert node.findtext('scolor') == '#c9a03c'


def test_missing_xml_gives_no_wallpapers(tmp_path):
    assert not properties_file(tmp_path).exists()
    assert list_saved(tmp_path) == []


def test_broken_xml_gives_no_wallpapers_and_is_overwritten(tmp_path):
    path = properties_file(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('<wallpapers><wallpaper>', encoding='utf-8')
    assert list_saved(tmp_path) == []

    wallpaper = make_wallpaper(backgrounds_dir(tmp_path), 'Fresh')
    register(wallpaper, tmp_path)

    assert list_saved(tmp_path) == [wallpaper]


def test_set_wallpaper_writes_the_background_keys(tmp_path):
    light = tmp_path / 'light.svg'
    dark = tmp_path / 'dark.svg'
    light.write_text('<svg/>', encoding='utf-8')
    dark.write_text('<svg/>', encoding='utf-8')
    settings = background_settings(tmp_path / 'schemas')

    set_wallpaper(light, dark, settings=settings, background='#c9a03c')

    picture_uri = settings.get_string('picture-uri')
    picture_uri_dark = settings.get_string('picture-uri-dark')
    assert picture_uri.startswith('file://')
    assert picture_uri.endswith('/light.svg')
    assert picture_uri_dark.startswith('file://')
    assert picture_uri_dark.endswith('/dark.svg')
    assert settings.get_string('picture-options') == 'zoom'
    assert settings.get_string('primary-color') == '#c9a03c'


def test_set_wallpaper_uses_the_dark_background_by_default(tmp_path):
    light = tmp_path / 'light.svg'
    dark = tmp_path / 'dark.svg'
    light.write_text('<svg/>', encoding='utf-8')
    dark.write_text('<svg/>', encoding='utf-8')
    settings = background_settings(tmp_path / 'schemas')

    set_wallpaper(light, dark, settings=settings)

    assert settings.get_string('primary-color') == '#1e1e1e'
