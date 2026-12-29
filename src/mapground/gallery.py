# gallery.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The gallery: for one box, a preview of every style with every preset palette.

The page starts a `SceneLoader` when it is made, so the heights are on their
way while the user still looks at the map, and one `RenderQueue` draws the
previews. The contour previews come with the heights; the street and the
combined ones come when the map data has arrived. Until then their tiles are
insensitive and a row says what is loading.
"""

from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, GObject, Gtk  # noqa: E402

from . import framing, textures  # noqa: E402
from .geo import Box  # noqa: E402
from .loader import RenderJob, RenderQueue, SceneLoader  # noqa: E402
from .palettes import PRESETS, Palette  # noqa: E402
from .render import STYLE_NAMES, RenderOptions, Scene, Style  # noqa: E402

#: Side of a preview in pixels, times the scale factor of the page.
TILE_SIZE = 200

#: The styles of the gallery, in the order their sections appear.
GALLERY_STYLES = (Style.CONTOURS, Style.STREETS, Style.COMBINED)

#: The styles that need the streets and the water as well as the heights.
MAP_STYLES = (Style.STREETS, Style.COMBINED)

#: Sides of the spinner of the loading page and of the spinner of a status row.
LOADING_SPINNER_SIZE = 32
STATUS_SPINNER_SIZE = 16

#: Space between the picture of a tile, its name and the neighbours.
TILE_SPACING = 6
SECTION_SPACING = 12
FLOW_SPACING = 12

#: What a status row says while the map data is on its way, and when it failed.
LOADING_MAP = _('Loading streets and water…')
MAP_ERROR = _('Streets could not be loaded: {}')


class GalleryTile(Gtk.FlowBoxChild):
    """One preview: the picture of a style with a palette and the palette name."""

    def __init__(self, style: Style, palette: Palette) -> None:
        super().__init__()
        self.style = style
        self.palette = palette
        self.set_tooltip_text(f'{STYLE_NAMES[style]} · {palette.name}')

        self.picture = Gtk.Picture()
        self.picture.set_content_fit(Gtk.ContentFit.COVER)
        self.picture.set_can_shrink(True)
        self.picture.set_size_request(TILE_SIZE, TILE_SIZE)
        self.picture.add_css_class('card')
        self.picture.set_overflow(Gtk.Overflow.HIDDEN)

        self.spinner = Adw.Spinner()
        self.spinner.set_size_request(LOADING_SPINNER_SIZE, LOADING_SPINNER_SIZE)
        self.spinner.set_halign(Gtk.Align.CENTER)
        self.spinner.set_valign(Gtk.Align.CENTER)

        overlay = Gtk.Overlay()
        overlay.set_child(self.picture)
        overlay.add_overlay(self.spinner)

        # The flow box makes a tile wider than the 200 px picture, and with
        # content-fit COVER a picture wider than it is tall crops the square
        # preview on the left and on the right. The frame keeps the picture area
        # square, so the tile shows the whole preview and the card keeps its
        # rounded corners.
        frame = Gtk.AspectFrame(ratio=1.0, obey_child=False)
        frame.set_child(overlay)

        name = Gtk.Label(label=palette.name)
        name.add_css_class('caption')

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=TILE_SPACING)
        box.append(frame)
        box.append(name)
        self.set_child(box)

    def show_texture(self, texture) -> None:
        """Show the finished picture in place of the spinner."""
        self.picture.set_paintable(texture)
        self.spinner.set_visible(False)


class StatusRow(Gtk.Box):
    """The row above a section that needs the map data: loading, or failed."""

    def __init__(self, on_retry) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._on_retry = on_retry

        self.spinner = Adw.Spinner()
        self.spinner.set_size_request(STATUS_SPINNER_SIZE, STATUS_SPINNER_SIZE)

        self.label = Gtk.Label(label=LOADING_MAP, xalign=0)
        self.label.add_css_class('caption')
        self.label.set_hexpand(True)

        self.retry_button = Gtk.Button(label=_('Try Again'))
        self.retry_button.add_css_class('flat')
        self.retry_button.set_visible(False)
        self.retry_button.connect('clicked', self._on_retry_clicked)

        self.append(self.spinner)
        self.append(self.label)
        self.append(self.retry_button)

    def show_loading(self) -> None:
        """Say again that the streets and the water are on their way."""
        self.spinner.set_visible(True)
        self.label.set_text(LOADING_MAP)
        self.retry_button.set_visible(False)
        self.set_visible(True)

    def show_error(self, message: str) -> None:
        """Say that the map data did not arrive, with a way to ask again."""
        self.spinner.set_visible(False)
        self.label.set_text(MAP_ERROR.format(message))
        self.retry_button.set_visible(True)
        self.set_visible(True)

    def _on_retry_clicked(self, button: Gtk.Button) -> None:
        """Ask the page for a new loader."""
        self._on_retry()


@Gtk.Template(resource_path='/io/github/Githopp/Mapground/gallery.ui')
class GalleryPage(Adw.NavigationPage):
    """A preview of every style with every preset palette for one box."""

    __gtype_name__ = 'MapgroundGalleryPage'

    __gsignals__ = {
        'style-chosen': (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        'heights-loaded': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'scene-loaded': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'map-failed': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    stack = Gtk.Template.Child()
    error_page = Gtk.Template.Child()
    retry_button = Gtk.Template.Child()
    sections_box = Gtk.Template.Child()
    window_title = Gtk.Template.Child()

    def __init__(self, box: Box, place_name: str, **kwargs) -> None:
        super().__init__(**kwargs)

        self.box = box
        self.place_name = place_name
        self.scene: Scene | None = None
        self.scene_complete = False

        self._tiles: dict[tuple[str, str], GalleryTile] = {}
        self._rows: dict[Style, StatusRow] = {}
        self._loader: SceneLoader | None = None
        self._queue: RenderQueue | None = None
        self._stopped = False

        self.window_title.set_subtitle(
            f'{place_name} · {framing.format_width(box.width_m)}'
        )
        self._build_sections()
        self.retry_button.connect('clicked', self._on_retry_elevation)

        self._queue = RenderQueue(
            on_done=self._on_rendered, on_error=self._on_render_error
        )
        self._start_loader()

    def stop(self) -> None:
        """Cancel the loader and shut the queue down; a second call does nothing."""
        if self._stopped:
            return
        self._stopped = True
        if self._loader is not None:
            self._loader.cancel()
        if self._queue is not None:
            self._queue.shutdown()
            self._queue = None

    def _build_sections(self) -> None:
        """One section per style: a heading, the tiles, and a row for the map styles."""
        for style in GALLERY_STYLES:
            section = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=SECTION_SPACING
            )

            heading = Gtk.Label(label=STYLE_NAMES[style], xalign=0)
            heading.add_css_class('title-4')
            section.append(heading)

            if style in MAP_STYLES:
                row = StatusRow(self._restart_loader)
                self._rows[style] = row
                section.append(row)

            section.append(self._build_flow(style))
            self.sections_box.append(section)

    def _build_flow(self, style: Style) -> Gtk.FlowBox:
        """The tiles of one style, one per preset palette, in the order of PRESETS."""
        flow = Gtk.FlowBox()
        flow.set_homogeneous(True)
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_min_children_per_line(2)
        flow.set_max_children_per_line(6)
        flow.set_column_spacing(FLOW_SPACING)
        flow.set_row_spacing(FLOW_SPACING)
        flow.set_activate_on_single_click(True)
        flow.connect('child-activated', self._on_child_activated)
        for palette in PRESETS:
            tile = GalleryTile(style, palette)
            tile.set_sensitive(style == Style.CONTOURS)
            self._tiles[(style.value, palette.id)] = tile
            flow.append(tile)
        return flow

    def _start_loader(self) -> None:
        """Load the box; a loader that is still running is cancelled first."""
        if self._stopped:
            return
        if self._loader is not None:
            self._loader.cancel()
        loader = SceneLoader(
            self.box,
            self.place_name,
            on_scene=self._on_scene,
            on_error=self._on_load_error,
        )
        self._loader = loader
        loader.start()

    def _restart_loader(self) -> None:
        """Try the box again; the cached parts come back at once."""
        for row in self._rows.values():
            row.show_loading()
        self._start_loader()

    def _on_scene(self, scene: Scene, complete: bool) -> None:
        """The heights, or the heights and the map, are there: render the previews."""
        if self._stopped:
            return
        # Once per page: a second try for the map brings the same heights again.
        first = self.scene is None
        self.scene = scene
        self.scene_complete = complete
        self.stack.set_visible_child_name('gallery')
        if first:
            self.emit('heights-loaded')
        styles = GALLERY_STYLES if complete else (Style.CONTOURS,)
        for style in styles:
            self._submit(style, scene)
        if not complete:
            return
        for tile in self._tiles.values():
            if tile.style in MAP_STYLES:
                tile.set_sensitive(True)
        for row in self._rows.values():
            row.set_visible(False)
        self.emit('scene-loaded')

    def _submit(self, style: Style, scene: Scene) -> None:
        """Ask the render queue for the previews of one style."""
        if self._queue is None:
            return
        size = TILE_SIZE * self.get_scale_factor()
        for palette in PRESETS:
            self._queue.submit(
                RenderJob(
                    key=(style.value, palette.id),
                    scene=scene,
                    options=RenderOptions(style=style, palette=palette),
                    size=size,
                    dark=True,
                )
            )

    def _on_rendered(self, key: tuple[str, str], surface) -> None:
        """One preview is drawn: put it on its tile and stop the spinner there."""
        tile = self._tiles.get(key)
        if tile is None or self._stopped:
            return
        tile.show_texture(textures.texture_from_surface(surface))

    def _on_render_error(self, key: tuple[str, str], message: str) -> None:
        """One preview failed: keep the spinner and say why in the tooltip."""
        tile = self._tiles.get(key)
        if tile is not None and not self._stopped:
            tile.set_tooltip_text(message)

    def _on_load_error(self, part: str, message: str) -> None:
        """The heights or the map data did not arrive."""
        if self._stopped:
            return
        if part == 'elevation':
            self.error_page.set_description(message)
            self.stack.set_visible_child_name('error')
            return
        for row in self._rows.values():
            row.show_error(message)
        self.emit('map-failed', MAP_ERROR.format(message))

    def _on_retry_elevation(self, button: Gtk.Button) -> None:
        """Ask for the heights again after a network error."""
        self.scene = None
        self.scene_complete = False
        self.stack.set_visible_child_name('loading')
        self._start_loader()

    def _on_child_activated(self, flow: Gtk.FlowBox, child: Gtk.FlowBoxChild) -> None:
        """A click on a preview: tell the window which style and palette it is."""
        if not isinstance(child, GalleryTile):
            return
        self.emit('style-chosen', child.style.value, child.palette.id)
