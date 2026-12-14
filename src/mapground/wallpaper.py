# wallpaper.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Saved wallpapers: the picture files, the GNOME XML list and the desktop settings.

GNOME shows the wallpapers of the XML files in ~/.local/share/gnome-background-properties/,
one file per application; a wallpaper is set with the schema org.gnome.desktop.background.
"""

import os
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

from gi.repository import Gio, GLib

APP_ID = 'io.github.Githopp.Mapground'
FORMATS = ('svg', 'jxl', 'png')

# The letters that keep their sound in ASCII, before unicodedata drops the rest.
_TRANSLITERATIONS = str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'ß': 'ss'})


@dataclass(frozen=True)
class SavedWallpaper:
    """One wallpaper of the gallery, with its light and its dark picture."""

    name: str
    light_path: Path
    dark_path: Path
    background: str = '#1e1e1e'


def backgrounds_dir(data_dir: Path | None = None) -> Path:
    """The folder with the saved wallpapers."""
    return _data_root(data_dir) / 'backgrounds' / 'mapground'


def properties_file(data_dir: Path | None = None) -> Path:
    """The XML file that lists our wallpapers in the GNOME settings."""
    return _data_root(data_dir) / 'gnome-background-properties' / f'{APP_ID}.xml'


def slugify(text: str) -> str:
    """Turn a name into part of a file name: "Göttingen Süd" -> "goettingen-sued"."""
    lowered = unicodedata.normalize('NFKD', text.casefold().translate(_TRANSLITERATIONS))
    plain = ''.join(char for char in lowered if not unicodedata.combining(char))
    words = ''.join(char if char.isalnum() else ' ' for char in plain).split()
    return '-'.join(words) or 'map'


def new_paths(
    place: str,
    style: str,
    fmt: str,
    now: datetime | None = None,
    data_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Pick unused file names for a new wallpaper and create the folder."""
    if fmt not in FORMATS:
        raise ValueError(f'unknown wallpaper format: {fmt!r}')

    moment = (now or datetime.now()).strftime('%Y-%m-%d-%H%M%S')
    folder = backgrounds_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)

    stem = f'{moment}-{slugify(place)}-{slugify(style)}'
    unique = stem
    counter = 2
    while (folder / f'{unique}-l.{fmt}').exists():
        unique = f'{stem}-{counter}'
        counter += 1
    return folder / f'{unique}-l.{fmt}', folder / f'{unique}-d.{fmt}'


def list_saved(data_dir: Path | None = None) -> list[SavedWallpaper]:
    """Read the wallpapers of our XML file; a missing or broken file has none."""
    try:
        root = ElementTree.parse(properties_file(data_dir)).getroot()
    except (OSError, ElementTree.ParseError):
        return []

    saved = []
    for node in root.findall('wallpaper'):
        light = node.findtext('filename')
        dark = node.findtext('filename-dark')
        if not light or not dark:
            continue
        saved.append(
            SavedWallpaper(
                name=node.findtext('name') or '',
                light_path=Path(light),
                dark_path=Path(dark),
                background=node.findtext('pcolor') or '#1e1e1e',
            )
        )
    return saved


def register(wallpaper: SavedWallpaper, data_dir: Path | None = None) -> None:
    """Add a wallpaper to the XML list, dropping the entries whose files are gone."""
    path = properties_file(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    entries = [
        entry
        for entry in list_saved(data_dir)
        if entry.light_path.exists()
        and entry.dark_path.exists()
        and entry.light_path != wallpaper.light_path
    ]
    entries.append(wallpaper)

    root = ElementTree.Element('wallpapers')
    for entry in entries:
        _append_wallpaper(root, entry)
    _write(path, root)


def set_wallpaper(
    light_path: Path,
    dark_path: Path,
    settings: Gio.Settings | None = None,
    background: str = '#1e1e1e',
) -> None:
    """Make a wallpaper the desktop background, with the dark picture for the dark style."""
    if settings is None:
        settings = Gio.Settings(schema_id='org.gnome.desktop.background')
    settings.set_string('picture-uri', _file_uri(light_path))
    settings.set_string('picture-uri-dark', _file_uri(dark_path))
    settings.set_string('picture-options', 'zoom')
    settings.set_string('primary-color', background)
    Gio.Settings.sync()


def _data_root(data_dir: Path | None) -> Path:
    """The XDG data folder, or the one the caller gives for the tests."""
    return Path(data_dir) if data_dir is not None else Path(GLib.get_user_data_dir())


def _file_uri(path: Path) -> str:
    """The file:// URI that the background schema expects."""
    return GLib.filename_to_uri(str(Path(path).absolute()), None)


def _append_wallpaper(root: ElementTree.Element, wallpaper: SavedWallpaper) -> None:
    """Add the <wallpaper> element of one entry to the list."""
    node = ElementTree.SubElement(root, 'wallpaper', {'deleted': 'false'})
    ElementTree.SubElement(node, 'name').text = wallpaper.name
    ElementTree.SubElement(node, 'filename').text = str(wallpaper.light_path)
    ElementTree.SubElement(node, 'filename-dark').text = str(wallpaper.dark_path)
    ElementTree.SubElement(node, 'options').text = 'zoom'
    ElementTree.SubElement(node, 'shade_type').text = 'solid'
    ElementTree.SubElement(node, 'pcolor').text = wallpaper.background
    ElementTree.SubElement(node, 'scolor').text = wallpaper.background


def _write(path: Path, root: ElementTree.Element) -> None:
    """Write the list next to its file and move it into place in one step."""
    ElementTree.indent(root, space='  ')
    text = (
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE wallpapers SYSTEM "gnome-wp-list.dtd">\n'
        f'{ElementTree.tostring(root, encoding="unicode")}\n'
    )
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
