"""Tests for the Photon search in `search.py`; no network."""

import json
from urllib.parse import parse_qs, urlparse

import pytest

from mapground.search import (
    PHOTON_URL,
    USER_AGENT,
    SearchResult,
    build_url,
    parse_results,
    search,
)

GOETTINGEN_LAT = 51.532833
GOETTINGEN_LON = 9.935181


def feature(properties, coordinates=(9.935181, 51.532833)):
    """A GeoJSON feature with a point unless told otherwise."""
    return {
        'type': 'Feature',
        'geometry': {'type': 'Point', 'coordinates': list(coordinates)},
        'properties': properties,
    }


def body(*features) -> bytes:
    """A Photon answer with the given features."""
    collection = {'type': 'FeatureCollection', 'features': list(features)}
    return json.dumps(collection).encode()


CITY = feature(
    {
        'type': 'city',
        'name': 'Göttingen',
        'city': 'Göttingen',
        'county': 'Landkreis Göttingen',
        'state': 'Niedersachsen',
        'country': 'Germany',
    }
)
STREET = feature(
    {
        'type': 'street',
        'street': 'Untere Maschstraße',
        'housenumber': '6',
        'city': 'Göttingen',
        'state': 'Niedersachsen',
        'country': 'Germany',
    },
    coordinates=(9.9402, 51.5319),
)
WITHOUT_POINT = {'type': 'Feature', 'properties': {'name': 'Nowhere', 'city': 'X'}}
WITHOUT_NAME = feature({'type': 'house', 'county': 'Landkreis Göttingen'})


def test_build_url_encodes_the_query():
    url = build_url('Göttingen Süd')
    assert url.startswith(PHOTON_URL + '?')
    assert url.count('?') == 1
    assert 'G%C3%B6ttingen' in url
    assert parse_qs(urlparse(url).query)['q'] == ['Göttingen Süd']


def test_build_url_has_limit_and_lang():
    query = parse_qs(urlparse(build_url('Bonn')).query)
    assert query['limit'] == ['8']
    assert query['lang'] == ['en']
    assert 'lat' not in query
    assert 'lon' not in query


def test_build_url_biases_near_a_point():
    url = build_url('Bonn', limit=3, lang='de', near=(GOETTINGEN_LAT, GOETTINGEN_LON))
    query = parse_qs(urlparse(url).query)
    assert query['limit'] == ['3']
    assert query['lang'] == ['de']
    assert float(query['lat'][0]) == pytest.approx(GOETTINGEN_LAT, abs=1e-6)
    assert float(query['lon'][0]) == pytest.approx(GOETTINGEN_LON, abs=1e-6)


def test_parse_results_reads_a_city():
    results = parse_results(body(CITY))
    assert results == [
        SearchResult(
            name='Göttingen',
            detail='Landkreis Göttingen, Niedersachsen, Germany',
            lat=GOETTINGEN_LAT,
            lon=GOETTINGEN_LON,
        )
    ]


def test_parse_results_builds_a_street_name():
    results = parse_results(body(STREET))
    assert results[0].name == 'Untere Maschstraße 6'
    assert results[0].detail == 'Göttingen, Niedersachsen, Germany'
    assert results[0].lat == pytest.approx(51.5319)
    assert results[0].lon == pytest.approx(9.9402)


def test_parse_results_skips_a_feature_without_coordinates():
    assert parse_results(body(WITHOUT_POINT, CITY)) == parse_results(body(CITY))


def test_parse_results_skips_a_feature_without_a_name():
    assert parse_results(body(WITHOUT_NAME)) == []


def test_parse_results_keeps_the_order_and_drops_repeats():
    hamburg = feature(
        {
            'name': 'HafenCity',
            'city': 'Hamburg',
            'state': 'Hamburg',
            'country': 'Germany',
        },
        coordinates=(10.0, 53.54),
    )
    results = parse_results(body(CITY, hamburg))
    assert [result.name for result in results] == ['Göttingen', 'HafenCity']
    assert results[1].detail == 'Hamburg, Germany'


def test_parse_results_with_bad_json():
    assert parse_results(b'{not json') == []
    assert parse_results(b'') == []
    assert parse_results(b'[]') == []
    assert parse_results(json.dumps({'features': 'nope'}).encode()) == []


def test_search_short_query_makes_no_request():
    calls = []

    def fetch(url):
        calls.append(url)
        return body(CITY)

    assert search(' a ', fetch=fetch) == []
    assert calls == []


def test_search_requests_and_parses():
    calls = []

    def fetch(url):
        calls.append(url)
        return body(CITY)

    near = (GOETTINGEN_LAT, GOETTINGEN_LON)
    results = search('  Göttingen  ', fetch=fetch, near=near)
    assert [result.name for result in results] == ['Göttingen']
    assert len(calls) == 1
    query = parse_qs(urlparse(calls[0]).query)
    assert query['q'] == ['Göttingen']
    assert float(query['lat'][0]) == pytest.approx(GOETTINGEN_LAT, abs=1e-6)


def test_search_raises_oserror_on_network_error():
    def fetch(url):
        raise OSError('offline')

    with pytest.raises(OSError):
        search('Göttingen', fetch=fetch)


def test_user_agent_names_the_app():
    assert 'Mapground' in USER_AGENT
