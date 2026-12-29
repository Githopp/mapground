# history_sidebar.py
#
# Copyright 2026 Githopp
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The gallery beside the map: every saved picture with its place and its options.

A list view makes widgets only for the entries on the screen, so a long history
loads its small pictures while the user scrolls. The sidebar only shows entries
and reports clicks; the window opens and removes them.
"""

from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import framing  # noqa: E402
from .history import HistoryEntry  # noqa: E402
from .render import STYLE_NAMES  # noqa: E402

#: Side of a small picture, in the logical pixels of the screen.
PICTURE_SIZE = 200

#: Space between the small picture and the lines of text below it.
CARD_SPACING = 3
#: Space above and below a card, and around the button in its corner.
CARD_MARGIN = 6


class HistoryItem(GObject.Object):
    """One entry in the model of the list view, which takes only GObjects."""

    def __init__(self, entry: HistoryEntry) -> None:
        super().__init__()
        self.entry = entry


class HistoryCard(Gtk.Box):
    """One entry: the small picture, the place, the style and the position."""

    def __init__(self) -> None:
        super().__init__(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=CARD_SPACING,
            margin_top=CARD_MARGIN,
            margin_bottom=CARD_MARGIN,
            halign=Gtk.Align.CENTER,
        )

        self._picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self._picture.set_size_request(PICTURE_SIZE, PICTURE_SIZE)
        self._picture.set_overflow(Gtk.Overflow.HIDDEN)
        self._picture.add_css_class('card')

        self.remove_button = Gtk.Button(
            icon_name='user-trash-symbolic',
            tooltip_text=_('Remove from Saved Pictures'),
            halign=Gtk.Align.END,
            valign=Gtk.Align.START,
            margin_top=CARD_MARGIN,
            margin_end=CARD_MARGIN,
        )
        self.remove_button.add_css_class('osd')
        self.remove_button.add_css_class('circular')

        overlay = Gtk.Overlay(child=self._picture)
        overlay.add_overlay(self.remove_button)
        self.append(overlay)

        self._place = self._add_label('heading')
        self._style = self._add_label('caption')
        self._position = self._add_label('caption', 'dim-label')

    def show_entry(self, entry: HistoryEntry) -> None:
        """Show another entry; the list view uses its widgets again while it scrolls."""
        options = entry.stored.options
        try:
            texture = Gdk.Texture.new_from_filename(str(entry.thumbnail_path))
        except GLib.Error:
            # The entry works without its small picture, so the card stays empty.
            texture = None
        self._picture.set_paintable(texture)
        self._place.set_label(entry.place_name)
        self._style.set_label(f'{STYLE_NAMES[options.style]} · {options.palette.name}')
        self._position.set_label(
            f'{framing.format_position(entry.box.lat, entry.box.lon)}'
            f' · {framing.format_width(entry.box.width_m)}'
        )
        self.set_tooltip_text(f'{entry.created:%x %X}')

    def _add_label(self, *css_classes: str) -> Gtk.Label:
        """One line of text below the picture, never wider than the picture."""
        label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1)
        label.set_hexpand(True)
        for css_class in css_classes:
            label.add_css_class(css_class)
        self.append(label)
        return label


class HistorySidebar(Adw.Bin):
    """The scrolled list of the saved pictures."""

    __gtype_name__ = 'MapgroundHistorySidebar'

    __gsignals__ = {
        'entry-activated': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'entry-removed': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    def __init__(self) -> None:
        super().__init__()
        self._store = Gio.ListStore.new(HistoryItem)

        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._on_setup)
        factory.connect('bind', self._on_bind)

        view = Gtk.ListView(
            model=Gtk.NoSelection(model=self._store),
            factory=factory,
            single_click_activate=True,
        )
        view.add_css_class('navigation-sidebar')
        view.connect('activate', self._on_activate)

        self.set_child(
            Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=view)
        )

    @property
    def empty(self) -> bool:
        """Whether there is no entry to show."""
        return self._store.get_n_items() == 0

    def show_entries(self, entries: list[HistoryEntry]) -> None:
        """Show these entries, in this order, in place of the ones before."""
        self._store.splice(
            0, self._store.get_n_items(), [HistoryItem(entry) for entry in entries]
        )

    def _on_setup(self, factory, list_item: Gtk.ListItem) -> None:
        """Make the card of a row; the button asks the row which entry it shows."""
        card = HistoryCard()
        card.remove_button.connect(
            'clicked',
            lambda button: self.emit('entry-removed', list_item.get_item().entry),
        )
        list_item.set_child(card)

    def _on_bind(self, factory, list_item: Gtk.ListItem) -> None:
        """Put an entry onto the card of a row."""
        list_item.get_child().show_entry(list_item.get_item().entry)

    def _on_activate(self, view: Gtk.ListView, position: int) -> None:
        """A click on a card, or Enter on it."""
        self.emit('entry-activated', self._store.get_item(position).entry)
