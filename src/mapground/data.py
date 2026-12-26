# data.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The downloads of the app: elevation tiles from Terrarium, map data from Overpass.

Every request goes through a `Fetch` function, so the tests can answer with
canned bytes instead of talking to the network. The answers land in the cache
folder ~/.cache/mapground/: the elevation tiles never expire, the Overpass
answers are reused for OVERPASS_CACHE_DAYS days.
"""

import hashlib
import io
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from gi.repository import GLib
from PIL import Image
from scipy import ndimage

from .geo import (
    TILE_SIZE,
    WORLD_WIDTH_M,
    Box,
    tile_mercator_bounds,
    tiles_covering,
    zoom_for_resolution,
)
from .water import join_rings

USER_AGENT = 'Mapground/0.1 (io.github.Githopp.Mapground)'
TERRARIUM_URL = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
OVERPASS_URLS = (
    'https://overpass-api.de/api/interpreter',
    'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
)
MAJOR_ROAD_CLASSES = (
    'motorway',
    'motorway_link',
    'trunk',
    'trunk_link',
    'primary',
    'primary_link',
    'secondary',
    'secondary_link',
)
MINOR_ROAD_CLASSES = (
    'tertiary',
    'tertiary_link',
    'unclassified',
    'residential',
    'living_street',
)
WATERWAY_CLASSES = ('river', 'canal')
DEM_GRID_SIZE = 512
OVERPASS_CACHE_DAYS = 30

#: Seconds before one request gives up; Overpass gets longer, its queries are slow.
HTTP_TIMEOUT_S = 60.0
OVERPASS_TIMEOUT_S = 180.0

#: A failed download is tried once more before it becomes a DataError.
RETRIES = 1

#: The elevation tiles of a box are downloaded in this many threads at once.
TILE_WORKERS = 6

#: Words of an Overpass remark that mark the answer as partial instead of complete.
FATAL_REMARK_WORDS = ('runtime error', 'timed out', 'out of memory')


class DataError(Exception):
    """A download or a format problem; the message is readable for the user."""


class Cancelled(Exception):
    """The download was cancelled from another thread."""


Fetch = Callable[[str, bytes | None, float], bytes]


def http_fetch(
    url: str, data: bytes | None = None, timeout: float = HTTP_TIMEOUT_S
) -> bytes:
    """Download a URL, as a POST when a body is given; failures raise DataError."""
    headers = {'User-Agent': USER_AGENT}
    if data is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise DataError(f'{url} answered with HTTP {error.code} {error.reason}') from error
    except urllib.error.URLError as error:
        raise DataError(f'could not reach {url}: {error.reason}') from error
    except (TimeoutError, OSError) as error:
        raise DataError(f'could not reach {url}: {error}') from error


def cache_dir(cache_root: Path | None = None) -> Path:
    """The cache folder of the app: <cache root>/mapground."""
    if cache_root is not None:
        root = Path(cache_root)
    else:
        root = Path(GLib.get_user_cache_dir())
    return root / 'mapground'


def decode_terrarium(png: bytes) -> np.ndarray:
    """Decode a Terrarium PNG into a float32 grid of heights in meters.

    A pixel holds (R * 256 + G + B / 256) - 32768: integer meters in the red
    channel, the rest of the meter in green and blue.
    """
    try:
        with Image.open(io.BytesIO(png)) as image:
            pixels = np.asarray(image.convert('RGB'), dtype=np.float32)
    except (OSError, ValueError) as error:
        raise DataError(f'not a readable elevation tile: {error}') from error
    if pixels.ndim != 3 or pixels.shape[2] < 3:
        raise DataError('the elevation tile has no RGB channels')
    red, green, blue = pixels[:, :, 0], pixels[:, :, 1], pixels[:, :, 2]
    return (red * 256.0 + green + blue / 256.0) - 32768.0


def fetch_dem(
    box: Box,
    grid_size: int = DEM_GRID_SIZE,
    fetch: Fetch | None = None,
    cache_root: Path | None = None,
    cancel: threading.Event | None = None,
    clip_sea: bool = True,
) -> np.ndarray:
    """The height grid of a box, row 0 at the north edge and column 0 at the west.

    The grid points sit on the box edges: point (r, c) of an n x n grid lies at
    Mercator x = min_x + c * (max_x - min_x) / (n - 1) and
    y = max_y - r * (max_y - min_y) / (n - 1). The heights come from the
    Terrarium tiles of the zoom that fits the grid, mosaicked and interpolated
    at the grid points. With `clip_sea` the heights below zero become zero, so
    the sea stays empty.
    """
    if grid_size < 2:
        raise ValueError('grid_size must be at least 2')
    fetcher = fetch if fetch is not None else http_fetch
    bounds = box.mercator_bounds()
    zoom = zoom_for_resolution(box.mercator_m_per_pixel(grid_size), max_zoom=15)
    tiles = tiles_covering(bounds, zoom)
    first_x = min(x for x, _ in tiles)
    first_y = min(y for _, y in tiles)
    last_x = max(x for x, _ in tiles)
    last_y = max(y for _, y in tiles)

    mosaic = np.empty(
        ((last_y - first_y + 1) * TILE_SIZE, (last_x - first_x + 1) * TILE_SIZE),
        dtype=np.float32,
    )
    _fill_mosaic(mosaic, tiles, zoom, first_x, first_y, fetcher, cache_root, cancel)

    heights = _sample(mosaic, bounds, first_x, first_y, zoom, grid_size)
    return np.maximum(heights, 0.0) if clip_sea else heights


def build_query(box: Box, roads: bool, minor: bool, water: bool) -> str:
    """The Overpass QL query of a box; an empty string when nothing is asked for.

    The bbox after the first `out geom` clips the geometry of the roads and the
    waterways, so a way that leaves the box has null nodes for the parts outside
    it. The lakes, the river areas and the coastlines come whole: a clipped
    outline has no inside that could be filled.
    """
    bbox = _bbox(box)
    lines, areas = [], []
    if roads:
        classes = MAJOR_ROAD_CLASSES + (MINOR_ROAD_CLASSES if minor else ())
        lines.append(f'way["highway"~"^({"|".join(classes)})$"]{bbox};')
    if water:
        lines.append(f'way["waterway"~"^({"|".join(WATERWAY_CLASSES)})$"]{bbox};')
        areas.append(f'way["natural"="water"]{bbox};')
        areas.append(f'relation["natural"="water"]{bbox};')
        areas.append(f'way["natural"="coastline"]{bbox};')
    if not lines and not areas:
        return ''
    query = '[out:json][timeout:120];'
    if lines:
        query += f'({"".join(lines)});out geom{bbox} qt;'
    if areas:
        query += f'({"".join(areas)});out geom qt;'
    return query


@dataclass
class Way:
    """One line of the map: a road, a waterway, a water outline or a coastline."""

    kind: str
    cls: str
    major: bool
    points: np.ndarray


@dataclass
class WaterArea:
    """One lake or one piece of a river: closed rings of (lon, lat), and its islands."""

    outer: list[np.ndarray]
    inner: list[np.ndarray]


@dataclass
class MapFeatures:
    """The map features of a box: the roads and everything that is water.

    `water` has the lines to draw and `areas` the closed areas to fill, so a lake
    is in both of them. A coastline is only a line: `water.sea_rings` closes it.
    """

    roads: list[Way]
    water: list[Way]
    areas: list[WaterArea] = field(default_factory=list)


def parse_overpass(body: bytes) -> MapFeatures:
    """The roads and the water of an Overpass answer; junk raises DataError.

    A remark such as "runtime error: Query timed out" means the answer is not
    complete, even when it carries some elements: Overpass answers a timeout or
    a memory limit with HTTP 200 and what it has collected so far. Such an
    answer is rejected, so it is never written into the cache.
    """
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError) as error:
        raise DataError(f'the map data is not JSON: {error}') from error
    if not isinstance(payload, dict):
        raise DataError('the map data is not a JSON object')

    remark = payload.get('remark')
    if isinstance(remark, str) and any(
        word in remark.lower() for word in FATAL_REMARK_WORDS
    ):
        raise DataError(f'the map data is incomplete: {remark}')
    elements = payload.get('elements')
    if not isinstance(elements, list):
        raise DataError('the map data has no elements')

    roads: list[Way] = []
    water: list[Way] = []
    areas: list[WaterArea] = []
    outlines = _outline_ids(elements)
    for element in elements:
        if not isinstance(element, dict):
            continue
        if element.get('type') == 'relation':
            water.extend(_relation_ways(element))
            areas.extend(_relation_areas(element))
            continue
        kind, cls = _way_kind(element.get('tags'))
        if kind is None:
            continue
        if kind == 'water' and element.get('id') not in outlines:
            areas.extend(_way_areas(element))
        major = kind == 'road' and cls in MAJOR_ROAD_CLASSES
        for points in _geometry_runs(element.get('geometry')):
            way = Way(kind=kind, cls=cls, major=major, points=points)
            (roads if kind == 'road' else water).append(way)
    return MapFeatures(roads=roads, water=water, areas=areas)


def fetch_features(
    box: Box,
    roads: bool = True,
    water: bool = True,
    fetch: Fetch | None = None,
    cache_root: Path | None = None,
    cancel: threading.Event | None = None,
    min_water_fraction: float = 0.02,
) -> MapFeatures:
    """The roads and the water of a box, from the cache when it is fresh.

    Minor roads are asked for only when the box is small enough for them, and
    water outlines smaller than min_water_fraction of the box in both width and
    height are dropped: ponds are noise. An area that small stays when it is a
    piece of a larger water. The water lines are cut to the box.
    """
    if not roads and not water:
        return MapFeatures(roads=[], water=[])
    fetcher = fetch if fetch is not None else http_fetch
    query = build_query(box, roads, box.includes_minor_roads(), water)
    digest = hashlib.sha256(query.encode('utf-8')).hexdigest()
    path = cache_dir(cache_root) / 'overpass' / f'{digest}.json'

    features = _cached_features(path)
    if features is None:
        body, features = _post_overpass(query, fetcher, cancel)
        _write_cache(path, body)
    return MapFeatures(
        roads=features.roads,
        water=[
            way
            for way in _cut_to_box(features.water, box)
            if _large_enough(way, box, min_water_fraction)
        ],
        areas=_large_areas(features.areas, box, min_water_fraction),
    )


def _bbox(box: Box) -> str:
    """The bbox of a box in the order of Overpass: (south, west, north, east)."""
    west, south, east, north = box.lonlat_bounds()
    return f'({south:.6f},{west:.6f},{north:.6f},{east:.6f})'


def _check_cancel(cancel: threading.Event | None) -> None:
    """Stop the download when the caller has cancelled it."""
    if cancel is not None and cancel.is_set():
        raise Cancelled('the download was cancelled')


def _download(url: str, fetch: Fetch) -> bytes:
    """Download one URL; a failure is retried once, then it is a DataError."""
    last: Exception | None = None
    for _ in range(RETRIES + 1):
        try:
            return fetch(url, None, HTTP_TIMEOUT_S)
        except Exception as error:  # every failure becomes one readable DataError
            last = error
    raise DataError(f'could not download {url}: {last}')


def _terrarium_tile(
    zoom: int,
    x: int,
    y: int,
    fetch: Fetch,
    cache_root: Path | None,
    cancel: threading.Event | None,
) -> np.ndarray:
    """One elevation tile: from the cache when it is usable, else downloaded."""
    path = cache_dir(cache_root) / 'terrarium' / str(zoom) / str(x) / f'{y}.png'
    if path.exists():
        try:
            return _tile_heights(path.read_bytes())
        except (DataError, OSError):
            pass  # a broken file is downloaded again and replaced
    _check_cancel(cancel)
    body = _download(TERRARIUM_URL.format(z=zoom, x=x, y=y), fetch)
    heights = _tile_heights(body)
    _write_cache(path, body)
    return heights


def _fill_mosaic(
    mosaic: np.ndarray,
    tiles: list[tuple[int, int]],
    zoom: int,
    first_x: int,
    first_y: int,
    fetch: Fetch,
    cache_root: Path | None,
    cancel: threading.Event | None,
) -> None:
    """Download the tiles of a box in several threads and place them in the mosaic.

    Only the calling thread writes into the mosaic. A failure, or a cancel that
    reaches a tile, drops the tiles that have not started yet and ends the
    download: the caller gets the first error of the tiles.
    """
    with ThreadPoolExecutor(max_workers=TILE_WORKERS) as pool:
        futures = {
            pool.submit(_terrarium_tile, zoom, x, y, fetch, cache_root, cancel): (x, y)
            for x, y in tiles
        }
        try:
            for future, (x, y) in futures.items():
                heights = future.result()
                row = (y - first_y) * TILE_SIZE
                column = (x - first_x) * TILE_SIZE
                mosaic[row:row + TILE_SIZE, column:column + TILE_SIZE] = heights
        except BaseException:
            for future in futures:
                future.cancel()
            raise


def _tile_heights(png: bytes) -> np.ndarray:
    """A Terrarium tile of exactly TILE_SIZE x TILE_SIZE pixels."""
    heights = decode_terrarium(png)
    if heights.shape != (TILE_SIZE, TILE_SIZE):
        raise DataError(
            f'the elevation tile is {heights.shape[1]}x{heights.shape[0]} pixels,'
            f' not {TILE_SIZE}x{TILE_SIZE}'
        )
    return heights


def _sample(
    mosaic: np.ndarray,
    bounds: tuple[float, float, float, float],
    first_x: int,
    first_y: int,
    zoom: int,
    grid_size: int,
) -> np.ndarray:
    """Interpolate a tile mosaic at the grid points, which sit on the box edges."""
    min_x, min_y, max_x, max_y = bounds
    tile_span = WORLD_WIDTH_M / 2 ** zoom
    west, _, _, north = tile_mercator_bounds(first_x, first_y, zoom)
    steps = np.arange(grid_size, dtype=float)
    columns = min_x + steps * (max_x - min_x) / (grid_size - 1)
    rows = max_y - steps * (max_y - min_y) / (grid_size - 1)
    # A tile pixel center sits half a pixel inside the tile.
    pixel_columns = (columns - west) / tile_span * TILE_SIZE - 0.5
    pixel_rows = (north - rows) / tile_span * TILE_SIZE - 0.5
    grid = ndimage.map_coordinates(
        mosaic,
        np.meshgrid(pixel_rows, pixel_columns, indexing='ij'),
        order=1,
        mode='nearest',
    )
    return grid.astype(np.float32)


def _write_cache(path: Path, body: bytes) -> None:
    """Write a cache file next to its place and move it there in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp'
    )
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(body)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _is_fresh(path: Path) -> bool:
    """Whether a cache file exists and is younger than OVERPASS_CACHE_DAYS."""
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return False
    return age < OVERPASS_CACHE_DAYS * 24 * 60 * 60


