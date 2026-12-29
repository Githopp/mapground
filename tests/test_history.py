# test_history.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the history of saved pictures, on a synthetic hill in a temporary folder."""

import json
from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import pytest
from PIL import Image

from mapground import history
from mapground.geo import MAX_BOX_WIDTH_M, Box
from mapground.options_store import CUSTOM_ID, StoredOptions, from_values
from mapground.palettes import ColorMode, Palette
from mapground.render import RenderOptions, Scene, Style

BOX = Box(9.935181, 51.532833, 10_000.000000000931)
MOMENT = datetime(2026, 3, 7, 14, 5, 9)

#: Every option away from its default, so that a forgotten one shows.
STORED = StoredOptions(
    options=RenderOptions(
        style=Style.COMBINED,
        palette=Palette.custom(['#112233', '#445566', '#778899']),
        color_mode=ColorMode.ANGLE,
        angle_deg=135.0,
        line_count=41,
        smoothing=0.35,
        peaks=False,
        index_lines=True,
        fade=False,
        water=True,
        water_fill=True,
        light_tone=0.7,
        dark_tone=0.9,
        water_color='#0a0b0c',
    ),
    palette_id=CUSTOM_ID,
    custom_colors=('#112233', '#445566', '#778899'),
    water_custom_color='#0a0b0c',
    fmt='png',
    show_screen_area=True,
)


@pytest.fixture(scope='module')
def scene() -> Scene:
    """A plain with one hill, without streets and water."""
    axis = np.linspace(-1.0, 1.0, 128)
    x, y = np.meshgrid(axis, axis)
    return Scene(BOX, 600.0 * np.exp(-(x**2 + y**2) * 4.0), None, 'Göttingen')


def test_an_empty_history(tmp_path):
    assert history.list_entries(tmp_path) == []


def test_an_entry_comes_back_with_the_box_and_every_option(tmp_path, scene):
    added = history.add(scene, STORED, False, now=MOMENT, data_dir=tmp_path)

    assert history.list_entries(tmp_path) == [added]
    [entry] = history.list_entries(tmp_path)
    assert entry.box == BOX
    assert entry.place_name == 'Göttingen'
    assert entry.stored == STORED
    assert entry.dark is False
    assert entry.created == MOMENT.astimezone()


def test_the_files_are_small_and_named_after_the_moment_and_the_place(tmp_path, scene):
    entry = history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)

    folder = history.history_dir(tmp_path)
    assert folder == tmp_path / 'mapground' / 'history'
    assert sorted(path.name for path in folder.iterdir()) == [
        '2026-03-07-140509-000000-goettingen.json',
        '2026-03-07-140509-000000-goettingen.png',
    ]
    assert entry.path.stat().st_size < 2000
    with Image.open(entry.thumbnail_path) as picture:
        assert picture.size == (history.THUMBNAIL_SIZE, history.THUMBNAIL_SIZE)


def test_the_view_option_is_not_part_of_an_entry(tmp_path, scene):
    entry = history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)
    assert 'show-screen-area' not in json.loads(entry.path.read_text())['options']


def test_the_newest_entry_comes_first(tmp_path, scene):
    for minutes, line_count in ((5, 10), (0, 20), (9, 30)):
        stored = replace(STORED, options=replace(STORED.options, line_count=line_count))
        history.add(
            scene,
            stored,
            True,
            now=MOMENT + timedelta(minutes=minutes),
            data_dir=tmp_path,
        )

    counts = [
        entry.stored.options.line_count for entry in history.list_entries(tmp_path)
    ]
    assert counts == [30, 10, 20]


def test_the_same_picture_keeps_one_entry(tmp_path, scene):
    history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)
    again = history.add(
        scene,
        replace(STORED, fmt='svg'),
        False,
        now=MOMENT + timedelta(hours=1),
        data_dir=tmp_path,
    )

    assert history.list_entries(tmp_path) == [again]
    assert len(list(history.history_dir(tmp_path).iterdir())) == 2


def test_another_box_or_option_is_another_entry(tmp_path, scene):
    history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)
    moved = Scene(replace(BOX, lon=BOX.lon + 0.01), scene.dem, None, 'Göttingen')
    history.add(
        moved, STORED, True, now=MOMENT + timedelta(minutes=1), data_dir=tmp_path
    )
    changed = replace(STORED, options=replace(STORED.options, dark_tone=0.1))
    history.add(
        scene, changed, True, now=MOMENT + timedelta(minutes=2), data_dir=tmp_path
    )

    assert len(history.list_entries(tmp_path)) == 3


def test_a_removed_entry_can_be_restored(tmp_path, scene):
    entry = history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)
    before = entry.thumbnail_path.read_bytes()

    thumbnail = history.remove(entry)
    assert history.list_entries(tmp_path) == []
    assert list(history.history_dir(tmp_path).iterdir()) == []

    history.restore(entry, thumbnail)
    assert history.list_entries(tmp_path) == [entry]
    assert entry.thumbnail_path.read_bytes() == before


def test_an_entry_without_its_small_picture_can_be_removed(tmp_path, scene):
    entry = history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)
    entry.thumbnail_path.unlink()

    assert history.remove(entry) is None
    history.restore(entry, None)
    assert history.list_entries(tmp_path) == [entry]


@pytest.mark.parametrize(
    'text',
    [
        '',
        '[]',
        'null',
        '{}',
        '{"created": 5, "lon": 9.9, "lat": 51.5, "width-m": 10000, "options": {}}',
        '{"created": "2026-03-07T14:05:09", "lat": 51.5, "width-m": 10000, "options": {}}',
        '{"created": "2026-03-07T14:05:09", "lon": NaN, "lat": 51.5, "width-m": 1, "options": {}}',
        '{"created": "2026-03-07T14:05:09", "lon": "x", "lat": 51.5, "width-m": 1, "options": {}}',
        '{"created": "2026-03-07T14:05:09", "lon": 9.9, "lat": 51.5, "width-m": 1, "options": 3}',
    ],
)
def test_a_broken_file_hides_only_itself(tmp_path, scene, text):
    entry = history.add(scene, STORED, True, now=MOMENT, data_dir=tmp_path)
    (history.history_dir(tmp_path) / 'broken.json').write_text(text)

    assert history.list_entries(tmp_path) == [entry]


def test_a_sparse_file_takes_the_defaults(tmp_path):
    folder = history.history_dir(tmp_path)
    folder.mkdir(parents=True)
    (folder / 'sparse.json').write_text(
        '{"created": "2026-03-07T14:05:09", "lon": 9.9, "lat": 51.5,'
        ' "width-m": 900000, "options": {}}'
    )

    [entry] = history.list_entries(tmp_path)
    assert entry.box == Box(9.9, 51.5, MAX_BOX_WIDTH_M)
    assert entry.place_name == 'Map'
    assert entry.stored == from_values({})
    assert entry.dark is True
