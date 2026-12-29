# render.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drawing a wallpaper: the contours, the streets and the picture metadata.

Every line is collected in a batch that shares a width, a color bin and an
opacity, so a picture costs a few hundred strokes instead of one per contour
line and the SVG stays small. Geometry is normalized to 0..1 and scaled to the
pixel size when it goes into a path.
"""

import io
import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from xml.sax.saxutils import escape

import cairo
import numpy as np
from PIL import Image, PngImagePlugin
from scipy import ndimage

from .contours import (
    DEFAULT_LINE_COUNT,
    DEFAULT_SMOOTHING,
    ContourSet,
    fill_nan,
    generate_contours,
    smooth_dem,
)
from .data import MapFeatures, Way
from .geo import Box
from .palettes import (
    COLOR_BINS,
    DEFAULT_DARK_TONE,
    DEFAULT_LIGHT_TONE,
    PRESETS,
    ColorMode,
    Palette,
    angle_gradient_endpoints,
    background_color,
    bin_colors,
    bin_index,
    fade_alpha,
    light_color,
    light_variant,
    parse_hex,
    sample,
)
from .wallpaper import FORMATS
from .water import SmoothLines, clip_ring, oriented, sea_rings

#: Side of the finished wallpaper in pixels; the line widths are given for it.
FINAL_SIZE = 4096

CREDITS = (
    'Map data © OpenStreetMap contributors (ODbL). '
    'Elevation data: Terrain Tiles (Mapzen, AWS Open Data) '
    'from SRTM, GMTED2010, ETOPO1, EU-DEM (Copernicus) and other sources.'
)
SOFTWARE = 'Mapground 0.1.0'

# Line widths in pixels at FINAL_SIZE; they scale with the picture.
CONTOUR_WIDTH = 2.2
INDEX_WIDTH = 4.4
MINOR_ROAD_WIDTH = 1.6
MAJOR_ROAD_WIDTH = 4.0
MOTORWAY_ROAD_WIDTH = 5.5
WATERWAY_WIDTH = 2.0
WATER_WIDTH = 1.4
COASTLINE_WIDTH = 2.0
PEAK_WIDTH = 2.2
PEAK_HALF_LENGTH = 16.0

#: A line is never thinner than this, or it disappears at preview sizes.
MIN_WIDTH = 0.6

#: The color bin of a batch that draws all the water in one color.
WATER_BIN = -1

#: Filled water reaches this far over the edge of the picture, in 0..1, so that
#: the edge itself is never the soft border of a shape.
FILL_MARGIN = 0.01

#: How strong the palette color of filled water is, 0 being the background. In
#: its full color the water would swallow the streets on the bridges, which take
#: the same color from the palette. A water color of its own is not muted.
PALETTE_FILL_STRENGTH = 0.4

#: In the combined style the contours step back behind the streets.
COMBINED_CONTOUR_ALPHA = 0.5

#: The high roads of the streets style get the thickest line.
MOTORWAY_CLASSES = frozenset({'motorway', 'motorway_link', 'trunk', 'trunk_link'})

#: Color stops of the gradient of the position color mode.
GRADIENT_STOPS = 16

#: Smoothing of the grid behind `Scene.height_t`.
HEIGHT_SMOOTHING = 0.15

#: The metadata keys of the picture files.
XMP_KEY = 'XML:com.adobe.xmp'
XMP_SOURCE = 'OpenStreetMap; Terrain Tiles'


class Style(Enum):
    """What a wallpaper shows."""

    CONTOURS = 'contours'
    STREETS = 'streets'
    COMBINED = 'combined'


STYLE_NAMES = {
    Style.CONTOURS: 'Contours',
    Style.STREETS: 'Streets',
    Style.COMBINED: 'Contours and Streets',
}


@dataclass(frozen=True)
class RenderOptions:
    """Everything the user can change about one picture."""

    style: Style = Style.CONTOURS
    palette: Palette = PRESETS[0]
    color_mode: ColorMode = ColorMode.HEIGHT
    angle_deg: float = 0.0
    line_count: int = DEFAULT_LINE_COUNT
    smoothing: float = DEFAULT_SMOOTHING
    peaks: bool = True
    index_lines: bool = False
    fade: bool = True
    water: bool = True
    light_tone: float = DEFAULT_LIGHT_TONE
    dark_tone: float = DEFAULT_DARK_TONE
    water_color: str | None = None
    water_fill: bool = False


def needs_roads(options: RenderOptions) -> bool:
    """Whether the style draws the streets."""
    return options.style in (Style.STREETS, Style.COMBINED)


def needs_features(options: RenderOptions) -> bool:
    """Whether a picture needs the map data of the box."""
    return needs_roads(options) or options.water


class Scene:
    """The data of one box; caches derived data so many renderings of the same box are cheap.

    Thread-safe: the caches sit behind one lock, so a gallery can render the
    styles and the palettes of a box from several threads.
    """

    def __init__(
        self,
        box: Box,
        dem: np.ndarray,
        features: MapFeatures | None = None,
        place_name: str = 'Map',
    ):
        self.box = box
        self.dem = np.asarray(dem, dtype=float)
        self.features = features
        self.place_name = place_name
        self._lock = threading.RLock()
        self._contours: dict[tuple[int, float], ContourSet] = {}
        self._height_grid: np.ndarray | None = None
        self._height_range: tuple[float, float] | None = None
        self._projected: list[tuple[Way, np.ndarray, np.ndarray]] | None = None
        self._water_shapes: list[tuple[list[np.ndarray], float]] | None = None
        self._shores: SmoothLines | None = None

    def with_features(self, features: MapFeatures | None) -> "Scene":
        """A new Scene of the same box, heights and place with these features; shares the cached contours and height grid (not the projected ways)."""
        scene = Scene(self.box, self.dem, features, self.place_name)
        with self._lock:
            scene._contours = dict(self._contours)
            scene._height_grid = self._height_grid
            scene._height_range = self._height_range
        return scene

    def contours(
        self, line_count: int = DEFAULT_LINE_COUNT, smoothing: float = DEFAULT_SMOOTHING
    ) -> ContourSet:
        """The contour lines and the peaks of the box, cached per slider position."""
        key = (int(line_count), round(float(smoothing), 3))
        with self._lock:
            found = self._contours.get(key)
            if found is None:
                found = generate_contours(self.dem, line_count=key[0], smoothing=key[1])
                self._contours[key] = found
            return found

    def height_t(self, u, v) -> np.ndarray:
        """Normalized height 0..1 at normalized coordinates (u, v), bilinear.

        The grid is filled and gently smoothed, so the heights follow the land
        and not the noise of a single tile pixel; the range is the first to the
        99.5th percentile, like the contour levels.
        """
        grid = self._height_source()
        # map_coordinates wants one coordinate array, so the pair is flattened
        # and the result is folded back to the shape the caller gave.
        columns, rows = np.broadcast_arrays(
            np.asarray(u, dtype=float), np.asarray(v, dtype=float)
        )
        if grid.ndim != 2 or 0 in grid.shape:
            return np.zeros(columns.shape)
        low, high = self._range_source()
        flat_rows = rows.ravel() * (grid.shape[0] - 1)
        flat_columns = columns.ravel() * (grid.shape[1] - 1)
        values = ndimage.map_coordinates(
            grid, [flat_rows, flat_columns], order=1, mode='nearest'
        )
        if high <= low:
            return np.zeros(columns.shape)
        return np.clip((values - low) / (high - low), 0.0, 1.0).reshape(columns.shape)

    def projected(self) -> list[tuple[Way, np.ndarray, np.ndarray]]:
        """The ways of the box as (way, points (n, 2) in 0..1, height per vertex)."""
        with self._lock:
            if self._projected is None:
                self._projected = self._project(self.features)
            return self._projected

    def water_shapes(self) -> list[tuple[list[np.ndarray], float]]:
        """The water to fill as (rings in 0..1, height): each lake, river piece and the sea.

        The rings are for one fill with the nonzero winding rule, see `water`. A
        shape has one height, because the surface of water is flat.
        """
        with self._lock:
            if self._water_shapes is None:
                self._water_shapes = self._shape_water(self.features)
            return self._water_shapes

    def _height_source(self) -> np.ndarray:
        """The filled and smoothed height grid behind `height_t`, cached."""
        with self._lock:
            if self._height_grid is None:
                self._height_grid = smooth_dem(fill_nan(self.dem), HEIGHT_SMOOTHING)
            return self._height_grid

    def _range_source(self) -> tuple[float, float]:
        """The robust height range behind `height_t`, cached."""
        with self._lock:
            if self._height_range is None:
                grid = self._height_source()
                if grid.ndim != 2 or grid.size == 0 or not np.isfinite(grid).all():
                    self._height_range = (0.0, 0.0)
                else:
                    low, high = np.percentile(grid, [1.0, 99.5])
                    self._height_range = (float(low), float(high))
            return self._height_range

    def _project(
        self, features: MapFeatures | None
    ) -> list[tuple[Way, np.ndarray, np.ndarray]]:
        """Project the ways of the box once, roads first and water after them.

        The water is smoothed on the way, the streets are not.
        """
        if features is None:
            return []
        rivers = SmoothLines(
            [self._normalize(way.points) for way in features.water if way.kind == 'waterway']
        )
        projected = []
        for way in list(features.roads) + list(features.water):
            points = np.asarray(way.points, dtype=float)
            if points.ndim != 2 or points.shape[0] < 2 or points.shape[1] < 2:
                continue
            normalized = self._normalize(points)
            if way.kind == 'waterway':
                normalized = rivers.apply(normalized)
            elif way.kind != 'road':
                normalized = self._shore_lines().apply(normalized)
            projected.append(
                (way, normalized, self.height_t(normalized[:, 0], normalized[:, 1]))
            )
        return projected

    def _shape_water(
        self, features: MapFeatures | None
    ) -> list[tuple[list[np.ndarray], float]]:
        """Clip the water areas of the box once, and close the sea at its edge."""
        if features is None:
            return []
        shapes = []
        for area in features.areas:
            outer = self._clip_rings(area.outer, True)
            if outer:
                shapes.append(outer + self._clip_rings(area.inner, False))
        sea = sea_rings(
            [
                self._shore_lines().apply(self._normalize(way.points))
                for way in features.water
                if way.kind == 'coastline'
            ]
        )
        if sea:
            shapes.append(sea)
        return [(rings, self._shore_height(rings)) for rings in shapes]

    def _shore_lines(self) -> SmoothLines:
        """The smooth shores of the lakes, the rivers and the sea, cached.

        The outlines and the filled areas both take them, so they fit together.
        """
        with self._lock:
            if self._shores is None:
                features = self.features
                lines, rings = [], []
                for way in features.water:
                    if way.kind == 'coastline':
                        rings.append(self._normalize(way.points))
                    elif way.kind == 'water':
                        lines.append(self._normalize(way.points))
                for area in features.areas:
                    rings.extend(self._closed_rings(area.outer, True))
                    rings.extend(self._closed_rings(area.inner, False))
                self._shores = SmoothLines(lines, rings)
            return self._shores

    def _closed_rings(self, rings: list[np.ndarray], clockwise: bool) -> list[np.ndarray]:
        """Lon/lat rings, normalized, in one direction and with the first point repeated."""
        turned = [oriented(self._normalize(ring), clockwise) for ring in rings]
        return [np.concatenate((ring, ring[:1])) for ring in turned]

    def _clip_rings(self, rings: list[np.ndarray], clockwise: bool) -> list[np.ndarray]:
        """The parts of lon/lat rings in the picture, smooth and in one direction."""
        found = []
        for ring in self._closed_rings(rings, clockwise):
            clipped = clip_ring(self._shore_lines().apply(ring)[:-1], FILL_MARGIN)
            if clipped is not None:
                found.append(clipped)
        return found

    def _shore_height(self, rings: list[np.ndarray]) -> float:
        """The height of a water shape: the median along its shore."""
        shore = np.concatenate(rings)
        return float(np.median(self.height_t(shore[:, 0], shore[:, 1])))

    def _normalize(self, points: np.ndarray) -> np.ndarray:
        """Lon/lat points as (n, 2) normalized coordinates of the box."""
        return np.column_stack(self.box.to_normalized(points[:, 0], points[:, 1]))


def wallpaper_title(scene: Scene, options: RenderOptions) -> str:
    """The title of a picture: place, style and palette."""
    return f'{scene.place_name} – {STYLE_NAMES[options.style]} ({options.palette.name})'


def draw(
    ctx: cairo.Context, scene: Scene, options: RenderOptions, size: int, dark: bool = True
) -> None:
    """Draw one wallpaper into a cairo context of a size x size picture."""
    _Painter(scene, options, size, dark).paint(ctx)


def render_surface(
    scene: Scene, options: RenderOptions, size: int, dark: bool = True
) -> cairo.ImageSurface:
    """Render one wallpaper into a size x size ARGB32 surface."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(size), int(size))
    draw(cairo.Context(surface), scene, options, int(size), dark)
    surface.flush()
    return surface


