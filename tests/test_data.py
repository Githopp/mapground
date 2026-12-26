"""Tests for the downloads and the caches in `data.py`: no test touches the network.

Every request goes through a fake `Fetch` function, and every cache into a
folder of `tmp_path`, so the tests are offline and independent of each other.
"""

import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pytest
from PIL import Image

from mapground.data import (
    DEM_GRID_SIZE,
    MAJOR_ROAD_CLASSES,
    MINOR_ROAD_CLASSES,
    OVERPASS_CACHE_DAYS,
    OVERPASS_TIMEOUT_S,
    OVERPASS_URLS,
    USER_AGENT,
    Cancelled,
    DataError,
    build_query,
    cache_dir,
    decode_terrarium,
    fetch_dem,
    fetch_features,
    http_fetch,
    parse_overpass,
)
from mapground.geo import TILE_SIZE, Box, tile_mercator_bounds

GOETTINGEN_LON = 9.935181
GOETTINGEN_LAT = 51.532833
TILE_URL = re.compile(r'/(\d+)/(\d+)/(\d+)\.png$')


def goettingen_box(width_m=10000):
    """A box around Göttingen, 10 km wide unless told otherwise."""
    return Box(GOETTINGEN_LON, GOETTINGEN_LAT, width_m)


def encode_terrarium(heights) -> bytes:
    """A PNG of heights in meters, encoded as Terrarium with 1/256 m per step."""
    steps = np.rint((np.asarray(heights, dtype=np.float64) + 32768.0) * 256.0)
    steps = np.clip(steps, 0.0, 256.0 * 65536.0 - 1.0).astype(np.int64)
    rgb = np.empty(steps.shape + (3,), dtype=np.uint8)
    rgb[:, :, 0] = (steps // 65536) % 256
    rgb[:, :, 1] = (steps // 256) % 256
    rgb[:, :, 2] = steps % 256
    buffer = io.BytesIO()
    Image.fromarray(rgb).save(buffer, format='PNG')
    return buffer.getvalue()


def fake_height(box, x, y):
    """A fake height that grows to the east and to the south, 300 m in the north-west.

    If the sampling were flipped, the corners would come out in the wrong order,
    which no rounding can hide.
    """
    min_x, _, max_x, max_y = box.mercator_bounds()
    side = max_x - min_x
    east = (np.asarray(x, dtype=float) - min_x) / side
    south = (max_y - np.asarray(y, dtype=float)) / side
    return 300.0 + 150.0 * east + 60.0 * south


def tile_heights(box, x, y, zoom):
    """The fake heights of one tile, sampled at the centers of its pixels."""
    min_x, _, max_x, max_y = tile_mercator_bounds(x, y, zoom)
    span = max_x - min_x
    offsets = (np.arange(TILE_SIZE, dtype=float) + 0.5) * span / TILE_SIZE
    heights = fake_height(box, (min_x + offsets)[None, :], (max_y - offsets)[:, None])
    return np.broadcast_to(heights, (TILE_SIZE, TILE_SIZE))


def tile_of(url: str) -> tuple[int, int, int]:
    """The (zoom, x, y) of a Terrarium URL."""
    match = TILE_URL.search(url)
    assert match is not None, url
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


class FakeTiles:
    """A fetch function that serves the fake heights as Terrarium tiles.

    `fetch_dem` downloads the tiles of a box in several threads, so the list of
    the requested URLs is guarded by a lock.
    """

    def __init__(self, box):
        self.box = box
        self.urls: list[str] = []
        self.lock = threading.Lock()

    def __call__(self, url, data, timeout):
        with self.lock:
            self.urls.append(url)
        assert data is None
        zoom, x, y = tile_of(url)
        return encode_terrarium(tile_heights(self.box, x, y, zoom))


class NoFetch:
    """A fetch function that must not be called: the cache has to answer."""

    def __init__(self):
        self.urls: list[str] = []
        self.lock = threading.Lock()

    def __call__(self, url, data, timeout):
        with self.lock:
            self.urls.append(url)
        raise AssertionError(f'unexpected request to {url}')


def test_cache_dir(tmp_path):
    assert cache_dir(tmp_path) == tmp_path / 'mapground'


def test_decode_terrarium():
    heights = np.array([[0.0, 100.5], [-20.0, 4000.0]], dtype=np.float32)
    decoded = decode_terrarium(encode_terrarium(heights))
    assert decoded.shape == heights.shape
    assert decoded.dtype == np.float32
    assert np.allclose(decoded, heights, atol=1 / 256)


def test_decode_terrarium_rejects_junk():
    with pytest.raises(DataError):
        decode_terrarium(b'<html>not a picture</html>')


def test_http_fetch_sends_the_user_agent(monkeypatch):
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exception):
            return False

        def read(self):
            return b'body'

    def open_(request, timeout):
        seen['agent'] = request.get_header('User-agent')
        seen['type'] = request.get_header('Content-type')
        seen['data'] = request.data
        seen['timeout'] = timeout
        return Response()

    monkeypatch.setattr(urllib.request, 'urlopen', open_)
    body = http_fetch('https://example.invalid/', b'data=x', timeout=5.0)
    assert body == b'body'
    assert seen == {
        'agent': USER_AGENT,
        'type': 'application/x-www-form-urlencoded',
        'data': b'data=x',
        'timeout': 5.0,
    }


def test_http_fetch_wraps_an_http_error(monkeypatch):
    def open_(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, 'Too Many Requests', {}, None)

    monkeypatch.setattr(urllib.request, 'urlopen', open_)
    with pytest.raises(DataError, match='429'):
        http_fetch('https://example.invalid/tile.png')


def test_http_fetch_wraps_a_network_error(monkeypatch):
    def open_(request, timeout):
        raise urllib.error.URLError('Name or service not known')

    monkeypatch.setattr(urllib.request, 'urlopen', open_)
    with pytest.raises(DataError, match='Name or service not known'):
        http_fetch('https://example.invalid/tile.png')


def test_fetch_dem_samples_the_box_edges(tmp_path):
    box = goettingen_box()
    tiles = FakeTiles(box)
    grid = fetch_dem(box, fetch=tiles, cache_root=tmp_path)

    assert grid.shape == (DEM_GRID_SIZE, DEM_GRID_SIZE)
    assert grid.dtype == np.float32
    min_x, min_y, max_x, max_y = box.mercator_bounds()
    last = DEM_GRID_SIZE - 1
    middle = last // 2
    assert grid[0, 0] == pytest.approx(fake_height(box, min_x, max_y), abs=1.0)
    assert grid[0, last] == pytest.approx(fake_height(box, max_x, max_y), abs=1.0)
    assert grid[last, 0] == pytest.approx(fake_height(box, min_x, min_y), abs=1.0)
    assert grid[last, last] == pytest.approx(fake_height(box, max_x, min_y), abs=1.0)
    assert grid[middle, middle] == pytest.approx(
        fake_height(box, (min_x + max_x) / 2, (min_y + max_y) / 2), abs=1.0
    )


def test_fetch_dem_clips_the_sea(tmp_path):
    sea = encode_terrarium(np.full((TILE_SIZE, TILE_SIZE), -20.0))

    def fetch(url, data, timeout):
        return sea

    clipped = fetch_dem(goettingen_box(), grid_size=32, fetch=fetch, cache_root=tmp_path)
    assert np.all(clipped == 0.0)

    plain = fetch_dem(
        goettingen_box(),
        grid_size=32,
        fetch=fetch,
        cache_root=tmp_path / 'plain',
        clip_sea=False,
    )
    assert np.allclose(plain, -20.0, atol=1 / 256)


def test_fetch_dem_uses_the_cache(tmp_path):
    box = goettingen_box()
    tiles = FakeTiles(box)
    first = fetch_dem(box, grid_size=65, fetch=tiles, cache_root=tmp_path)

    assert tiles.urls
    folder = cache_dir(tmp_path) / 'terrarium'
    cached = sorted(path.relative_to(folder).as_posix() for path in folder.rglob('*.png'))
    assert cached == ['10/540/340.png']

    again = fetch_dem(box, grid_size=65, fetch=NoFetch(), cache_root=tmp_path)
    assert np.array_equal(first, again)


def test_fetch_dem_cancelled(tmp_path):
    cancel = threading.Event()
    cancel.set()
    tiles = FakeTiles(goettingen_box())
    with pytest.raises(Cancelled):
        fetch_dem(
            goettingen_box(),
            grid_size=32,
            fetch=tiles,
            cache_root=tmp_path,
            cancel=cancel,
        )
    assert tiles.urls == []


def test_fetch_dem_retries_a_failed_tile(tmp_path):
    urls = []
    lock = threading.Lock()

    def fetch(url, data, timeout):
        with lock:
            urls.append(url)
        raise DataError('no network')

    with pytest.raises(DataError):
        fetch_dem(goettingen_box(), grid_size=32, fetch=fetch, cache_root=tmp_path)
    # The box of the test covers one tile: one retry, then the download gives up.
    assert len(urls) == 2
    assert urls[0] == urls[1]


def test_fetch_dem_downloads_each_tile_of_a_three_by_three_box_once(tmp_path):
    box = goettingen_box(25000)
    tiles = FakeTiles(box)

    fetch_dem(box, fetch=tiles, cache_root=tmp_path)

    # The tiles run in several threads, so every tile must still be asked for once.
    assert len(tiles.urls) == 9
    assert len(set(tiles.urls)) == 9
    coordinates = [tile_of(url) for url in tiles.urls]
    assert len({zoom for zoom, _, _ in coordinates}) == 1
    columns = sorted({x for _, x, _ in coordinates})
    rows = sorted({y for _, _, y in coordinates})
    assert columns == [columns[0], columns[0] + 1, columns[0] + 2]
    assert rows == [rows[0], rows[0] + 1, rows[0] + 2]
    cached = list((cache_dir(tmp_path) / 'terrarium').rglob('*.png'))
    assert len(cached) == 9


def test_build_query_minor_roads_follow_the_box_size():
    small = goettingen_box(10000)
    large = goettingen_box(20000)
    small_query = build_query(small, True, small.includes_minor_roads(), True)
    large_query = build_query(large, True, large.includes_minor_roads(), True)

    for cls in MINOR_ROAD_CLASSES:
        assert cls in small_query
        assert cls not in large_query
    for cls in MAJOR_ROAD_CLASSES:
        assert cls in small_query
        assert cls in large_query


def test_build_query_has_the_clipping_bbox():
    box = goettingen_box()
    west, south, east, north = box.lonlat_bounds()
    bbox = f'({south:.6f},{west:.6f},{north:.6f},{east:.6f})'
    query = build_query(box, True, True, True)

    lines, areas = query.split(f');out geom{bbox} qt;')
    assert lines.startswith('[out:json][timeout:120];(way["highway"')
    assert 'waterway' in lines
    assert 'natural' not in lines
    # The lakes and the coastlines come whole, or they could not be filled.
    assert areas.startswith('(way["natural"="water"]')
    assert areas.endswith(');out geom qt;')
    classes = '|'.join(MAJOR_ROAD_CLASSES + MINOR_ROAD_CLASSES)
    assert f'way["highway"~"^({classes})$"]{bbox};' in query
    assert f'way["waterway"~"^(river|canal)$"]{bbox};' in query
    assert f'way["natural"="water"]{bbox};' in query
    assert f'relation["natural"="water"]{bbox};' in query
    assert f'way["natural"="coastline"]{bbox};' in query


def test_build_query_without_water():
    query = build_query(goettingen_box(), True, True, False)
    assert '"highway"' in query
    assert 'natural' not in query
    assert 'waterway' not in query
    assert 'relation' not in query


def test_build_query_without_layers():
    assert build_query(goettingen_box(), False, True, False) == ''


def point(lon, lat):
    """One node of an `out geom` geometry."""
    return {'lat': lat, 'lon': lon}


ROAD_CUT = {
    'type': 'way',
    'id': 101,
    'tags': {'highway': 'primary'},
    'nodes': [1, 2, 3, 4, 5],
    'geometry': [
        None,
        point(9.9300, 51.5300),
        point(9.9305, 51.5305),
        None,
        point(9.9320, 51.5320),
        point(9.9325, 51.5325),
        point(9.9330, 51.5330),
        None,
    ],
}
ROAD_MINOR = {
    'type': 'way',
    'id': 102,
    'tags': {'highway': 'residential'},
    'nodes': [6, 7],
    'geometry': [point(9.9340, 51.5340), point(9.9350, 51.5350)],
}
ROAD_OUTSIDE = {
    'type': 'way',
    'id': 103,
    'tags': {'highway': 'motorway'},
    'nodes': [8, 9],
    'geometry': [None, None],
}
RIVER = {
    'type': 'way',
    'id': 104,
    'tags': {'waterway': 'river'},
    'nodes': [10, 11],
    'geometry': [point(9.9360, 51.5360), point(9.9370, 51.5370)],
}
LAKE = {
    'type': 'way',
    'id': 105,
    'tags': {'natural': 'water'},
    'nodes': [12, 13, 14],
    'geometry': [
        point(9.9380, 51.5380),
        point(9.9390, 51.5390),
        point(9.9380, 51.5390),
    ],
}
COAST = {
    'type': 'way',
    'id': 106,
    'tags': {'natural': 'coastline'},
    'nodes': [15, 16],
    'geometry': [point(9.9400, 51.5400), point(9.9410, 51.5410)],
}
LAKE_RELATION = {
    'type': 'relation',
    'id': 201,
    'tags': {'type': 'multipolygon', 'natural': 'water'},
    'members': [
        {
            'type': 'way',
            'ref': 301,
            'role': 'outer',
            'geometry': [
                point(9.9420, 51.5420),
                point(9.9430, 51.5430),
                point(9.9440, 51.5420),
            ],
        },
        {'type': 'way', 'ref': 302, 'role': 'inner', 'geometry': []},
        {'type': 'node', 'ref': 7, 'role': 'label'},
    ],
}
BUILDING = {
    'type': 'way',
    'id': 107,
    'tags': {'building': 'yes'},
    'geometry': [point(9.9450, 51.5450), point(9.9460, 51.5460)],
}


FIXTURE_ELEMENTS = (
    ROAD_CUT,
    ROAD_MINOR,
    ROAD_OUTSIDE,
    RIVER,
    LAKE,
    COAST,
    LAKE_RELATION,
    BUILDING,
)


def overpass_answer(elements) -> bytes:
    """The body of an Overpass answer with these elements."""
    return json.dumps({'elements': elements}).encode('utf-8')


#: The remark of an Overpass answer that ran into its timeout; it comes with
#: HTTP 200 and the elements collected so far.
TIMEOUT_REMARK = 'runtime error: Query timed out in "query" at line 1 after 121 seconds.'


def overpass_partial_answer(elements, remark) -> bytes:
    """The body of a partial Overpass answer: some elements and a remark."""
    return json.dumps(
        {'version': 0.6, 'elements': elements, 'remark': remark}
    ).encode('utf-8')


def parse_fixture():
    """The parse result of all the elements above."""
    return parse_overpass(overpass_answer(FIXTURE_ELEMENTS))


def test_parse_overpass_roads():
    features = parse_fixture()
    assert [way.kind for way in features.roads] == ['road', 'road', 'road']
    assert [way.cls for way in features.roads] == ['primary', 'primary', 'residential']
    assert [way.major for way in features.roads] == [True, True, False]
    assert [way.points.shape for way in features.roads] == [(2, 2), (3, 2), (2, 2)]
    assert features.roads[0].points == pytest.approx(
        np.array([[9.9300, 51.5300], [9.9305, 51.5305]])
    )
    assert features.roads[1].points == pytest.approx(
        np.array([[9.9320, 51.5320], [9.9325, 51.5325], [9.9330, 51.5330]])
    )


def test_parse_overpass_water():
    features = parse_fixture()
    assert [way.kind for way in features.water] == [
        'waterway',
        'water',
        'coastline',
        'water',
    ]
    assert [way.cls for way in features.water] == ['river', 'water', 'coastline', 'water']
    assert not any(way.major for way in features.water)
    assert features.water[0].points == pytest.approx(
        np.array([[9.9360, 51.5360], [9.9370, 51.5370]])
    )
    assert features.water[3].points == pytest.approx(
        np.array([[9.9420, 51.5420], [9.9430, 51.5430], [9.9440, 51.5420]])
    )


def test_parse_overpass_joins_the_outline_of_a_river_area():
    """Two outer ways in different directions are one ring, and the island is a hole."""
    a, b, c, d = point(9.0, 51.0), point(9.1, 51.0), point(9.1, 51.1), point(9.0, 51.1)
    island = [point(9.04, 51.04), point(9.06, 51.04), point(9.05, 51.06), point(9.04, 51.04)]
    river = {
        'type': 'relation',
        'id': 202,
        'tags': {'type': 'multipolygon', 'natural': 'water'},
        'members': [
            {'type': 'way', 'ref': 310, 'role': 'outer', 'geometry': [a, b, c]},
            {'type': 'way', 'ref': 311, 'role': 'outer', 'geometry': [a, d, c]},
            {'type': 'way', 'ref': 312, 'role': 'inner', 'geometry': island},
        ],
    }
    # The outer way of a lake can carry the tags of the lake as well.
    twin = {'type': 'way', 'id': 310, 'tags': {'natural': 'water'}, 'geometry': [a, b, c, a]}

    (area,) = parse_overpass(overpass_answer([twin, river])).areas

    assert [ring.tolist() for ring in area.outer] == [
        [[9.0, 51.0], [9.1, 51.0], [9.1, 51.1], [9.0, 51.1]]
    ]
    assert [len(ring) for ring in area.inner] == [3]


def test_parse_overpass_has_no_area_for_an_open_outline():
    features = parse_fixture()
    assert features.areas == []
    assert [way.kind for way in features.water].count('water') == 2


def test_parse_overpass_empty_answer():
    features = parse_overpass(b'{"elements": []}')
    assert features.roads == []
    assert features.water == []


def test_parse_overpass_rejects_html():
    with pytest.raises(DataError):
        parse_overpass(b'<html><body>runtime error: too many requests</body></html>')


def test_parse_overpass_rejects_an_error_remark():
    remark = 'runtime error: Query timed out in "query" at line 1 after 120 seconds.'
    body = json.dumps({'remark': remark}).encode('utf-8')
    with pytest.raises(DataError, match='timed out'):
        parse_overpass(body)
    with pytest.raises(DataError, match='timed out'):
        parse_overpass(b'{"elements": [], "remark": "runtime error: timed out"}')


def test_parse_overpass_rejects_a_partial_answer():
    # Elements are no proof of a complete answer: a half-finished download must
    # never be cached, whatever it already collected.
    with pytest.raises(DataError, match='timed out'):
        parse_overpass(overpass_partial_answer([ROAD_MINOR], TIMEOUT_REMARK))
    for remark in (
        'Runtime error: the query failed',
        'Query run out of memory in "query" at line 1 using about 512 MB',
        'the query TIMED OUT',
    ):
        with pytest.raises(DataError):
            parse_overpass(overpass_partial_answer(FIXTURE_ELEMENTS, remark))


def test_parse_overpass_keeps_an_answer_with_a_harmless_remark():
    body = json.dumps(
        {'elements': [ROAD_MINOR], 'remark': 'note: the answer is complete'}
    ).encode('utf-8')
    assert [way.cls for way in parse_overpass(body).roads] == ['residential']


def test_parse_overpass_rejects_json_without_elements():
    with pytest.raises(DataError):
        parse_overpass(b'{"version": 0.6, "generator": "Overpass API"}')
    with pytest.raises(DataError):
        parse_overpass(b'[1, 2, 3]')


class FakeOverpass:
    """A fetch function that answers with the given bodies in order."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[str, bytes | None, float]] = []

    def __call__(self, url, data, timeout):
        self.calls.append((url, data, timeout))
        if not self.answers:
            raise AssertionError(f'unexpected request to {url}')
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def water_square(lon, lat, half) -> dict:
    """A square lake outline of half-size `half` degrees around (lon, lat)."""
    return {
        'type': 'way',
        'id': 900,
        'tags': {'natural': 'water'},
        'geometry': [
            point(lon - half, lat - half),
            point(lon + half, lat - half),
            point(lon + half, lat + half),
            point(lon - half, lat + half),
            point(lon - half, lat - half),
        ],
    }


def test_fetch_features_tries_the_next_mirror(tmp_path):
    box = goettingen_box()
    server = FakeOverpass(
        b'<html>too many requests</html>', overpass_answer([ROAD_MINOR])
    )
    features = fetch_features(box, fetch=server, cache_root=tmp_path)

    assert [url for url, _, _ in server.calls] == list(OVERPASS_URLS)
    assert [way.cls for way in features.roads] == ['residential']
    query = build_query(box, True, box.includes_minor_roads(), True)
    posted = b'data=' + urllib.parse.quote(query, safe='').encode('utf-8')
    assert server.calls[0][1] == posted
    assert server.calls[0][2] == pytest.approx(OVERPASS_TIMEOUT_S)


def test_fetch_features_skips_a_partial_answer_and_caches_the_good_one(tmp_path):
    box = goettingen_box()
    partial = overpass_partial_answer([ROAD_MINOR], TIMEOUT_REMARK)
    good = overpass_answer([ROAD_MINOR, water_square(9.9300, 51.5300, 0.005)])
    server = FakeOverpass(partial, good)

    features = fetch_features(box, fetch=server, cache_root=tmp_path)

    assert [url for url, _, _ in server.calls] == list(OVERPASS_URLS)
    assert [way.cls for way in features.roads] == ['residential']
    assert [way.kind for way in features.water] == ['water']
    # The partial answer never reaches the cache; only the second one is kept.
    cached = list((cache_dir(tmp_path) / 'overpass').glob('*.json'))
    assert len(cached) == 1
    assert cached[0].read_bytes() == good


def test_fetch_features_reports_the_last_error(tmp_path):
    server = FakeOverpass(DataError('server is down'), DataError('still down'))
    with pytest.raises(DataError, match=OVERPASS_URLS[-1]):
        fetch_features(goettingen_box(), fetch=server, cache_root=tmp_path)
    assert len(server.calls) == len(OVERPASS_URLS)


def test_fetch_features_uses_the_cache(tmp_path):
    box = goettingen_box()
    answer = overpass_answer([ROAD_MINOR, water_square(9.9300, 51.5300, 0.005)])
    first = fetch_features(box, fetch=FakeOverpass(answer), cache_root=tmp_path)
    assert len(first.roads) == 1
    assert len(first.water) == 1

    second = fetch_features(box, fetch=NoFetch(), cache_root=tmp_path)
    assert [way.cls for way in second.roads] == ['residential']
    assert [way.kind for way in second.water] == ['water']


def test_fetch_features_refreshes_an_old_cache(tmp_path):
    box = goettingen_box()
    answer = overpass_answer([water_square(9.9300, 51.5300, 0.005)])
    fetch_features(box, fetch=FakeOverpass(answer), cache_root=tmp_path)

    cached = list((cache_dir(tmp_path) / 'overpass').glob('*.json'))
    assert len(cached) == 1
    old = time.time() - (OVERPASS_CACHE_DAYS + 1) * 24 * 60 * 60
    os.utime(cached[0], (old, old))

    server = FakeOverpass(overpass_answer([]))
    features = fetch_features(box, fetch=server, cache_root=tmp_path)
    assert len(server.calls) == 1
    assert features.water == []


def test_fetch_features_asks_again_for_other_layers(tmp_path):
    box = goettingen_box()
    answer = overpass_answer([water_square(9.9300, 51.5300, 0.005)])
    fetch_features(box, fetch=FakeOverpass(answer), cache_root=tmp_path)

    server = FakeOverpass(overpass_answer([]))
    fetch_features(box, roads=False, water=True, fetch=server, cache_root=tmp_path)
    assert len(server.calls) == 1
    posted = urllib.parse.unquote(server.calls[0][1].decode('utf-8'))
    assert '"highway"' not in posted
    assert 'natural' in posted


def test_fetch_features_without_layers_makes_no_request(tmp_path):
    features = fetch_features(
        goettingen_box(), roads=False, water=False, fetch=NoFetch(), cache_root=tmp_path
    )
    assert features.roads == []
    assert features.water == []


def test_fetch_features_drops_small_water(tmp_path):
    box = goettingen_box()
    small = water_square(9.9350, 51.5330, 0.00005)
    big = water_square(9.9300, 51.5300, 0.005)
    answer = overpass_answer([small, big])

    kept = fetch_features(
        box, fetch=FakeOverpass(answer), cache_root=tmp_path / 'default'
    )
    assert len(kept.water) == 1
    assert kept.water[0].points[:, 0].min() == pytest.approx(9.9300 - 0.005)

    everything = fetch_features(
        box,
        fetch=FakeOverpass(answer),
        cache_root=tmp_path / 'loose',
        min_water_fraction=0.0,
    )
    assert len(everything.water) == 2


def test_fetch_features_keeps_the_small_pieces_of_a_large_water(tmp_path):
    """A lock is as small as a pond, but the river would have a gap without it."""
    river = water_square(9.9300, 51.5300, 0.005)
    lock = water_square(9.9351, 51.5351, 0.0001)
    pond = water_square(9.9250, 51.5200, 0.0001)
    river['geometry'][2] = lock['geometry'][0]

    features = fetch_features(
        goettingen_box(),
        fetch=FakeOverpass(overpass_answer([pond, lock, river])),
        cache_root=tmp_path,
    )

    centers = [area.outer[0].mean(axis=0)[1] for area in features.areas]
    assert len(centers) == 2
    assert min(centers) > 51.525


def test_fetch_features_cuts_the_water_lines_but_not_the_areas(tmp_path):
    """A lake comes whole; its lines outside the box would only bloat the SVG."""
    box = goettingen_box()
    _, south, east, north = box.lonlat_bounds()
    lake = {
        'type': 'way',
        'id': 901,
        'tags': {'natural': 'water'},
        'geometry': [
            point(east - 0.01, south + 0.01),
            point(east + 0.01, south + 0.01),
            point(east + 1.0, south + 0.01),
            point(east + 1.0, north - 0.01),
            point(east + 0.01, north - 0.01),
            point(east - 0.01, north - 0.01),
            point(east - 0.01, south + 0.01),
        ],
    }
    features = fetch_features(
        box, fetch=FakeOverpass(overpass_answer([lake])), cache_root=tmp_path
    )

    assert sorted(len(way.points) for way in features.water) == [2, 3]
    assert max(way.points[:, 0].max() for way in features.water) == pytest.approx(east + 0.01)
    assert features.areas[0].outer[0][:, 0].max() == pytest.approx(east + 1.0)