def _cached_features(path: Path) -> MapFeatures | None:
    """The features of a fresh cache file, or None when it has to be downloaded."""
    if not _is_fresh(path):
        return None
    try:
        return parse_overpass(path.read_bytes())
    except (DataError, OSError):
        return None


def _post_overpass(
    query: str, fetch: Fetch, cancel: threading.Event | None
) -> tuple[bytes, MapFeatures]:
    """The body and the features of the first Overpass answer that parses."""
    body = b'data=' + urllib.parse.quote(query, safe='').encode('utf-8')
    last = 'no server answered'
    for url in OVERPASS_URLS:
        _check_cancel(cancel)
        try:
            answer = fetch(url, body, OVERPASS_TIMEOUT_S)
        except Exception as error:  # any failure of a mirror passes on to the next one
            last = f'{url}: {error}'
            continue
        try:
            features = parse_overpass(answer)
        except DataError as error:
            last = f'{url}: {error}'
            continue
        return answer, features
    raise DataError(f'could not get map data from Overpass: {last}')


def _geometry_runs(geometry) -> list[np.ndarray]:
    """Split an `out geom` geometry at its nulls into runs of at least two points.

    With `out geom(bbox)` a node outside the bbox is null, except for the first
    neighbor at an edge crossing, so a line that leaves the box comes back as
    several runs and the parts outside are null.
    """
    runs: list[np.ndarray] = []
    run: list[tuple[float, float]] = []
    for node in geometry or ():
        point = _node_point(node)
        if point is None:
            if len(run) >= 2:
                runs.append(np.array(run, dtype=float))
            run = []
        else:
            run.append(point)
    if len(run) >= 2:
        runs.append(np.array(run, dtype=float))
    return runs


