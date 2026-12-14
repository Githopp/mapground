# location.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The saved GNOME weather location: the `locations` key of the shell weather schema."""

import math
from dataclasses import dataclass

from gi.repository import Gio, GLib

# The shell keeps the places; the Weather app of older releases uses the same format.
SCHEMA_IDS = ('org.gnome.shell.weather', 'org.gnome.Weather')
LOCATIONS_KEY = 'locations'


@dataclass(frozen=True)
class Place:
    """A place of the GNOME weather settings."""

    name: str
    lat: float
    lon: float


def _first_coordinates(value: GLib.Variant) -> tuple[float, float] | None:
    """The first (latitude, longitude) pair of an `a(dd)` variant in radians."""
    if value.get_type_string() != 'a(dd)' or value.n_children() == 0:
        return None
    pair = value.get_child_value(0)
    return (pair.get_child_value(0).get_double(), pair.get_child_value(1).get_double())


def _parse_entry(entry: GLib.Variant) -> Place | None:
    """One `(uv)` entry of the key as a Place, or None if it has another format."""
    try:
        payload = entry.get_variant() if entry.get_type_string() == 'v' else entry
        if payload.get_type_string() != '(uv)':
            return None
        location = payload.get_child_value(1)
        if location.get_type_string() != 'v':
            return None
        fields = location.get_variant()
        if fields.get_type_string() != '(ssba(dd)a(dd))':
            return None
        coordinates = _first_coordinates(fields.get_child_value(3))
        if coordinates is None:
            coordinates = _first_coordinates(fields.get_child_value(4))
        if coordinates is None:
            return None
        lat, lon = coordinates
        name = fields.get_child_value(0).get_string()
        return Place(name=name, lat=math.degrees(lat), lon=math.degrees(lon))
    except (GLib.Error, TypeError, ValueError):
        return None


def parse_weather_locations(value: GLib.Variant) -> list[Place]:
    """The places of the key value; other formats are skipped, never raises."""
    places = []
    try:
        if value.get_type_string() != 'av':
            return places
        for index in range(value.n_children()):
            place = _parse_entry(value.get_child_value(index))
            if place is not None:
                places.append(place)
    except (GLib.Error, TypeError, ValueError, AttributeError):
        return places
    return places


def _schema_places(
    source: Gio.SettingsSchemaSource,
    backend: Gio.SettingsBackend | None,
    schema_id: str,
) -> list[Place]:
    """The places of the key for one schema id; empty if schema or key is missing."""
    schema = source.lookup(schema_id, False)
    if schema is None:
        return []
    try:
        settings = Gio.Settings.new_full(schema, backend, None)
        value = settings.get_value(LOCATIONS_KEY)
    except (GLib.Error, TypeError):
        return []
    return parse_weather_locations(value)


def weather_location(
    source: Gio.SettingsSchemaSource | None = None,
    backend: Gio.SettingsBackend | None = None,
) -> Place | None:
    """The first place of the GNOME weather settings, or None. Never raises."""
    try:
        if source is None:
            source = Gio.SettingsSchemaSource.get_default()
            if source is None:
                return None
        for schema_id in SCHEMA_IDS:
            places = _schema_places(source, backend, schema_id)
            if places:
                return places[0]
    except (GLib.Error, TypeError, AttributeError):
        return None
    return None
