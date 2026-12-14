# export.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Saving a wallpaper: the two picture files and the entry in the GNOME list.

The preview page hands a scene and its options to `export_wallpaper` from a
worker thread. The function picks unused file names, draws the light and the
dark picture into them and adds the pair to the wallpaper list that the GNOME
settings show. `export_image` writes a single picture of one variant to a path
that the caller picks. No Gtk here, so the whole picture can be made off the
main thread.
"""

from datetime import datetime
from pathlib import Path

from . import palettes, render, wallpaper
from .render import RenderOptions, Scene


def export_wallpaper(
    scene: Scene,
    options: RenderOptions,
    fmt: str,
    *,
    size: int = render.FINAL_SIZE,
    data_dir: Path | None = None,
    now: datetime | None = None,
) -> wallpaper.SavedWallpaper:
    """Write the light and the dark picture of a wallpaper and add it to the list.

    `fmt` is one of wallpaper.FORMATS. `data_dir` replaces the XDG data folder
    and `now` the timestamp of the file names, for the tests.
    """
    light, dark = wallpaper.new_paths(
        scene.place_name,
        render.STYLE_NAMES[options.style],
        fmt,
        now=now,
        data_dir=data_dir,
    )
    render.write_wallpaper(scene, options, fmt, light, dark, size=size)
    saved = wallpaper.SavedWallpaper(
        render.wallpaper_title(scene, options),
        light,
        dark,
        background=palettes.background_color(True, options.dark_tone),
    )
    wallpaper.register(saved, data_dir)
    return saved


def export_image(
    scene: Scene,
    options: RenderOptions,
    fmt: str,
    path: Path,
    dark: bool,
    *,
    size: int = render.FINAL_SIZE,
) -> Path:
    """Write one picture of the variant to a path and return the path it got.

    A suffix of `.svg`, `.jxl` or `.png` picks the format, whatever `fmt` says;
    any other name gets the suffix of `fmt`. `dark` picks the variant.
    """
    path = Path(path)
    suffix = path.suffix.lower().lstrip('.')
    if suffix in wallpaper.FORMATS:
        fmt = suffix
    else:
        path = Path(f'{path}.{fmt}')
    render.write_image(scene, options, path, fmt, size=size, dark=dark)
    return path