def _node_point(node) -> tuple[float, float] | None:
    """The (lon, lat) of one geometry node, or None for a null."""
    if not isinstance(node, dict):
        return None
    try:
        return (float(node['lon']), float(node['lat']))
    except (KeyError, TypeError, ValueError):
        return None


def _way_kind(tags) -> tuple[str | None, str | None]:
    """The (kind, class) of a way from its tags, or (None, None) if we skip it."""
    if not isinstance(tags, dict):
        return (None, None)
    highway = tags.get('highway')
    if isinstance(highway, str):
        return ('road', highway)
    waterway = tags.get('waterway')
    if isinstance(waterway, str):
        return ('waterway', waterway)
    natural = tags.get('natural')
    if natural == 'water':
        return ('water', 'water')
    if natural == 'coastline':
        return ('coastline', 'coastline')
    return (None, None)


def _relation_ways(element: dict) -> list[Way]:
    """The water outlines of a relation: one Way per run of each member way."""
    ways: list[Way] = []
    for member in element.get('members') or ():
        if not isinstance(member, dict) or member.get('type') != 'way':
            continue
        for points in _geometry_runs(member.get('geometry')):
            ways.append(Way(kind='water', cls='water', major=False, points=points))
    return ways


def _outline_ids(elements: list) -> set[int]:
    """The ids of the ways that are an outer line of a water relation.

    Some lakes are tagged on the relation and on its outer way too. The way alone
    knows nothing about the islands, so it must not be filled as well.
    """
    return {
        member.get('ref')
        for element in elements
        if isinstance(element, dict) and element.get('type') == 'relation'
        for member in element.get('members') or ()
        if isinstance(member, dict)
        and member.get('type') == 'way'
        and member.get('role') != 'inner'
    }


