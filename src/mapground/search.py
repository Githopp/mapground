# search.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Place search through Photon, the geocoder that GNOME Maps uses."""

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

PHOTON_URL = 'https://photon.komoot.io/api/'
USER_AGENT = 'Mapground/0.1 (io.github.Githopp.Mapground)'
TIMEOUT_S = 15
MIN_QUERY_LENGTH = 2

# The properties of the detail line, from the narrowest to the widest place.
DETAIL_KEYS = ('city', 'county', 'state', 'country')


@dataclass(frozen=True)
class SearchResult:
    """One place of a Photon answer."""

    name: str
    detail: str
    lat: float
    lon: float


def build_url(
    query: str,
    limit: int = 8,
    lang: str = 'en',
    near: tuple[float, float] | None = None,
) -> str:
    """The Photon URL of a query, biased towards a (lat, lon) when one is given."""
    params = [('q', query), ('limit', str(limit)), ('lang', lang)]
    if near is not None:
        lat, lon = near
        params.append(('lat', f'{lat:.6f}'))
        params.append(('lon', f'{lon:.6f}'))
    return f'{PHOTON_URL}?{urllib.parse.urlencode(params)}'


def _coordinates(feature: dict) -> tuple[float, float] | None:
    """(lat, lon) of a GeoJSON feature, or None when it has no point."""
    try:
        longitude, latitude = feature['geometry']['coordinates'][:2]
        return (float(latitude), float(longitude))
    except (KeyError, TypeError, ValueError):
        return None


def _text(properties: dict, key: str) -> str:
    """A stripped string property, or an empty string."""
    value = properties.get(key)
    return value.strip() if isinstance(value, str) else ''


def _name(properties: dict) -> str:
    """The name of a feature: its name, else its street with number, else its city."""
    name = _text(properties, 'name')
    if name:
        return name
    street = _text(properties, 'street')
    if street:
        number = _text(properties, 'housenumber')
        return f'{street} {number}' if number else street
    return _text(properties, 'city')


def _detail(properties: dict, name: str) -> str:
    """City, county, state and country of a feature, unique and without the name."""
    parts = []
    for key in DETAIL_KEYS:
        value = _text(properties, key)
        if value and value != name and value not in parts:
            parts.append(value)
    return ', '.join(parts)


def parse_results(body: bytes) -> list[SearchResult]:
    """The places of a Photon answer; anything malformed gives an empty list."""
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    features = data.get('features')
    if not isinstance(features, list):
        return []
    results = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        coordinates = _coordinates(feature)
        if coordinates is None:
            continue
        properties = feature.get('properties')
        if not isinstance(properties, dict):
            continue
        name = _name(properties)
        if not name:
            continue
        lat, lon = coordinates
        results.append(
            SearchResult(
                name=name, detail=_detail(properties, name), lat=lat, lon=lon
            )
        )
    return results


def _fetch(url: str) -> bytes:
    """GET a URL with our User-Agent; network errors surface as OSError."""
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            return response.read()
    except OSError:
        raise
    except Exception as error:
        # The http.client layer can raise errors that are no OSError.
        raise OSError(str(error)) from error


def search(
    query: str,
    fetch: Callable[[str], bytes] | None = None,
    limit: int = 8,
    near: tuple[float, float] | None = None,
) -> list[SearchResult]:
    """Ask Photon for places; fewer than two characters make no request."""
    text = query.strip()
    if len(text) < MIN_QUERY_LENGTH:
        return []
    fetch = fetch or _fetch
    return parse_results(fetch(build_url(text, limit=limit, near=near)))
