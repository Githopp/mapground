# preview.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The preview page: one wallpaper large, with every option that shapes it beside it.

A change of an option goes into the settings at once and into a render that
follows a moment later, so dragging a slider draws once the drag stops. The
band that the monitor shows is painted onto the finished picture, not into the
wallpaper itself. The custom colors start as a copy of the palette that was
selected before and are edited in place. The Preview button shows the finished
wallpaper over the whole screen; the menu beside it renders the two variants in
a worker thread and then sets them, or writes one picture to a file that the
user picks. Each picture that is written goes into the history as well.
"""

import threading
from dataclasses import replace
from gettext import gettext as _
from pathlib import Path
from typing import Callable

import cairo
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import (  # noqa: E402
    export,
    geo,
    history,
    options_store,
    palettes,
    textures,
    wallpaper,
)
from .fullscreen import FullscreenPreview  # noqa: E402
from .loader import RenderJob, RenderQueue, main_loop_dispatch  # noqa: E402
from .options_store import CUSTOM_ID, StoredOptions  # noqa: E402
from .palettes import PRESETS, ColorMode, Palette  # noqa: E402
from .render import (  # noqa: E402
    FINAL_SIZE,
    STYLE_NAMES,
    Scene,
    Style,
    needs_features,
)

#: Side of a preview in pixels: well below the final wallpaper, clear on a screen.
PREVIEW_SIZE = 1200

#: Milliseconds between the last change of an option and the render it causes.
RENDER_DELAY_MS = 150

#: The key of the one job that the render queue of this page ever sees.
PREVIEW_KEY = 'preview'

#: The names of the two variants in the toggle group.
DARK_VARIANT = 'dark'
LIGHT_VARIANT = 'light'

#: The styles of the style row, in the order of its model.
STYLE_ORDER = (Style.CONTOURS, Style.STREETS, Style.COMBINED)

#: The palette ids of the palette row: the presets, then the custom palette.
PALETTE_IDS = tuple(palette.id for palette in PRESETS) + (CUSTOM_ID,)

#: The color modes of the color mode row, in the order of its model.
COLOR_MODE_ORDER = (ColorMode.HEIGHT, ColorMode.ANGLE)

#: The formats of the format row, in the order of its labels and of the schema.
FORMAT_IDS = ('svg', 'jxl', 'png')

#: The entries of the water color row: the palette colors first, one color second.
WATER_COLOR_PALETTE = 0
WATER_COLOR_CUSTOM = 1

#: The prefix of the actions behind the Preview button and its menu.
ACTION_PREFIX = 'preview'
#: The main part of the button: the wallpaper over the whole screen.
FULLSCREEN = 'fullscreen'
#: The menu entry that saves the two variants and makes them the wallpaper.
SET_WALLPAPER = 'set'
#: The menu entry that writes one picture to a file that the user picks.
SAVE_TO = 'save-to'

#: The folder of the last Save To of this session, or None before the first one.
_last_save_folder: Path | None = None


@Gtk.Template(resource_path='/io/github/Githopp/Mapground/preview.ui')
class PreviewPage(Adw.NavigationPage):
    """A large preview of one wallpaper, with the options of the picture beside it."""

    __gtype_name__ = 'MapgroundPreviewPage'

    window_title = Gtk.Template.Child()
    streets_banner = Gtk.Template.Child()
    save_spinner = Gtk.Template.Child()
    preview_button = Gtk.Template.Child()
    variant_group = Gtk.Template.Child()
    picture = Gtk.Template.Child()
    render_spinner = Gtk.Template.Child()
    style_row = Gtk.Template.Child()
    palette_row = Gtk.Template.Child()
    custom_row = Gtk.Template.Child()
    color_mode_row = Gtk.Template.Child()
    angle_row = Gtk.Template.Child()
    contours_group = Gtk.Template.Child()
    lines_scale = Gtk.Template.Child()
    smoothing_scale = Gtk.Template.Child()
    light_tone_scale = Gtk.Template.Child()
    dark_tone_scale = Gtk.Template.Child()
    peaks_row = Gtk.Template.Child()
    index_row = Gtk.Template.Child()
    fade_row = Gtk.Template.Child()
    water_row = Gtk.Template.Child()
    water_fill_row = Gtk.Template.Child()
    water_color_row = Gtk.Template.Child()
    water_custom_row = Gtk.Template.Child()
    water_color_button = Gtk.Template.Child()
    format_row = Gtk.Template.Child()
    screen_area_row = Gtk.Template.Child()

    def __init__(
        self,
        scene: Scene,
        complete: bool,
        stored: StoredOptions,
        monitor_size: tuple[int, int],
        dark: bool = True,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)

        self.scene = scene
        self._complete = complete
        self._monitor_pixels = monitor_size
        self._timeout = 0
        self._stopped = False
        self._custom_rows: list[Gtk.Widget] = []
        self._saving = False
        self._clean_texture: Gdk.Texture | None = None

        self._settings = Gio.Settings(schema_id='io.github.Githopp.Mapground')
        self._stored = stored
        options_store.save(self._settings, self._stored)

        self._queue: RenderQueue | None = RenderQueue(
            on_done=self._on_rendered, on_error=self._on_render_error
        )

        self._build_models()
        self._build_custom_rows()
        self._build_actions()
        self._show_stored()
        self.variant_group.set_active_name(DARK_VARIANT if dark else LIGHT_VARIANT)
        self._update_summary()
        self._connect_handlers()
        self._schedule_render()

    @property
    def stored(self) -> StoredOptions:
        """The options of the page, as they are in the settings."""
        return self._stored

    def set_scene(self, scene: Scene, complete: bool) -> None:
        """Draw the preview from new data of the same box, now with the streets."""
        self.scene = scene
        self._complete = complete
        self.streets_banner.set_revealed(
            needs_features(self._stored.options) and not complete
        )
        self._update_actions()
        self._schedule_render()

    def show_map_error(self, message: str) -> None:
        """Say in the banner that the streets and the water did not arrive."""
        self.streets_banner.set_title(message)

    def stop(self) -> None:
        """Stop the pending render and shut the queue down; a second call does nothing.

        A save that is running goes on: the user asked for those files, so they
        are written even when the page leaves the window meanwhile.
        """
        if self._stopped:
            return
        self._stopped = True
        if self._timeout:
            GLib.source_remove(self._timeout)
            self._timeout = 0
        if self._queue is not None:
            self._queue.shutdown()
            self._queue = None

    def _build_models(self) -> None:
        """Fill the combo rows; which entry is selected follows the stored options."""
        self.style_row.set_model(
            Gtk.StringList.new([STYLE_NAMES[style] for style in STYLE_ORDER])
        )
        self.palette_row.set_model(
            Gtk.StringList.new([palette.name for palette in PRESETS] + [_('Custom')])
        )
        self.color_mode_row.set_model(Gtk.StringList.new([_('Height'), _('Direction')]))
        self.water_color_row.set_model(Gtk.StringList.new([_('Palette'), _('Custom')]))
        self.format_row.set_model(
            Gtk.StringList.new([_('SVG'), _('JPEG XL'), _('PNG')])
        )

    def _show_stored(self) -> None:
        """Put every stored value into its widget, before any handler listens."""
        options = self._stored.options
        self.style_row.set_selected(STYLE_ORDER.index(options.style))
        self.palette_row.set_selected(PALETTE_IDS.index(self._stored.palette_id))
        self.color_mode_row.set_selected(COLOR_MODE_ORDER.index(options.color_mode))
        self.angle_row.set_value(options.angle_deg)
        self.lines_scale.set_value(options.line_count)
        self.smoothing_scale.set_value(options.smoothing)
        self.light_tone_scale.set_value(options.light_tone)
        self.dark_tone_scale.set_value(options.dark_tone)
        self.peaks_row.set_active(options.peaks)
        self.index_row.set_active(options.index_lines)
        self.fade_row.set_active(options.fade)
        self.water_row.set_active(options.water)
        self.water_fill_row.set_active(options.water_fill)
        self.water_color_row.set_selected(
            WATER_COLOR_CUSTOM
            if options.water_color is not None
            else WATER_COLOR_PALETTE
        )
        self.water_color_button.set_rgba(_rgba(self._stored.water_custom_color))
        self.water_custom_row.set_subtitle(self._stored.water_custom_color)
        self.format_row.set_selected(FORMAT_IDS.index(self._stored.fmt))
        self.screen_area_row.set_active(self._stored.show_screen_area)
        self._update_dependent()
        self._update_actions()

    def _build_custom_rows(self) -> None:
        """One row per custom color and one that adds another.

        The rows are rebuilt whenever the colors change, so the titles stay
        numbered and the buttons know what they may do.
        """
        for row in self._custom_rows:
            self.custom_row.remove(row)
        self._custom_rows = []

        colors = self._stored.custom_colors
        for index, color in enumerate(colors):
            self._custom_rows.append(self._build_color_row(index, color, len(colors)))
        self._custom_rows.append(self._build_add_row(len(colors)))

    def _build_color_row(self, index: int, color: str, count: int) -> Gtk.Widget:
        """The row of one color: its hex, a picker and a button that removes it."""
        row = Adw.ActionRow(title=_('Color {}').format(index + 1), subtitle=color)

        picker = Gtk.ColorDialogButton(
            dialog=Gtk.ColorDialog(with_alpha=False),
            rgba=_rgba(color),
            valign=Gtk.Align.CENTER,
        )
        picker.connect('notify::rgba', self._on_color_changed, index)
        row.add_suffix(picker)

        remove = Gtk.Button(icon_name='list-remove-symbolic', valign=Gtk.Align.CENTER)
        remove.add_css_class('flat')
        remove.set_tooltip_text(_('Remove Color'))
        remove.set_sensitive(count > options_store.MIN_CUSTOM_COLORS)
        remove.connect('clicked', self._on_remove_color, index)
        row.add_suffix(remove)

        self.custom_row.add_row(row)
        return row

    def _build_add_row(self, count: int) -> Gtk.Widget:
        """The row below the colors: one more, up to the limit of a palette."""
        row = Adw.ButtonRow(title=_('Add Color'), start_icon_name='list-add-symbolic')
        row.set_sensitive(count < options_store.MAX_CUSTOM_COLORS)
        row.connect('activated', self._on_add_color)
        self.custom_row.add_row(row)
        return row

    def _build_actions(self) -> None:
        """The menu of the Preview button, and the three actions that are behind it."""
        menu = Gio.Menu()
        menu.append(_('Set as Wallpaper'), f'{ACTION_PREFIX}.{SET_WALLPAPER}')
        menu.append(_('Save To…'), f'{ACTION_PREFIX}.{SAVE_TO}')
        self.preview_button.set_menu_model(menu)
        self.preview_button.set_action_name(f'{ACTION_PREFIX}.{FULLSCREEN}')

        actions = Gio.SimpleActionGroup()
        self._fullscreen_action = Gio.SimpleAction.new(FULLSCREEN, None)
        self._fullscreen_action.connect('activate', self._on_fullscreen_activated)
        actions.add_action(self._fullscreen_action)
        self._set_action = Gio.SimpleAction.new(SET_WALLPAPER, None)
        self._set_action.connect('activate', self._on_save_activated)
        actions.add_action(self._set_action)
        self._save_to_action = Gio.SimpleAction.new(SAVE_TO, None)
        self._save_to_action.connect('activate', self._on_save_to_activated)
        actions.add_action(self._save_to_action)
        self.insert_action_group(ACTION_PREFIX, actions)

    def _connect_handlers(self) -> None:
        """Listen to every widget, now that all of them show the stored options."""
        self.style_row.connect('notify::selected', self._on_style_changed)
        self.palette_row.connect('notify::selected', self._on_palette_changed)
        self.color_mode_row.connect('notify::selected', self._on_color_mode_changed)
        self.angle_row.connect('notify::value', self._on_angle_changed)
        self.lines_scale.connect('value-changed', self._on_lines_changed)
        self.smoothing_scale.connect('value-changed', self._on_smoothing_changed)
        self.light_tone_scale.connect('value-changed', self._on_light_tone_changed)
        self.dark_tone_scale.connect('value-changed', self._on_dark_tone_changed)
        self.peaks_row.connect('notify::active', self._on_peaks_changed)
        self.index_row.connect('notify::active', self._on_index_changed)
        self.fade_row.connect('notify::active', self._on_fade_changed)
        self.water_row.connect('notify::active', self._on_water_changed)
        self.water_fill_row.connect('notify::active', self._on_water_fill_changed)
        self.water_color_row.connect('notify::selected', self._on_water_color_changed)
        self.water_color_button.connect('notify::rgba', self._on_water_color_picked)
        self.format_row.connect('notify::selected', self._on_format_changed)
        self.screen_area_row.connect('notify::active', self._on_screen_area_changed)
        self.variant_group.connect('notify::active-name', self._on_variant_changed)

    def _update_dependent(self) -> None:
        """Sensitive or visible only where the style and the color mode use them."""
        options = self._stored.options
        self.contours_group.set_sensitive(options.style is not Style.STREETS)
        self.angle_row.set_visible(options.color_mode is ColorMode.ANGLE)
        self.custom_row.set_visible(self._stored.palette_id == CUSTOM_ID)
        # Without the water there is nothing to fill or to color, and the picker
        # is only there when the water has a color of its own.
        self.water_fill_row.set_sensitive(options.water)
        self.water_color_row.set_sensitive(options.water)
        self.water_custom_row.set_sensitive(options.water)
        self.water_custom_row.set_visible(options.water_color is not None)

    def _update_actions(self) -> None:
        """The menu still opens while the data loads; only Preview works without it."""
        waiting = needs_features(self._stored.options) and not self._complete
        self._fullscreen_action.set_enabled(not waiting)
        self._set_action.set_enabled(not waiting and not self._saving)
        self._save_to_action.set_enabled(not waiting and not self._saving)
        self.preview_button.set_tooltip_text(
            _('Waiting for streets and water…')
            if waiting
            else _('Show the wallpaper full screen')
        )

    def _update_summary(self) -> None:
        """Write the place, the style and the palette into the title and the banner."""
        options = self._stored.options
        self.window_title.set_title(self.scene.place_name)
        self.window_title.set_subtitle(
            f'{STYLE_NAMES[options.style]} · {options.palette.name}'
        )
        self.streets_banner.set_revealed(
            needs_features(options) and not self._complete
        )

    def _apply(self, stored: StoredOptions, redraw: bool = True) -> None:
        """Remember new options, update what depends on them and draw again.

        Without redraw the picture stays: the new options draw the same one.
        """
        colors_changed = stored.custom_colors != self._stored.custom_colors
        self._stored = stored
        options_store.save(self._settings, stored)
        if colors_changed:
            self._build_custom_rows()
        self._update_dependent()
        self._update_summary()
        self._update_actions()
        if redraw:
            self._schedule_render()

    def _set_options(self, **changes) -> None:
        """The stored options with these fields replaced, remembered and drawn."""
        self._apply(
            replace(self._stored, options=replace(self._stored.options, **changes))
        )

    def _set_custom_colors(self, colors: tuple[str, ...]) -> None:
        """A palette of these colors, as the custom one, remembered and drawn."""
        self._apply(
            replace(
                self._stored,
                options=replace(
                    self._stored.options, palette=Palette.custom(list(colors))
                ),
                palette_id=CUSTOM_ID,
                custom_colors=colors,
            )
        )

    def _on_style_changed(self, row: Adw.ComboRow, pspec) -> None:
        """Another style: the contours and the streets come and go."""
        self._set_options(style=STYLE_ORDER[row.get_selected()])

    def _on_palette_changed(self, row: Adw.ComboRow, pspec) -> None:
        """Another palette: a preset, or a custom copy of the one before.

        The copy has the colors that are on the screen, so it needs no render.
        """
        stored = options_store.with_palette(
            self._stored, PALETTE_IDS[row.get_selected()]
        )
        self._apply(
            stored,
            redraw=stored.options.palette.stops != self._stored.options.palette.stops,
        )

    def _on_color_mode_changed(self, row: Adw.ComboRow, pspec) -> None:
        """The gradient follows the height, or the position along the angle."""
        self._set_options(color_mode=COLOR_MODE_ORDER[row.get_selected()])

    def _on_color_changed(
        self, picker: Gtk.ColorDialogButton, pspec, index: int
    ) -> None:
        """A color of the custom palette: its hex, and the palette with it."""
        rgba = picker.get_rgba()
        colors = list(self._stored.custom_colors)
        if not 0 <= index < len(colors):
            return
        color = palettes.to_hex((rgba.red, rgba.green, rgba.blue))
        if colors[index] != color:
            colors[index] = color
            self._set_custom_colors(tuple(colors))

    def _on_add_color(self, row: Adw.ButtonRow) -> None:
        """One more color, a copy of the last, up to the limit."""
        colors = self._stored.custom_colors
        if len(colors) < options_store.MAX_CUSTOM_COLORS:
            self._set_custom_colors(colors + (colors[-1],))

    def _on_remove_color(self, button: Gtk.Button, index: int) -> None:
        """Drop one color, never below the two that a gradient needs."""
        colors = self._stored.custom_colors
        if len(colors) > options_store.MIN_CUSTOM_COLORS:
            self._set_custom_colors(colors[:index] + colors[index + 1:])

    def _on_angle_changed(self, row: Adw.SpinRow, pspec) -> None:
        """The direction of the position gradient in degrees."""
        self._set_options(angle_deg=row.get_value())

    def _on_lines_changed(self, scale: Gtk.Range) -> None:
        """How many contour lines the height range gets."""
        self._set_options(line_count=round(scale.get_value()))

    def _on_smoothing_changed(self, scale: Gtk.Range) -> None:
        """How much the contour lines are generalized."""
        self._set_options(smoothing=round(scale.get_value(), 2))

    def _on_light_tone_changed(self, scale: Gtk.Range) -> None:
        """The light background, sepia to white: the light variant shows it at once."""
        self.variant_group.set_active_name(LIGHT_VARIANT)
        self._set_options(light_tone=round(scale.get_value(), 2))

    def _on_dark_tone_changed(self, scale: Gtk.Range) -> None:
        """The dark background, grey to black: the dark variant shows it at once."""
        self.variant_group.set_active_name(DARK_VARIANT)
        self._set_options(dark_tone=round(scale.get_value(), 2))

    def _on_peaks_changed(self, row: Adw.SwitchRow, pspec) -> None:
        """Whether the summits get a cross."""
        self._set_options(peaks=row.get_active())

    def _on_index_changed(self, row: Adw.SwitchRow, pspec) -> None:
        """Whether every fifth contour line is thicker."""
        self._set_options(index_lines=row.get_active())

    def _on_fade_changed(self, row: Adw.SwitchRow, pspec) -> None:
        """Whether the contour lines fade out at low elevation."""
        self._set_options(fade=row.get_active())

    def _on_water_changed(self, row: Adw.SwitchRow, pspec) -> None:
        """Whether the rivers, the lakes and the coastline are drawn."""
        self._set_options(water=row.get_active())

    def _on_water_fill_changed(self, row: Adw.SwitchRow, pspec) -> None:
        """Whether the lakes, the wide rivers and the sea are filled areas."""
        self._set_options(water_fill=row.get_active())

    def _on_water_color_changed(self, row: Adw.ComboRow, pspec) -> None:
        """Whether the water follows the palette or takes one color of its own."""
        color = (
            self._stored.water_custom_color
            if row.get_selected() == WATER_COLOR_CUSTOM
            else None
        )
        self._set_options(water_color=color)

    def _on_water_color_picked(
        self, picker: Gtk.ColorDialogButton, pspec
    ) -> None:
        """The color of the water: remembered, and drawn when the custom mode is on."""
        rgba = picker.get_rgba()
        color = palettes.to_hex((rgba.red, rgba.green, rgba.blue))
        if color == self._stored.water_custom_color:
            return
        self.water_custom_row.set_subtitle(color)
        self._apply(
            replace(
                self._stored,
                water_custom_color=color,
                options=replace(
                    self._stored.options,
                    water_color=(
                        color if self._stored.options.water_color is not None else None
                    ),
                ),
            )
        )

    def _on_format_changed(self, row: Adw.ComboRow, pspec) -> None:
        """The file format of the wallpaper that comes later."""
        self._apply(replace(self._stored, fmt=FORMAT_IDS[row.get_selected()]))

    def _on_screen_area_changed(self, row: Adw.SwitchRow, pspec) -> None:
        """Whether the preview shows the band that the monitor displays."""
        self._apply(replace(self._stored, show_screen_area=row.get_active()))

    def _on_variant_changed(self, group: Adw.ToggleGroup, pspec) -> None:
        """Dark or light: another background and a lighter palette, not remembered."""
        self._schedule_render()

    def _dark(self) -> bool:
        """Whether the preview shows the dark variant of the palette."""
        return self.variant_group.get_active_name() == DARK_VARIANT

    def _schedule_render(self) -> None:
        """Draw again once the changes stop; a render that is still waiting moves on."""
        if self._stopped:
            return
        if self._timeout:
            GLib.source_remove(self._timeout)
        self._timeout = GLib.timeout_add(RENDER_DELAY_MS, self._on_render_timeout)

    def _on_render_timeout(self) -> bool:
        """Submit the one preview job and keep the spinner up until it comes back."""
        self._timeout = 0
        if self._queue is None or self._stopped:
            return GLib.SOURCE_REMOVE
        self.render_spinner.set_visible(True)
        self._queue.submit(
            RenderJob(
                key=PREVIEW_KEY,
                scene=self.scene,
                options=self._stored.options,
                size=PREVIEW_SIZE,
                dark=self._dark(),
            )
        )
        return GLib.SOURCE_REMOVE

    def _on_rendered(self, key: str, surface: cairo.ImageSurface) -> None:
        """The preview is drawn: keep a clean copy, outline the band, then show it."""
        if self._stopped:
            return
        if self._stored.show_screen_area:
            # The band is painted onto the preview alone, so the picture that
            # goes over the whole screen is taken before the band is there.
            self._clean_texture = textures.texture_from_surface(surface)
            fraction_x, fraction_y = geo.visible_fraction(*self._monitor_pixels)
            textures.draw_screen_area(surface, fraction_x, fraction_y, self._dark())
            self.picture.set_paintable(textures.texture_from_surface(surface))
        else:
            # Without the band this preview is the clean picture already.
            self._clean_texture = textures.texture_from_surface(surface)
            self.picture.set_paintable(self._clean_texture)
        self.render_spinner.set_visible(False)

    def _on_render_error(self, key: str, message: str) -> None:
        """The preview could not be drawn: stop the spinner and say why."""
        if self._stopped:
            return
        self.render_spinner.set_visible(False)
        self._toast(
            self.get_root(), _('Could not draw the preview: {}').format(message)
        )

    def _on_fullscreen_activated(self, action: Gio.SimpleAction, parameter) -> None:
        """The main part of the button: the wallpaper over the whole screen."""
        window = FullscreenPreview(
            self.get_root(),
            self.scene,
            self._stored.options,
            self._dark(),
            geo.fullscreen_side(
                *self._monitor_pixels, self.get_scale_factor(), FINAL_SIZE
            ),
            self._clean_texture,
        )
        window.start()

    def _on_save_activated(self, action: Gio.SimpleAction, parameter) -> None:
        """The Set as Wallpaper entry: save the wallpaper and then set it."""
        self._start_save()

    def _start_save(self) -> None:
        """Write the wallpaper in a worker thread, with a spinner and a toast.

        Nothing is cancelled when the page leaves the window meanwhile: the user
        asked for the files, so the save runs to its end and the window that held
        the page shows the toast.
        """
        if self._saving:
            return
        self._saving = True
        self.save_spinner.set_visible(True)
        self._update_actions()
        root = self.get_root()
        self._toast(root, _('Rendering the wallpaper…'))
        threading.Thread(
            target=self._save_worker,
            args=(root, self.scene, self._stored, self._dark()),
            name='wallpaper-export',
            daemon=True,
        ).start()

    def _save_worker(
        self,
        root: Gtk.Widget | None,
        scene: Scene,
        stored: StoredOptions,
        dark: bool,
    ) -> None:
        """Save the wallpaper off the main thread and hand the outcome back."""
        try:
            saved = export.export_wallpaper(scene, stored.options, stored.fmt)
        except Exception as error:  # every failure becomes one readable message
            main_loop_dispatch(self._on_save_failed, root, str(error))
            return
        self._remember(root, scene, stored, dark)
        main_loop_dispatch(self._on_saved, root, saved)

    def _on_saved(
        self, root: Gtk.Widget | None, saved: wallpaper.SavedWallpaper
    ) -> None:
        """The files are written: make them the wallpaper, then say so."""
        try:
            wallpaper.set_wallpaper(saved.light_path, saved.dark_path)
            text = _('Wallpaper set')
        except Exception as error:  # the files are there, the settings are not
            text = _('Could not save the wallpaper: {}').format(error)
        finally:
            self._finish_save()
        self._toast(root, text)

    def _on_save_failed(self, root: Gtk.Widget | None, message: str) -> None:
        """The wallpaper could not be written: say why."""
        self._finish_save()
        self._toast(root, _('Could not save the wallpaper: {}').format(message))

    def _on_save_to_activated(self, action: Gio.SimpleAction, parameter) -> None:
        """The Save To entry: ask for a file, then write one picture there."""
        if self._saving:
            return
        dialog = Gtk.FileDialog(title=_('Save Wallpaper'), modal=True)
        dialog.set_initial_name(self._save_to_name())
        dialog.set_initial_folder(Gio.File.new_for_path(str(_save_folder())))
        filters = {fmt: _file_filter(fmt) for fmt in FORMAT_IDS}
        store = Gio.ListStore.new(Gtk.FileFilter)
        for fmt in FORMAT_IDS:
            store.append(filters[fmt])
        dialog.set_filters(store)
        dialog.set_default_filter(filters[self._stored.fmt])
        dialog.save(self.get_root(), None, self._on_save_to_chosen)

    def _save_to_name(self) -> str:
        """The name that the chooser proposes for the variant that the page shows."""
        return save_name(
            self.scene.place_name,
            self._stored.options.style,
            self._dark(),
            self._stored.fmt,
        )

    def _on_save_to_chosen(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult
    ) -> None:
        """A file was chosen: write the picture there, while a cancel does nothing."""
        try:
            file = dialog.save_finish(result)
        except GLib.Error as error:
            if error.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                return
            if error.matches(Gtk.DialogError.quark(), Gtk.DialogError.CANCELLED):
                return
            self._toast(
                self.get_root(),
                _('Could not save the wallpaper: {}').format(error.message),
            )
            return
        path = file.get_path()
        if path is not None:
            self._start_save_to(Path(path))

    def _start_save_to(self, path: Path) -> None:
        """Write the shown variant to the chosen path, with the spinner of a save.

        The scene, the options, the format and the variant are taken here, on the
        main thread, before the worker starts, so that the picture matches what
        the page showed when the user picked the file.
        """
        if self._saving:
            return
        self._saving = True
        self.save_spinner.set_visible(True)
        self._update_actions()
        root = self.get_root()
        self._toast(root, _('Rendering the wallpaper…'))
        threading.Thread(
            target=self._save_to_worker,
            args=(
                root,
                self.scene,
                self._stored,
                Path(path),
                self._dark(),
            ),
            name='wallpaper-save-to',
            daemon=True,
        ).start()

    def _save_to_worker(
        self,
        root: Gtk.Widget | None,
        scene: Scene,
        stored: StoredOptions,
        path: Path,
        dark: bool,
    ) -> None:
        """Write one picture off the main thread and hand the outcome back."""
        try:
            written = export.export_image(
                scene, stored.options, stored.fmt, path, dark
            )
        except Exception as error:  # every failure becomes one readable message
            main_loop_dispatch(self._on_save_to_failed, root, str(error))
            return
        # The suffix of the chosen name can pick another format than the options.
        fmt = written.suffix.lower().lstrip('.')
        self._remember(root, scene, replace(stored, fmt=fmt), dark)
        main_loop_dispatch(self._on_save_to_done, root, written)

    def _on_save_to_done(self, root: Gtk.Widget | None, path: Path) -> None:
        """The picture is written: remember its folder, then offer to show it."""
        global _last_save_folder
        _last_save_folder = path.parent
        self._finish_save()
        self._toast_button(
            root,
            _('Saved {}').format(path.name),
            _('Show in Folder'),
            lambda: self._show_in_folder(root, path),
        )

    def _on_save_to_failed(self, root: Gtk.Widget | None, message: str) -> None:
        """The picture could not be written: say why."""
        self._finish_save()
        self._toast(root, _('Could not save the wallpaper: {}').format(message))

    def _remember(
        self,
        root: Gtk.Widget | None,
        scene: Scene,
        stored: StoredOptions,
        dark: bool,
    ) -> None:
        """Add a written picture to the history, still in the worker thread.

        The picture itself is safe by now, so a failure here is only a message.
        """
        try:
            history.add(scene, stored, dark)
        except Exception as error:  # every failure becomes one readable message
            text = _('Could not add to the saved pictures: {}').format(error)
            main_loop_dispatch(self._toast, root, text)
            return
        if hasattr(root, 'refresh_history'):
            main_loop_dispatch(root.refresh_history)

    def _show_in_folder(self, root: Gtk.Widget | None, path: Path) -> None:
        """Open the folder of the saved picture, with the picture selected."""
        if root is None:
            return
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))
        launcher.open_containing_folder(root, None, None)

    def _finish_save(self) -> None:
        """Let the button work again, while the page is still in its window."""
        self._saving = False
        if self._stopped or self.get_root() is None:
            return
        self.save_spinner.set_visible(False)
        self._update_actions()

    def _toast(self, root: Gtk.Widget | None, text: str) -> None:
        """Show a message in the window of the page, which may have left by now."""
        if hasattr(root, 'show_toast'):
            root.show_toast(text)

    def _toast_button(
        self,
        root: Gtk.Widget | None,
        text: str,
        label: str,
        callback: Callable[[], None],
    ) -> None:
        """Show a message with one button, through the overlay that the window shows.

        The window of the page may have left by now, and a window without an
        overlay still shows the message, only without the button.
        """
        overlay = getattr(root, 'toast_overlay', None)
        if overlay is None:
            self._toast(root, text)
            return
        toast = Adw.Toast(title=text, button_label=label)
        toast.connect('button-clicked', lambda toast: callback())
        overlay.add_toast(toast)


def save_name(place: str, style: Style, dark: bool, fmt: str) -> str:
    """The file name that Save To proposes: the place, the style and the variant."""
    variant = 'dark' if dark else 'light'
    style_part = wallpaper.slugify(STYLE_NAMES[style])
    return f'{wallpaper.slugify(place)}-{style_part}-{variant}.{fmt}'


def _file_filter(fmt: str) -> Gtk.FileFilter:
    """The filter of one wallpaper format, under the name that the chooser shows."""
    names = {'svg': _('SVG Image'), 'jxl': _('JPEG XL Image'), 'png': _('PNG Image')}
    file_filter = Gtk.FileFilter()
    file_filter.set_name(names[fmt])
    file_filter.add_pattern(f'*.{fmt}')
    return file_filter


def _save_folder() -> Path:
    """The folder of the last Save To, else the pictures folder, else the home."""
    if _last_save_folder is not None:
        return _last_save_folder
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    if pictures is not None and Path(pictures).is_dir():
        return Path(pictures)
    return Path.home()


def _rgba(color: str) -> Gdk.RGBA:
    """The opaque RGBA of a '#rrggbb' color, for a color picker."""
    rgba = Gdk.RGBA()
    rgba.parse(color)
    return rgba