def _way_areas(element: dict) -> list[WaterArea]:
    """The area of a water way, or nothing when its outline is not closed."""
    rings = join_rings(_geometry_runs(element.get('geometry')))
    return [WaterArea(outer=rings, inner=[])] if rings else []


def _relation_areas(element: dict) -> list[WaterArea]:
    """The area of a water relation, or nothing when no outer ring closes."""
    outer: list[np.ndarray] = []
    inner: list[np.ndarray] = []
    for member in element.get('members') or ():
        if not isinstance(member, dict) or member.get('type') != 'way':
            continue
        lines = inner if member.get('role') == 'inner' else outer
        lines.extend(_geometry_runs(member.get('geometry')))
    rings = join_rings(outer)
    return [WaterArea(outer=rings, inner=join_rings(inner))] if rings else []


def _cut_to_box(ways: list[Way], box: Box) -> list[Way]:
    """The ways without the segments that lie on the far side of a box edge.

    A segment that crosses the edge stays whole, so a line still reaches the edge
    of the picture and no coastline gets a gap inside it.
    """
    west, south, east, north = box.lonlat_bounds()
    cut = []
    for way in ways:
        lon, lat = way.points[:, 0], way.points[:, 1]
        near = np.ones(lon.size - 1, dtype=bool)
        for values, low, high in ((lon, west, east), (lat, south, north)):
            near &= np.maximum(values[:-1], values[1:]) >= low
            near &= np.minimum(values[:-1], values[1:]) <= high
        if near.all():
            cut.append(way)
            continue
        edges = np.flatnonzero(np.diff(np.concatenate(([0], near, [0]))))
        for start, stop in zip(edges[::2].tolist(), edges[1::2].tolist()):
            cut.append(replace(way, points=way.points[start:stop + 1]))
    return cut