def write_image(
    scene: Scene,
    options: RenderOptions,
    path: Path,
    fmt: str,
    size: int = FINAL_SIZE,
    dark: bool = True,
) -> None:
    """Write one wallpaper file; `fmt` is one of wallpaper.FORMATS."""
    if fmt not in FORMATS:
        raise ValueError(f'unknown wallpaper format: {fmt!r}')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = _WRITERS[fmt]
    _write_atomically(path, lambda temporary: writer(scene, options, temporary, size, dark))


def write_wallpaper(
    scene: Scene,
    options: RenderOptions,
    fmt: str,
    light_path: Path,
    dark_path: Path,
    size: int = FINAL_SIZE,
) -> None:
    """Write the light and the dark picture of one wallpaper."""
    write_image(scene, options, light_path, fmt, size=size, dark=False)
    write_image(scene, options, dark_path, fmt, size=size, dark=True)


class _Painter:
    """Collects the paths of one picture into batches and strokes each of them once."""

    def __init__(self, scene: Scene, options: RenderOptions, size: int, dark: bool):
        self.scene = scene
        self.options = options
        self.size = float(size)
        self.palette = options.palette if dark else light_variant(options.palette)
        tone = options.dark_tone if dark else options.light_tone
        self.background = parse_hex(background_color(dark, tone))
        self.colors = bin_colors(self.palette)
        # One color for all the water, made light enough for the light paper.
        self.water_rgb = None
        if options.water_color is not None:
            color = options.water_color if dark else light_color(options.water_color)
            self.water_rgb = parse_hex(color)
        self.grid = 0.25 if size >= 1024 else 0.5
        self.batches: dict[tuple[float, int, float], list[tuple[np.ndarray, bool]]] = {}
        self.gradients: dict[tuple[float, float], cairo.LinearGradient] = {}

    def paint(self, ctx: cairo.Context) -> None:
        """Fill the background, collect every line and stroke the batches."""
        ctx.set_source_rgb(*self.background)
        ctx.paint()
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)

        contours = None
        if self.options.style in (Style.CONTOURS, Style.COMBINED):
            contours = self.scene.contours(
                self.options.line_count, self.options.smoothing
            )
            self._add_contours(contours)
        if self.options.water:
            self._add_water()
            if self.options.water_fill:
                # The fill covers the contours and the center lines of the rivers,
                # and the streets come after it, so the bridges stay visible.
                self._stroke(ctx)
                self.batches.clear()
                self._fill_water(ctx)
        if needs_roads(self.options):
            self._add_roads()
        if contours is not None and self.options.peaks:
            self._add_peaks(contours)
        self._stroke(ctx)

    def _add_contours(self, contours: ContourSet) -> None:
        """Add the contour lines, with the index lines thicker when asked."""
        scale = self._contour_alpha()
        for line in contours.lines:
            base = (
                INDEX_WIDTH
                if self.options.index_lines and line.is_index
                else CONTOUR_WIDTH
            )
            points = self._simplify(np.asarray(line.points) * self.size)
            if points is not None:
                self._add(points, self._width(base), line.t, scale, line.closed)

    def _add_peaks(self, contours: ContourSet) -> None:
        """Add the crosses of the summits."""
        scale = self._contour_alpha()
        width = self._width(PEAK_WIDTH)
        half = PEAK_HALF_LENGTH * self.size / FINAL_SIZE
        for peak in contours.peaks:
            x = peak.x * self.size
            y = peak.y * self.size
            for arm in (
                np.array([[x - half, y], [x + half, y]]),
                np.array([[x, y - half], [x, y + half]]),
            ):
                points = self._simplify(arm)
                if points is not None:
                    self._add(points, width, peak.t, scale)

    def _add_roads(self) -> None:
        """Add the roads, each way split where its height bin changes.

        The minor roads go first, so the major ones are stroked on top of them.
        """
        ways = [entry for entry in self.scene.projected() if entry[0].kind == 'road']
        for major in (False, True):
            for way, points, heights in ways:
                if self._is_major(way) is major:
                    self._add_runs(points * self.size, heights, self._road_width(way))

    def _add_water(self) -> None:
        """Add the waterways, the water outlines and the coastline.

        With one color for the water each way is a single path; without one the
        ways are split where their height bin changes, as the roads are.
        """
        for way, points, heights in self.scene.projected():
            if way.kind == 'road':
                continue
            width = self._water_width(way)
            if self.water_rgb is None:
                self._add_runs(points * self.size, heights, width)
                continue
            path = self._simplify(points * self.size)
            if path is not None:
                # The height only picks the bins, and the water has its own.
                self._add(path, width, 0.0, 1.0, fade=False, color_bin=WATER_BIN)

    def _fill_water(self, ctx: cairo.Context) -> None:
        """Fill the lakes, the rivers and the sea, one path for each color.

        One path makes one shape of the pieces of a river: filled one by one, the
        soft borders of two neighbors would leave a thin line between them.
        """
        by_bin: dict[int, list[np.ndarray]] = {}
        for rings, t in self.scene.water_shapes():
            if self.water_rgb is not None:
                color_bin = WATER_BIN
            elif self.options.color_mode is ColorMode.ANGLE:
                color_bin = 0
            else:
                color_bin = bin_index(t)
            by_bin.setdefault(color_bin, []).extend(rings)
        strength = PALETTE_FILL_STRENGTH if self.water_rgb is None else 1.0
        ctx.set_fill_rule(cairo.FILL_RULE_WINDING)
        for color_bin, rings in by_bin.items():
            self._set_source(ctx, color_bin, 1.0, strength)
            for ring in rings:
                points = self._simplify(ring * self.size)
                if points is not None:
                    self._trace(ctx, points, True)
            ctx.fill()

    def _add_runs(self, points: np.ndarray, heights: np.ndarray, width: float) -> None:
        """Split a way into runs of one height bin, so it changes color along its length.

        Roads and water keep full opacity: they take their color from the
        height bin or the angle gradient, but only the contours fade out.
        """
        if points.shape[0] < 2 or heights.size != points.shape[0]:
            return
        bins = _bin_indices(0.5 * (heights[:-1] + heights[1:]))
        cuts = np.flatnonzero(bins[1:] != bins[:-1]) + 1
        starts = np.concatenate(([0], cuts))
        stops = np.concatenate((cuts, [bins.size]))
        for start, stop in zip(starts.tolist(), stops.tolist()):
            run = self._simplify(points[start:stop + 1])
            if run is not None:
                self._add(
                    run,
                    width,
                    float(heights[start:stop + 1].mean()),
                    1.0,
                    fade=False,
                )

    def _add(
        self,
        points: np.ndarray,
        width: float,
        t: float,
        alpha_scale: float,
        closed: bool = False,
        fade: bool = True,
        color_bin: int | None = None,
    ) -> None:
        """Put one simplified path into the batch of its width, color bin and opacity.

        `fade` asks for the low-elevation fade, which belongs to the contours
        alone; a line that passes False is opaque apart from `alpha_scale`.
        `color_bin` overrides the bin that t would give, for the water.
        """
        angle = self.options.color_mode is ColorMode.ANGLE
        if color_bin is None:
            color_bin = 0 if angle else bin_index(t)
        alpha_bin = bin_index(t)
        faded = fade_alpha((alpha_bin + 0.5) / COLOR_BINS, self.options.fade and fade)
        alpha = round(faded * alpha_scale, 4)
        key = (width, color_bin, alpha)
        self.batches.setdefault(key, []).append((points, closed))

    def _stroke(self, ctx: cairo.Context) -> None:
        """Stroke every batch as one path of many sub-paths."""
        for (width, color_bin, alpha), paths in self.batches.items():
            self._set_source(ctx, color_bin, alpha)
            ctx.set_line_width(width)
            for points, closed in paths:
                self._trace(ctx, points, closed)
            ctx.stroke()

    @staticmethod
    def _trace(ctx: cairo.Context, points: np.ndarray, closed: bool) -> None:
        """Add one sub-path to the current path of the context."""
        xs = points[:, 0].tolist()
        ys = points[:, 1].tolist()
        ctx.move_to(xs[0], ys[0])
        for x, y in zip(xs[1:], ys[1:]):
            ctx.line_to(x, y)
        if closed:
            ctx.close_path()

    def _set_source(
        self, ctx: cairo.Context, color_bin: int, alpha: float, strength: float = 1.0
    ) -> None:
        """Select the color of a batch: the water, a palette color, or the angle gradient.

        A strength below 1 mixes the color with the background. Unlike an opacity
        that still covers the lines below.
        """
        if color_bin == WATER_BIN and self.water_rgb is not None:
            ctx.set_source_rgba(*self._muted(self.water_rgb, strength), alpha)
        elif self.options.color_mode is ColorMode.ANGLE:
            ctx.set_source(self._gradient(alpha, strength))
        else:
            ctx.set_source_rgba(*self._muted(self.colors[color_bin], strength), alpha)

    def _muted(
        self, rgb: tuple[float, float, float], strength: float
    ) -> tuple[float, ...]:
        """A color mixed with the background; strength 1 is the color itself."""
        return tuple(
            strength * channel + (1.0 - strength) * paper
            for channel, paper in zip(rgb, self.background)
        )

    def _gradient(self, alpha: float, strength: float = 1.0) -> cairo.LinearGradient:
        """The position gradient, cached per opacity and strength."""
        key = (alpha, strength)
        found = self.gradients.get(key)
        if found is None:
            x0, y0, x1, y1 = angle_gradient_endpoints(self.options.angle_deg, self.size)
            found = cairo.LinearGradient(x0, y0, x1, y1)
            for index in range(GRADIENT_STOPS):
                position = index / (GRADIENT_STOPS - 1)
                red, green, blue = self._muted(sample(self.palette, position), strength)
                found.add_color_stop_rgba(position, red, green, blue, alpha)
            self.gradients[key] = found
        return found

    def _simplify(self, points: np.ndarray) -> np.ndarray | None:
        """Round a path to the pixel grid and drop the points that repeat."""
        array = np.asarray(points, dtype=float)
        if array.ndim != 2 or array.shape[0] < 2:
            return None
        rounded = np.round(array / self.grid) * self.grid
        keep = np.ones(rounded.shape[0], dtype=bool)
        keep[1:] = np.any(rounded[1:] != rounded[:-1], axis=1)
        rounded = rounded[keep]
        return rounded if rounded.shape[0] >= 2 else None

    def _width(self, base: float) -> float:
        """A line width for this picture, never thinner than MIN_WIDTH."""
        return max(MIN_WIDTH, base * self.size / FINAL_SIZE)

    def _contour_alpha(self) -> float:
        """The opacity scale of the contours: they step back in the combined style."""
        return COMBINED_CONTOUR_ALPHA if self.options.style is Style.COMBINED else 1.0

    def _road_width(self, way: Way) -> float:
        """The width of a road: motorways thickest, then the other major roads."""
        if way.cls in MOTORWAY_CLASSES:
            return self._width(MOTORWAY_ROAD_WIDTH)
        if self._is_major(way):
            return self._width(MAJOR_ROAD_WIDTH)
        return self._width(MINOR_ROAD_WIDTH)

    @staticmethod
    def _is_major(way: Way) -> bool:
        """Whether a road belongs to the thick group, which is drawn last."""
        return way.major or way.cls in MOTORWAY_CLASSES

    def _water_width(self, way: Way) -> float:
        """The width of water: rivers and coasts are lines, a lake is an outline."""
        if way.kind == 'water':
            return self._width(WATER_WIDTH)
        if way.kind == 'coastline':
            return self._width(COASTLINE_WIDTH)
        return self._width(WATERWAY_WIDTH)


