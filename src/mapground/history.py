# history.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The history of saved pictures: the place and the options of each one.

An entry is a JSON file of less than one kilobyte in the folder
~/.local/share/mapground/history/, with a small PNG of the same name beside it
(about 100 kB). The JSON holds the box and every option, so a picture can be
drawn again, or changed, after its file is gone. One file per entry means that
two saves at the same time never write the same file and that one broken file
hides one entry, not the whole history. The keys of the options are the keys of
the settings schema; reading them is as forgiving as reading the settings.
"""

import json
import math
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from gi.repository import GLib

from . import options_store, render, wallpaper
from .geo import Box
from .options_store import StoredOptions
from .render import Scene

#: Side of the small picture in pixels: sharp in the gallery at a scale factor of 2.
THUMBNAIL_SIZE = 400

#: The option that says how the app shows a picture, not how the picture looks.
_VIEW_KEY = 'show-screen-area'


@dataclass(frozen=True)
class HistoryEntry:
    """One saved picture: where it is and everything that shapes it."""

    path: Path
    created: datetime
    box: Box
    place_name: str
    stored: StoredOptions
    dark: bool

    @property
    def thumbnail_path(self) -> Path:
        """The small picture beside the JSON file."""
        return self.path.with_suffix('.png')

    def same_picture(self, other: 'HistoryEntry') -> bool:
        """Whether both draw the same picture; the format and the variant do not count."""
        return (
            self.box == other.box
            and self.place_name == other.place_name
            and self.stored.options == other.stored.options
        )


def history_dir(data_dir: Path | None = None) -> Path:
    """The folder of the entries; `data_dir` replaces the XDG data folder in the tests."""
    root = Path(data_dir) if data_dir is not None else Path(GLib.get_user_data_dir())
    return root / 'mapground' / 'history'


def add(
    scene: Scene,
    stored: StoredOptions,
    dark: bool,
    *,
    now: datetime | None = None,
    data_dir: Path | None = None,
) -> HistoryEntry:
    """Remember a saved picture; it takes the place of an older entry of the same picture.

    Draws the small picture, so it belongs into a worker thread.
    """
    created = (now or datetime.now()).astimezone()
    stem = f'{created:%Y-%m-%d-%H%M%S-%f}-{wallpaper.slugify(scene.place_name)}'
    entry = HistoryEntry(
        path=history_dir(data_dir) / f'{stem}.json',
        created=created,
        box=scene.box,
        place_name=scene.place_name,
        stored=stored,
        dark=dark,
    )
    surface = render.render_surface(scene, stored.options, THUMBNAIL_SIZE, dark)
    older = [other for other in list_entries(data_dir) if other.same_picture(entry)]
    entry.path.parent.mkdir(parents=True, exist_ok=True)
    surface.write_to_png(str(entry.thumbnail_path))
    _write(entry)
    for other in older:
        remove(other)
    return entry


def list_entries(data_dir: Path | None = None) -> list[HistoryEntry]:
    """Every entry, the newest first; a file that names no place is left out."""
    entries = [_read(path) for path in history_dir(data_dir).glob('*.json')]
    return sorted(
        (entry for entry in entries if entry is not None),
        key=lambda entry: entry.created,
        reverse=True,
    )


def remove(entry: HistoryEntry) -> bytes | None:
    """Delete an entry and return its small picture, which `restore` takes back."""
    try:
        thumbnail = entry.thumbnail_path.read_bytes()
    except OSError:
        thumbnail = None
    # The JSON goes first: without it nothing looks for the small picture.
    entry.path.unlink(missing_ok=True)
    entry.thumbnail_path.unlink(missing_ok=True)
    return thumbnail


def restore(entry: HistoryEntry, thumbnail: bytes | None) -> None:
    """Write a removed entry back, with the small picture that `remove` returned."""
    entry.path.parent.mkdir(parents=True, exist_ok=True)
    if thumbnail is not None:
        entry.thumbnail_path.write_bytes(thumbnail)
    _write(entry)


def _write(entry: HistoryEntry) -> None:
    """Write the JSON file of an entry and move it into place in one step."""
    options = options_store.to_values(entry.stored)
    del options[_VIEW_KEY]
    text = json.dumps(
        {
            'created': entry.created.isoformat(),
            'place': entry.place_name,
            'lon': entry.box.lon,
            'lat': entry.box.lat,
            'width-m': entry.box.width_m,
            'dark': entry.dark,
            'options': options,
        },
        ensure_ascii=False,
        indent=2,
    )
    temporary = entry.path.with_suffix('.tmp')
    temporary.write_text(f'{text}\n', encoding='utf-8')
    os.replace(temporary, entry.path)


def _read(path: Path) -> HistoryEntry | None:
    """The entry of a JSON file, or None when it is broken or names no place."""
    try:
        values = json.loads(path.read_text(encoding='utf-8'))
        created = datetime.fromisoformat(values['created']).astimezone()
        lon, lat, width_m = (float(values[key]) for key in ('lon', 'lat', 'width-m'))
        options = dict(values['options'])
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None
    if not all(math.isfinite(number) for number in (lon, lat, width_m)):
        return None
    return HistoryEntry(
        path=path,
        created=created,
        box=Box(lon, lat, width_m).clamped(),
        place_name=str(values.get('place') or 'Map'),
        stored=options_store.from_values(options),
        dark=values.get('dark') is not False,
    )