def _large_areas(
    areas: list[WaterArea], box: Box, min_fraction: float
) -> list[WaterArea]:
    """The areas that are large, and the small ones that share a node with them.

    A river is mapped in pieces, and a lock or a short piece under a bridge is
    smaller than a pond. Without it the filled river would have a gap.
    """
    large = [
        any(_spans(ring, box, min_fraction) for ring in area.outer) for area in areas
    ]
    if all(large):
        return areas
    by_node: dict[tuple[float, float], list[int]] = {}
    nodes = [
        {tuple(node) for ring in area.outer + area.inner for node in ring.tolist()}
        for area in areas
    ]
    for index, own in enumerate(nodes):
        for node in own:
            by_node.setdefault(node, []).append(index)
    waiting = [index for index, is_large in enumerate(large) if is_large]
    while waiting:
        for node in nodes[waiting.pop()]:
            for neighbor in by_node.pop(node, ()):
                if not large[neighbor]:
                    large[neighbor] = True
                    waiting.append(neighbor)
    return [area for area, is_large in zip(areas, large) if is_large]


def _large_enough(way: Way, box: Box, min_fraction: float) -> bool:
    """Whether a water outline covers enough of the box to be drawn."""
    return way.kind != 'water' or _spans(way.points, box, min_fraction)


def _spans(points: np.ndarray, box: Box, min_fraction: float) -> bool:
    """Whether a line is as wide or as high as this fraction of the box."""
    if min_fraction <= 0.0:
        return True
    lon = points[:, 0]
    lat = points[:, 1]
    west, north = box.to_normalized(float(lon.min()), float(lat.max()))
    east, south = box.to_normalized(float(lon.max()), float(lat.min()))
    return east - west >= min_fraction or south - north >= min_fraction
