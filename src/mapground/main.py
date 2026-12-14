# main.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gio, Gtk  # noqa: E402


class MapgroundApplication(Adw.Application):
    """The application object: the window, the actions and the About dialog."""

    __gtype_name__ = 'MapgroundApplication'

    def __init__(self, version, **kwargs):
        super().__init__(
            application_id='io.github.Githopp.Mapground',
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
            resource_base_path='/io/github/Githopp/Mapground/',
            **kwargs,
        )
        self._version = version

        quit_action = Gio.SimpleAction.new('quit', None)
        quit_action.connect('activate', self.on_quit_action)
        self.add_action(quit_action)
        self.set_accels_for_action('app.quit', ['<primary>q'])

        about_action = Gio.SimpleAction.new('about', None)
        about_action.connect('activate', self.on_about_action)
        self.add_action(about_action)

    def do_activate(self):
        window = self.props.active_window
        if window is None:
            # Imported here so that the module can be inspected without a
            # display and without the compiled GResource.
            from .window import MapgroundWindow

            window = MapgroundWindow(application=self)
        window.present()

    def on_quit_action(self, action, parameter):
        self.quit()

    def on_about_action(self, action, parameter):
        about = Adw.AboutDialog(
            application_name=_('Mapground'),
            application_icon='io.github.Githopp.Mapground',
            developer_name='Githopp',
            developers=['Githopp'],
            version=self._version,
            license_type=Gtk.License.GPL_3_0,
        )
        about.add_credit_section(
            _('Data'),
            [
                _('Map data © OpenStreetMap contributors'),
                _('Elevation data: AWS Terrain Tiles (Mapzen)'),
            ],
        )
        about.present(self.props.active_window)


def main(version):
    """Run the application."""
    app = MapgroundApplication(version=version)
    return app.run(sys.argv)