def _bin_indices(t: np.ndarray) -> np.ndarray:
    """The array version of palettes.bin_index, for the segments of a way."""
    return np.minimum((np.clip(t, 0.0, 1.0) * COLOR_BINS).astype(int), COLOR_BINS - 1)


def _write_atomically(path: Path, writer) -> None:
    """Write a file next to its place and move it there in one step."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    os.close(handle)
    temporary = Path(name)
    try:
        writer(temporary)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _write_png(
    scene: Scene, options: RenderOptions, path: Path, size: int, dark: bool
) -> None:
    """Write a PNG with a title, the credits, the version and an XMP packet."""
    surface = render_surface(scene, options, size, dark)
    buffer = io.BytesIO()
    surface.write_to_png(buffer)
    buffer.seek(0)
    with Image.open(buffer) as picture:
        opaque = picture.convert('RGB')
    info = PngImagePlugin.PngInfo()
    info.add_text('Title', wallpaper_title(scene, options))
    info.add_text('Copyright', CREDITS)
    info.add_text('Software', SOFTWARE)
    info.add_itxt(XMP_KEY, _xmp_packet(scene, options))
    opaque.save(path, 'PNG', pnginfo=info)


def _write_svg(
    scene: Scene, options: RenderOptions, path: Path, size: int, dark: bool
) -> None:
    """Write an SVG with a title and an RDF block of the same metadata."""
    buffer = io.BytesIO()
    surface = cairo.SVGSurface(buffer, int(size), int(size))
    try:
        draw(cairo.Context(surface), scene, options, int(size), dark)
    finally:
        surface.finish()
    text = buffer.getvalue().decode('utf-8')
    path.write_text(_svg_with_metadata(text, scene, options), encoding='utf-8')


def _write_jxl(
    scene: Scene, options: RenderOptions, path: Path, size: int, dark: bool
) -> None:
    """Write a JPEG XL through cjxl, from a PNG that carries the metadata."""
    cjxl = shutil.which('cjxl')
    if cjxl is None:
        raise RuntimeError('cjxl not found')
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        png = Path(folder) / 'picture.png'
        jxl = Path(folder) / 'picture.jxl'
        _write_png(scene, options, png, size, dark)
        try:
            # -d 0 is lossless. The lossy -d 1 left blotches in the flat background
            # beside the thin lines and smeared them; lossless costs about a fifth
            # more bytes and is still smaller than the PNG and the SVG.
            subprocess.run(
                [cjxl, str(png), str(jxl), '-d', '0', '-e', '7', '--quiet'],
                check=True,
                capture_output=True,
            )
        except subprocess.CalledProcessError as error:
            complaint = error.stderr.decode('utf-8', 'replace').strip()
            raise RuntimeError(f'cjxl failed: {complaint}') from error
        os.replace(jxl, path)


_WRITERS = {'png': _write_png, 'svg': _write_svg, 'jxl': _write_jxl}


def _xmp_packet(scene: Scene, options: RenderOptions) -> str:
    """The XMP packet of a picture: title, rights and source."""
    title = escape(wallpaper_title(scene, options))
    rights = escape(CREDITS)
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{title}</rdf:li></rdf:Alt></dc:title>\n'
        f'<dc:rights><rdf:Alt><rdf:li xml:lang="x-default">{rights}</rdf:li>'
        '</rdf:Alt></dc:rights>\n'
        f'<dc:source>{XMP_SOURCE}</dc:source>\n'
        '</rdf:Description>\n'
        '</rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>'
    )


def _svg_with_metadata(text: str, scene: Scene, options: RenderOptions) -> str:
    """Insert the title and the RDF block right after the root element of an SVG."""
    start = text.find('<svg')
    if start < 0:
        raise ValueError('cairo wrote no svg root element')
    end = text.find('>', start)
    if end < 0:
        raise ValueError('the svg root element is not closed')
    title = escape(wallpaper_title(scene, options))
    insert = (
        f'\n<title>{title}</title>\n'
        '<metadata>\n'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
        ' xmlns:cc="http://creativecommons.org/ns#"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        '<cc:Work rdf:about="">\n'
        f'<dc:title>{title}</dc:title>\n'
        f'<dc:rights>{escape(CREDITS)}</dc:rights>\n'
        f'<dc:source>{XMP_SOURCE}</dc:source>\n'
        '</cc:Work>\n'
        '</rdf:RDF>\n'
        '</metadata>'
    )
    return text[:end + 1] + insert + text[end + 1:]
