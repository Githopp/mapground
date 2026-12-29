# window.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The main window: the map page with the box, the band, the search and the history."""

import threading
from dataclasses import replace
from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Shumate', '1.0')

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Shumate  # noqa: E402

from . import (  # noqa: E402
    framing,
    gallery,
    geo,
    history,
    location,
    options_store,
    preview,
    search,
)
from .history import HistoryEntry  # noqa: E402
from .history_sidebar import HistorySidebar  # noqa: E402
from .render import Style  # noqa: E402

# The Adwaita warning color, #e5a50a, for a box width outside the allowed range.
WARNING_COLOR = (229 / 255, 165 / 255, 10 / 255)

# No outline is filled over the map: each one is stroked twice, a dark halo and
# then a light line on top of it, so that it shows on the light and on the dark
# tiles alike.
BOX_LINE_COLOR = (1.0, 1.0, 1.0, 1.0)
BOX_HALO_COLOR = (0.0, 0.0, 0.0, 0.55)
BOX_LINE_WIDTH = 2.0
BOX_HALO_WIDTH = 4.0
BAND_LINE_COLOR = (1.0, 1.0, 1.0, 0.9)
BAND_HALO_COLOR = (0.0, 0.0, 0.0, 0.5)
BAND_LINE_WIDTH = 1.5
BAND_HALO_WIDTH = 3.0
BAND_DASH = (6.0, 4.0)

# The zoom of a start without a weather location and the zoom before the first size.
WORLD_ZOOM = 3.0
FALLBACK_ZOOM = 12.0
FALLBACK_MONITOR_SIZE = (1920, 1080)

# How tall the result list may grow before it scrolls.
RESULTS_MAX_HEIGHT = 360

# The width of the result list: the width of the search entry plus its padding.
RESULTS_WIDTH = 360


