# fullscreen.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The preview over the whole screen: the wallpaper as the desktop shows it.

The picture is scaled to cover the screen, centered and cropped, which is what
GNOME calls "zoom" in the picture options of a wallpaper. A sharp picture of a
whole screen takes a moment to draw, so the preview of the page fills the screen
at once and a spinner marks the wait; a click, Escape and the close button leave
the window again.
"""

import threading
from gettext import gettext as _

import cairo
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from . import render, textures  # noqa: E402
from .loader import main_loop_dispatch  # noqa: E402
from .render import RenderOptions, Scene  # noqa: E402

#: The side of the spinner that marks the wait for the sharp picture, in pixels.
SPINNER_SIZE = 48

#: The margins of the close button, so it stays clear of the screen edge.
CLOSE_MARGIN = 18


class FullscreenPreview(Adw.Window):
    """One wallpaper over the whole screen, exactly as the desktop shows it."""

    def __init__(
        self,
        parent: Gtk.Window | None,
        scene: Scene,
        options: RenderOptions,
        dark: bool,
        side: int,
        placeholder: Gdk.Texture | None,
    ) -> None:
        super().__init__()
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_title(_('Preview'))

        self._parent = parent
        self._scene = scene
        self._options = options
        self._dark = dark
        self._side = side
        self._closed = False

        self.picture = Gtk.Picture(
            content_fit=Gtk.ContentFit.COVER,
            can_shrink=True,
            hexpand=True,
            vexpand=True,
        )
        if placeholder is not None:
            self.picture.set_paintable(placeholder)

        self.spinner = Adw.Spinner(
            width_request=SPINNER_SIZE,
            height_request=SPINNER_SIZE,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )

        close_button = Gtk.Button(
            icon_name='window-close-symbolic',
            halign=Gtk.Align.END,
            valign=Gtk.Align.START,
            margin_start=CLOSE_MARGIN,
            margin_end=CLOSE_MARGIN,
            margin_top=CLOSE_MARGIN,
            margin_bottom=CLOSE_MARGIN,
            tooltip_text=_('Leave Preview'),
        )
        close_button.add_css_class('osd')
        close_button.add_css_class('circular')
        close_button.connect('clicked', self._on_close_clicked)

        overlay = Gtk.Overlay(child=self.picture)
        overlay.add_overlay(self.spinner)
        overlay.add_overlay(close_button)
        self.set_content(overlay)

        self.connect('close-request', self._on_close_request)

        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self._on_key_pressed)
        self.add_controller(keys)

        click = Gtk.GestureClick()
        click.connect('released', self._on_picture_released)
        self.picture.add_controller(click)

    def start(self) -> None:
        """Fill the screen with the window and start the worker that draws it sharp."""
        self.fullscreen()
        self.present()
        threading.Thread(
            target=self._work, name='fullscreen-preview', daemon=True
        ).start()

    def _work(self) -> None:
        """Draw the wallpaper off the main thread and hand the picture back."""
        try:
            surface = render.render_surface(
                self._scene, self._options, self._side, self._dark
            )
        except Exception as error:  # every failure becomes one readable message
            main_loop_dispatch(self._on_failed, str(error))
            return
        main_loop_dispatch(self._on_rendered, surface)

    def _on_rendered(self, surface: cairo.ImageSurface) -> None:
        """The sharp picture is there: show it and stop the spinner, unless closed."""
        if self._closed:
            return
        self.picture.set_paintable(textures.texture_from_surface(surface))
        self.spinner.set_visible(False)

    def _on_failed(self, message: str) -> None:
        """The wallpaper could not be drawn: leave the preview and say why."""
        self.close()
        if hasattr(self._parent, 'show_toast'):
            self._parent.show_toast(
                _('Could not draw the preview: {}').format(message)
            )

    def _on_close_request(self, window: Adw.Window) -> bool:
        """Remember that the window is going, so a late picture is dropped."""
        self._closed = True
        return False

    def _on_close_clicked(self, button: Gtk.Button) -> None:
        """The close button in the corner leaves the preview."""
        self.close()

    def _on_key_pressed(
        self, controller: Gtk.EventControllerKey, keyval: int, keycode: int, state
    ) -> bool:
        """Escape leaves the preview; every other key goes on to the window."""
        if keyval != Gdk.KEY_Escape:
            return False
        self.close()
        return True

    def _on_picture_released(
        self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float
    ) -> None:
        """A click on the picture leaves the preview."""
        self.close()
