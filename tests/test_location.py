"""Tests for the saved GNOME weather location in `location.py`."""

import subprocess
from pathlib import Path

import pytest

from gi.repository import Gio, GLib

from mapground.location import parse_weather_locations, weather_location

# The value the key has on the machine of the owner.
REAL_VALUE = (
    "[<(uint32 2, <('Göttingen', '', false, "
    "[(0.89941760535716808, 0.17340162199955356)], @a(dd) [])>)>]"
)

PARENT_VALUE = (
    "[<(uint32 2, <('Parent', '', false, @a(dd) [], "
    "[(0.89941760535716808, 0.17340162199955356)])>)>]"
)

MALFORMED_VALUE = (
    "[<'no place'>, <(uint32 2, <('Göttingen', '', false, "
    "[(0.89941760535716808, 0.17340162199955356)], @a(dd) [])>)>]"
)

SCHEMA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<schemalist>
  <schema id="org.gnome.shell.weather" path="/org/gnome/shell/weather/">
    <key name="locations" type="av">
      <default>[]</default>
    </key>
  </schema>
</schemalist>
"""

OTHER_SCHEMA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<schemalist>
  <schema id="org.example.other" path="/org/example/other/">
    <key name="locations" type="av">
      <default>[]</default>
    </key>
  </schema>
</schemalist>
"""


def parse(text):
    """The text as a value of the type of the key, `av`."""
    return GLib.Variant.parse(GLib.VariantType.new('av'), text, None, None)


def schema_source(directory: Path, xml: str) -> Gio.SettingsSchemaSource:
    """Write one schema file into directory, compile it and load it as a source."""
    (directory / 'weather.gschema.xml').write_text(xml)
    subprocess.run(['glib-compile-schemas', str(directory)], check=True)
    return Gio.SettingsSchemaSource.new_from_directory(str(directory), None, False)


@pytest.fixture
def weather_source(tmp_path):
    """A schema source that has org.gnome.shell.weather and its key."""
    return schema_source(tmp_path, SCHEMA_XML)


def test_parse_real_value():
    places = parse_weather_locations(parse(REAL_VALUE))
    assert len(places) == 1
    assert places[0].name == 'Göttingen'
    assert places[0].lat == pytest.approx(51.53283, abs=1e-5)
    assert places[0].lon == pytest.approx(9.93518, abs=1e-5)


def test_parse_empty_list():
    assert parse_weather_locations(parse('[]')) == []


def test_parse_parent_coordinates():
    places = parse_weather_locations(parse(PARENT_VALUE))
    assert len(places) == 1
    assert places[0].name == 'Parent'
    assert places[0].lat == pytest.approx(51.53283, abs=1e-5)
    assert places[0].lon == pytest.approx(9.93518, abs=1e-5)


def test_parse_skips_malformed_entry():
    places = parse_weather_locations(parse(MALFORMED_VALUE))
    assert [place.name for place in places] == ['Göttingen']


def test_parse_ignores_other_types():
    assert parse_weather_locations(GLib.Variant.new_int32(2)) == []


def test_weather_location(weather_source):
    backend = Gio.memory_settings_backend_new()
    settings = Gio.Settings.new_full(
        weather_source.lookup('org.gnome.shell.weather', False), backend, None
    )
    settings.set_value('locations', parse(REAL_VALUE))

    place = weather_location(weather_source, backend)
    assert place is not None
    assert place.name == 'Göttingen'
    assert place.lat == pytest.approx(51.53283, abs=1e-5)
    assert place.lon == pytest.approx(9.93518, abs=1e-5)


def test_weather_location_without_entries(weather_source):
    backend = Gio.memory_settings_backend_new()
    assert weather_location(weather_source, backend) is None


def test_weather_location_without_schema(tmp_path):
    source = schema_source(tmp_path, OTHER_SCHEMA_XML)
    backend = Gio.memory_settings_backend_new()
    assert source.lookup('org.gnome.shell.weather', False) is None
    assert weather_location(source, backend) is None