@Gtk.Template(resource_path='/io/github/Githopp/Mapground/window.ui')
class MapgroundWindow(Adw.ApplicationWindow):
    """The map page: a libshumate map, the wallpaper box and the place search."""

    __gtype_name__ = 'MapgroundWindow'

    toast_overlay = Gtk.Template.Child()
    navigation_view = Gtk.Template.Child()
    history_split = Gtk.Template.Child()
    history_button = Gtk.Template.Child()
    map_overlay = Gtk.Template.Child()
    search_entry = Gtk.Template.Child()
    screen_area_button = Gtk.Template.Child()
    use_area_button = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self._settings = Gio.Settings(schema_id='io.github.Githopp.Mapground')
        self._settings.bind(
            'window-width', self, 'default-width', Gio.SettingsBindFlags.DEFAULT
        )
        self._settings.bind(
            'window-height', self, 'default-height', Gio.SettingsBindFlags.DEFAULT
        )
        self._settings.bind(
            'window-maximized', self, 'maximized', Gio.SettingsBindFlags.DEFAULT
        )

        self._place_name = 'Map'
        self._monitor_pixels: tuple[int, int] | None = None
        self._box_size: tuple[int, int] | None = None
        self._initial_zoom_pending = False
        self._start_point: tuple[float, float] | None = None
        self._focus_search = False
        self._request = 0
        self._results: list[search.SearchResult] = []

        self._map = self._build_map()
        self._viewport = self._map.get_viewport()
        self.map_overlay.set_child(self._map)
        for prop in ('latitude', 'longitude', 'zoom-level'):
            self._viewport.connect(f'notify::{prop}', self._on_viewport_changed)

        self._box_area = self._build_box_area()
        self.map_overlay.add_overlay(self._box_area)

        # The switch of the band shares its key with the preview page, so both
        # pages agree on whether the band is part of the wallpaper.
        self.screen_area_button.connect(
            'notify::active', self._on_screen_area_changed
        )
        self._settings.bind(
            'show-screen-area',
            self.screen_area_button,
            'active',
            Gio.SettingsBindFlags.DEFAULT,
        )

        self._width_label = self._build_width_label()
        self.map_overlay.add_overlay(self._width_label)

        self._history_sidebar = HistorySidebar()
        self._history_sidebar.connect('entry-activated', self._on_history_activated)
        self._history_sidebar.connect('entry-removed', self._on_history_removed)
        self.history_split.set_sidebar(self._history_sidebar)
        self._settings.bind(
            'show-history', self.history_button, 'active', Gio.SettingsBindFlags.DEFAULT
        )
        self.refresh_history()
        self.history_button.connect('notify::active', self._on_history_button_changed)

        self._results_box = Gtk.ListBox()
        self._results_box.add_css_class('navigation-sidebar')
        self._results_box.connect('row-activated', self._on_result_activated)
        self._popover = self._build_popover()
        self._popover.set_parent(self.search_entry)

        self.search_entry.connect('search-changed', self._on_search_changed)
        self.search_entry.connect('activate', self._on_search_activate)
        self.search_entry.connect('stop-search', self._on_search_stop)
        self.use_area_button.connect('clicked', self._on_use_area_clicked)
        self.navigation_view.connect('popped', self._on_page_popped)
        self.connect('map', self._on_map)
        self.connect('notify::is-active', self._on_is_active_changed)

        # Capture, so that the keys of the entry and of a row arrive before the
        # text of the entry or the keybindings of the list box take them.
        entry_keys = Gtk.EventControllerKey()
        entry_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        entry_keys.connect('key-pressed', self._on_search_entry_key_pressed)
        self.search_entry.add_controller(entry_keys)

        row_keys = Gtk.EventControllerKey()
        row_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        row_keys.connect('key-pressed', self._on_result_key_pressed)
        self._results_box.add_controller(row_keys)

        # The popover does not autohide, so a click anywhere else in the window
        # closes it. Capture, so that the click is looked at before the widget it
        # is meant for takes it; the handler never claims the click, so the
        # widget still gets it.
        outside_click = Gtk.GestureClick()
        outside_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        outside_click.connect('pressed', self._on_window_pressed)
        self.add_controller(outside_click)

        self._start_at_weather_location()

    @property
    def current_box(self) -> geo.Box:
        """The wallpaper box in the middle of the map."""
        return geo.Box(
            lon=self._viewport.get_longitude(),
            lat=self._viewport.get_latitude(),
            width_m=self._box_width_m(),
        )

    @property
    def current_place_name(self) -> str:
        """The name of the place the user chose last."""
        return self._place_name

    def show_toast(self, text: str) -> None:
        """Show a short message at the bottom of the window."""
        self.toast_overlay.add_toast(Adw.Toast(title=text))

    def refresh_history(self) -> None:
        """Read the saved pictures again; without any, the map has the whole window."""
        self._history_sidebar.show_entries(history.list_entries())
        self.history_button.set_visible(not self._history_sidebar.empty)
        self._show_history_sidebar()

    def on_area_chosen(
        self, box: geo.Box, place_name: str, entry: HistoryEntry | None = None
    ) -> None:
        """Open the gallery of styles and palettes for the box.

        With an entry of the history, its picture opens above the gallery as soon
        as the heights are there.
        """
        page = gallery.GalleryPage(box, place_name)
        page.connect('style-chosen', self._on_style_chosen)
        page.connect('scene-loaded', self._on_scene_loaded)
        page.connect('map-failed', self._on_map_failed)
        if entry is not None:
            page.connect('heights-loaded', self._on_heights_loaded, entry)
        self.navigation_view.push(page)

    def _on_style_chosen(
        self, page: gallery.GalleryPage, style: str, palette: str
    ) -> None:
        """A preview was chosen: open the page with that wallpaper and its options."""
        if page.scene is None:
            self.show_toast(_('The heights are still loading'))
            return
        stored = options_store.with_choice(
            options_store.load(self._settings), Style(style), palette
        )
        self.navigation_view.push(
            preview.PreviewPage(
                page.scene, page.scene_complete, stored, self._monitor_size()
            )
        )

    def _on_heights_loaded(
        self, page: gallery.GalleryPage, entry: HistoryEntry
    ) -> None:
        """The box of a saved picture has its heights: open it with its options."""
        # Whether the band shows is a choice about the app, not about the picture.
        stored = replace(
            entry.stored,
            show_screen_area=self._settings.get_boolean('show-screen-area'),
        )
        self.navigation_view.push(
            preview.PreviewPage(
                page.scene,
                page.scene_complete,
                stored,
                self._monitor_size(),
                entry.dark,
            )
        )

    def _on_scene_loaded(self, page: gallery.GalleryPage) -> None:
        """The streets and the water arrived: a preview above the gallery draws again."""
        visible = self.navigation_view.get_visible_page()
        if isinstance(visible, preview.PreviewPage) and page.scene is not None:
            visible.set_scene(page.scene, True)

    def _on_map_failed(self, page: gallery.GalleryPage, message: str) -> None:
        """The streets and the water did not arrive: a preview above says so too."""
        visible = self.navigation_view.get_visible_page()
        if isinstance(visible, preview.PreviewPage):
            visible.show_map_error(message)

    def _on_page_popped(
        self, navigation_view: Adw.NavigationView, page: Adw.NavigationPage
    ) -> None:
        """A page left the window: a gallery or a preview stops its background work."""
        if isinstance(page, (gallery.GalleryPage, preview.PreviewPage)):
            page.stop()

    def _show_history_sidebar(self) -> None:
        """Open the sidebar when its button is on and there is something to show."""
        self.history_split.set_show_sidebar(
            self.history_button.get_active() and not self._history_sidebar.empty
        )

    def _on_history_button_changed(self, button: Gtk.ToggleButton, pspec) -> None:
        """The button of the saved pictures was switched."""
        self._show_history_sidebar()

    def _on_history_activated(
        self, sidebar: HistorySidebar, entry: HistoryEntry
    ) -> None:
        """A saved picture was clicked: move the map to its box and open it."""
        self._place_name = entry.place_name
        self._show_box(entry.box)
        # The box of the entry, not of the map: the way through the zoom level
        # rounds it, and the same picture needs the same box.
        self.on_area_chosen(entry.box, entry.place_name, entry)

    def _on_history_removed(self, sidebar: HistorySidebar, entry: HistoryEntry) -> None:
        """The bin of a saved picture was clicked: forget it, with a way back."""
        try:
            thumbnail = history.remove(entry)
        except OSError as error:
            self.show_toast(_('Could not remove the picture: {}').format(error))
            return
        self.refresh_history()
        toast = Adw.Toast(
            title=_('Removed {}').format(entry.place_name),
            # The name of a place can have an "&", which is no markup.
            use_markup=False,
            button_label=_('Undo'),
            # In front of the messages of a save that still wait for their turn.
            priority=Adw.ToastPriority.HIGH,
        )
        toast.connect('button-clicked', self._on_history_undo, entry, thumbnail)
        self.toast_overlay.add_toast(toast)

    def _on_history_undo(
        self, toast: Adw.Toast, entry: HistoryEntry, thumbnail: bytes | None
    ) -> None:
        """Bring a removed picture back into the gallery."""
        try:
            history.restore(entry, thumbnail)
        except OSError as error:
            self.show_toast(_('Could not bring the picture back: {}').format(error))
        self.refresh_history()

    def _build_map(self) -> Shumate.SimpleMap:
        """A libshumate map with the default OpenStreetMap style."""
        registry = Shumate.MapSourceRegistry.new_with_defaults()
        source = registry.get_by_id(Shumate.MAP_SOURCE_OSM_MAPNIK)
        simple_map = Shumate.SimpleMap()
        simple_map.set_map_source(source)
        simple_map.set_hexpand(True)
        simple_map.set_vexpand(True)
        simple_map.set_show_zoom_buttons(False)
        return simple_map

    def _build_box_area(self) -> Gtk.DrawingArea:
        """The overlay that draws the box outline and the band on the map."""
        area = Gtk.DrawingArea()
        area.set_can_target(False)
        area.set_hexpand(True)
        area.set_vexpand(True)
        area.set_draw_func(self._on_box_draw)
        return area

    def _build_width_label(self) -> Gtk.Label:
        """The pill at the bottom of the map that shows the ground width."""
        label = Gtk.Label()
        label.add_css_class('osd')
        label.add_css_class('caption')
        label.set_halign(Gtk.Align.CENTER)
        label.set_valign(Gtk.Align.END)
        label.set_margin_top(12)
        label.set_margin_bottom(12)
        label.set_margin_start(12)
        label.set_margin_end(12)
        label.set_can_target(False)
        return label

    def _build_popover(self) -> Gtk.Popover:
        """The result list under the search entry."""
        popover = Gtk.Popover()
        popover.set_has_arrow(False)
        # Non-modal: an autohide popover takes the focus when it pops up, and the
        # letters typed after the first results never reach the entry. Such a
        # popover closes itself on any key or click outside, so this one is closed
        # by hand: on Escape, on a taken result, on a shorter query, on a click
        # outside of it, on a moved viewport and when the window leaves the
        # foreground. The popover keeps
        # the default of can-focus, because a row can only take the focus of the
        # Down arrow when it may; popping up does not take the focus by itself.
        popover.set_autohide(False)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_propagate_natural_height(True)
        scrolled.set_max_content_height(RESULTS_MAX_HEIGHT)
        scrolled.set_size_request(RESULTS_WIDTH, -1)
        scrolled.set_child(self._results_box)
        popover.set_child(scrolled)
        return popover

    def _start_at_weather_location(self) -> None:
        """Center the map on the saved GNOME weather location, or ask for a place."""
        place = location.weather_location()
        if place is None:
            self._viewport.set_zoom_level(WORLD_ZOOM)
            self._focus_search = True
            self.show_toast(_('No saved weather location. Search for a place.'))
            return
        self._place_name = place.name
        self._start_point = (place.lat, place.lon)
        self._map.get_map().center_on(place.lat, place.lon)
        self._viewport.set_zoom_level(FALLBACK_ZOOM)
        self._initial_zoom_pending = True

    def _monitor_size(self) -> tuple[int, int]:
        """The pixel size of the monitor that shows the window, 16:9 when unknown."""
        if self._monitor_pixels is not None:
            return self._monitor_pixels
        display = Gdk.Display.get_default()
        if display is None:
            return FALLBACK_MONITOR_SIZE
        surface = self.get_surface()
        monitor = None
        if surface is not None:
            monitor = display.get_monitor_at_surface(surface)
        if monitor is not None:
            geometry = monitor.get_geometry()
            self._monitor_pixels = (geometry.width, geometry.height)
            return self._monitor_pixels
        monitors = display.get_monitors()
        if monitors.get_n_items() == 0:
            return FALLBACK_MONITOR_SIZE
        geometry = monitors.get_item(0).get_geometry()
        return (geometry.width, geometry.height)

    def _box_side_px(self) -> float:
        """The side of the box in pixels, 0 before the first allocation."""
        return framing.box_side_px(
            self._box_area.get_width(), self._box_area.get_height()
        )

    def _box_width_m(self) -> float:
        """The ground width of the box in meters at the current zoom."""
        side_px = self._box_side_px()
        if side_px <= 0.0:
            return framing.DEFAULT_BOX_WIDTH_M
        return framing.width_for_zoom(
            self._viewport.get_zoom_level(), side_px, self._viewport.get_latitude()
        )

    def _apply_initial_zoom(self) -> bool:
        """Use the width based zoom once the box has a size, then re-center.

        Runs from an idle, never from the draw callback: a viewport change
        during a snapshot makes the tile layer of the map repaint inside the
        frame that is already being painted, and no new frame follows, so the
        tiles of the first view never appear.
        """
        side_px = self._box_side_px()
        if side_px > 0.0:
            self._viewport.set_zoom_level(
                framing.zoom_for_width(
                    framing.DEFAULT_BOX_WIDTH_M, side_px, self._viewport.get_latitude()
                )
            )
            if self._start_point is not None:
                # The zoom keeps the center, but only within a pixel; put the
                # start place back exactly.
                self._map.get_map().center_on(*self._start_point)
        return GLib.SOURCE_REMOVE

    def _refresh_status(self) -> None:
        """Show the box width, or the zoom that the allowed width range needs."""
        width_m = self._box_width_m()
        in_range = geo.MIN_BOX_WIDTH_M <= width_m <= geo.MAX_BOX_WIDTH_M
        if width_m > geo.MAX_BOX_WIDTH_M:
            text = _('Zoom in to at most 50 km')
        elif width_m < geo.MIN_BOX_WIDTH_M:
            text = _('Zoom out to at least 1 km')
        else:
            text = framing.format_width(width_m)
        if self._width_label.get_label() != text:
            self._width_label.set_label(text)
        self.use_area_button.set_sensitive(in_range)

    def _on_box_draw(self, area, cr, width, height) -> None:
        """Outline the box and, when the switch is on, the band the monitor shows."""
        side = framing.box_side_px(width, height)
        if side <= 0.0:
            return
        if self._initial_zoom_pending:
            # Not here: see _apply_initial_zoom.
            self._initial_zoom_pending = False
            GLib.idle_add(self._apply_initial_zoom)
        self._follow_box_size(width, height)

        left = (width - side) / 2.0
        top = (height - side) / 2.0

        # The band that the monitor shows, centered in the box. Nothing of the
        # map is covered, so the place stays readable while the box moves.
        if self.screen_area_button.get_active():
            fraction_x, fraction_y = geo.visible_fraction(*self._monitor_size())
            band_width = side * fraction_x
            band_height = side * fraction_y
            self._stroke_outline(
                cr,
                left + (side - band_width) / 2.0,
                top + (side - band_height) / 2.0,
                band_width,
                band_height,
                BAND_LINE_COLOR,
                BAND_LINE_WIDTH,
                BAND_HALO_COLOR,
                BAND_HALO_WIDTH,
                BAND_DASH,
            )

        # The box, white, or the warning color when the width is outside the range.
        width_m = self._box_width_m()
        if geo.MIN_BOX_WIDTH_M <= width_m <= geo.MAX_BOX_WIDTH_M:
            line_color = BOX_LINE_COLOR
        else:
            line_color = WARNING_COLOR
        self._stroke_outline(
            cr,
            left,
            top,
            side,
            side,
            line_color,
            BOX_LINE_WIDTH,
            BOX_HALO_COLOR,
            BOX_HALO_WIDTH,
        )

    def _stroke_outline(
        self,
        cr,
        x: float,
        y: float,
        width: float,
        height: float,
        line_color: tuple[float, float, float, float],
        line_width: float,
        halo_color: tuple[float, float, float, float],
        halo_width: float,
        dash: tuple[float, ...] = (),
    ) -> None:
        """Stroke a rectangle twice: a dark halo, then the light line on top.

        Both strokes share one path, inset by half of the halo, so the line sits
        in the middle of the halo and the whole outline stays inside the
        rectangle. The dash pattern and its offset are the same for both, so the
        dashes of the halo and of the line fall on top of each other.
        """
        inset = halo_width / 2.0
        for color, stroke_width in (
            (halo_color, halo_width),
            (line_color, line_width),
        ):
            cr.set_source_rgba(*color)
            cr.set_line_width(stroke_width)
            cr.set_dash(dash)
            cr.rectangle(
                x + inset, y + inset, width - halo_width, height - halo_width
            )
            cr.stroke()
        cr.set_dash(())

    def _on_screen_area_changed(self, button: Gtk.ToggleButton, pspec) -> None:
        """The switch of the band moved: draw the box area again."""
        self._box_area.queue_draw()

    def _follow_box_size(self, width: int, height: int) -> None:
        """Update the label after a resize, outside the snapshot of the frame."""
        if (width, height) == self._box_size:
            return
        self._box_size = (width, height)
        GLib.idle_add(self._refresh_status)

    def _on_viewport_changed(self, viewport, pspec) -> None:
        """Redraw the box and the width label after a pan or a zoom."""
        # A pan or a zoom leaves the results behind; the move of a taken result
        # has closed them already.
        if self._popover.get_visible():
            self._hide_results()
        self._box_area.queue_draw()
        self._refresh_status()

    def _on_map(self, window: 'MapgroundWindow') -> None:
        """Focus the search entry when the start found no weather location."""
        if self._focus_search:
            self._focus_search = False
            self.search_entry.grab_focus()

    def _center_on(self, lat: float, lon: float) -> None:
        """Center the map on a point, with the box at its default width."""
        map_widget = self._map.get_map()
        side_px = self._box_side_px()
        if side_px <= 0.0:
            map_widget.center_on(lat, lon)
            return
        zoom = framing.zoom_for_width(framing.DEFAULT_BOX_WIDTH_M, side_px, lat)
        if hasattr(map_widget, 'go_to_full'):
            # One animation for center and zoom; two calls would fight each other.
            map_widget.go_to_full(lat, lon, zoom)
        else:
            map_widget.center_on(lat, lon)
            self._viewport.set_zoom_level(zoom)

    def _show_box(self, box: geo.Box) -> None:
        """Put the box of the map over a saved one, without an animation."""
        self._map.get_map().center_on(box.lat, box.lon)
        side_px = self._box_side_px()
        if side_px > 0.0:
            self._viewport.set_zoom_level(
                framing.zoom_for_width(box.width_m, side_px, box.lat)
            )
        GLib.idle_add(self._load_tiles_after_jump)

    def _load_tiles_after_jump(self) -> bool:
        """Make the map load the tiles of a place that it jumped to.

        libshumate 1.7 waits one frame with the tiles of a far jump. When that
        frame has the time of the jump, it waits again but never looks again
        (should_defer in shumate-map-layer.c), and the map stays empty until the
        next move. A change signal of the viewport two frames later makes it look.
        This runs from an idle, so that the idle of the map layer comes first.
        """
        frames = iter((GLib.SOURCE_CONTINUE, GLib.SOURCE_REMOVE))

        def on_tick(widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
            again = next(frames)
            if not again:
                self._viewport.notify('zoom-level')
            return again

        self._map.add_tick_callback(on_tick)
        return GLib.SOURCE_REMOVE

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        """Ask Photon for the text of the entry, in a worker thread."""
        query = entry.get_text().strip()
        self._request += 1
        if len(query) < search.MIN_QUERY_LENGTH:
            self._hide_results()
            return
        near = (self._viewport.get_latitude(), self._viewport.get_longitude())
        worker = threading.Thread(
            target=self._search_worker,
            args=(self._request, query, near),
            daemon=True,
        )
        worker.start()

    def _search_worker(
        self, request: int, query: str, near: tuple[float, float]
    ) -> None:
        """Run the request off the main thread and hand the answer back."""
        try:
            results = search.search(query, near=near)
        except OSError as error:
            GLib.idle_add(self._on_search_failed, request, str(error))
            return
        GLib.idle_add(self._on_search_done, request, results)

    def _on_search_done(self, request: int, results: list[search.SearchResult]) -> bool:
        """Show the answer of the newest request; stale answers are dropped."""
        if request != self._request:
            return GLib.SOURCE_REMOVE
        self._hide_results()
        if not results:
            return GLib.SOURCE_REMOVE
        self._results = list(results)
        for result in self._results:
            row = Adw.ActionRow(title=result.name, subtitle=result.detail)
            row.set_title_lines(1)
            row.set_subtitle_lines(1)
            row.set_activatable(True)
            self._results_box.append(row)
        self._popover.popup()
        return GLib.SOURCE_REMOVE

    def _on_search_failed(self, request: int, message: str) -> bool:
        """Tell the user that the geocoder is not reachable."""
        if request == self._request:
            self._hide_results()
            self.show_toast(_('Search failed: {}').format(message))
        return GLib.SOURCE_REMOVE

    def _hide_results(self) -> None:
        """Close the result list and forget its rows."""
        if self._focused_result_row() is not None:
            # The row that had the focus is about to go; the entry takes it back.
            self.search_entry.grab_focus()
        self._results = []
        self._results_box.remove_all()
        self._popover.popdown()

    def _on_search_activate(self, entry: Gtk.SearchEntry) -> None:
        """Enter takes the first result."""
        if self._results:
            self._apply_result(self._results[0])

    def _on_search_stop(self, entry: Gtk.SearchEntry) -> None:
        """Escape closes the result list."""
        self._hide_results()

    def _on_is_active_changed(self, window: 'MapgroundWindow', pspec) -> None:
        """Close the result list when the window leaves the foreground."""
        if not self.props.is_active:
            self._hide_results()

    def _on_window_pressed(
        self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float
    ) -> None:
        """Close the result list on a click outside of it and of the entry."""
        if not self._popover.get_visible():
            return
        picked = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is not None and (
            picked.is_ancestor(self._popover)
            or picked.is_ancestor(self.search_entry)
        ):
            return
        self._hide_results()

    def _on_search_entry_key_pressed(
        self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state
    ) -> bool:
        """Down moves the focus from the entry to the first result row."""
        if keyval != Gdk.KEY_Down or not self._popover.get_visible():
            return False
        row = self._results_box.get_row_at_index(0)
        if row is None:
            return False
        row.grab_focus()
        return True

    def _on_result_key_pressed(
        self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state
    ) -> bool:
        """Enter takes the focused row; Escape goes back to the entry."""
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
            row = self._focused_result_row()
            if row is not None:
                self._on_result_activated(self._results_box, row)
            return True
        if keyval == Gdk.KEY_Escape:
            self.search_entry.grab_focus()
            self._hide_results()
            return True
        return False

    def _focused_result_row(self) -> Gtk.ListBoxRow | None:
        """The result row that has the focus, or None."""
        widget = self.get_focus()
        while widget is not None and widget is not self._results_box:
            if isinstance(widget, Gtk.ListBoxRow):
                return widget
            widget = widget.get_parent()
        return None

    def _on_result_activated(self, listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        """A click on a result row."""
        index = row.get_index()
        if 0 <= index < len(self._results):
            self._apply_result(self._results[index])

    def _apply_result(self, result: search.SearchResult) -> None:
        """Go to a found place and remember its name."""
        self._center_on(result.lat, result.lon)
        self._place_name = result.name
        self._hide_results()

    def _on_use_area_clicked(self, button: Gtk.Button) -> None:
        """Hand the box of the map to the next page."""
        self.on_area_chosen(self.current_box, self.current_place_name)
