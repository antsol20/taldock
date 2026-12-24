"""VPN status: a shield that is green when up and struck through when down."""
from __future__ import annotations

import math

from gi.repository import GLib, Gtk

from ..popup import Popup, label, separator
from ..util import now, rgba, with_alpha
from ..vpn import BUSY, DOWN, UP
from .base import CELL_PAD, PanelItem

ANIM_MS = 40
PULSE_HZ = 1.15

KINDS = {"wireguard": "WireGuard", "vpn": "VPN"}


class VpnItem(PanelItem):
    def setup(self):
        self._anim = 0
        self._rows = {}             # profile path -> (switch, detail label)
        self._syncing = False
        self.vpn = self.dock.vpn
        self._handler = self.vpn.connect("changed", self._on_changed)

    def destroy(self):
        self.vpn.disconnect(self._handler)
        self._stop_anim()
        super().destroy()

    def measure(self, height):
        # Nothing to report on a machine with no VPN configured.
        return 14 + CELL_PAD * 2 if self.vpn.vpns else 0

    def _on_changed(self, *_a):
        if self.vpn.state == BUSY:
            if not self._anim:
                self._anim = GLib.timeout_add(ANIM_MS, self._tick_anim)
        else:
            self._stop_anim()
        # The first VPN profile appearing, or the last one going.
        if (self.w > 0) != bool(self.vpn.vpns):
            self.dock.invalidate_status_layout()
        self._sync_popup()
        self.redraw()

    def _tick_anim(self):
        self.redraw()
        return GLib.SOURCE_CONTINUE

    def _stop_anim(self):
        if self._anim:
            GLib.source_remove(self._anim)
            self._anim = 0

    # -- glyph -------------------------------------------------------------
    @staticmethod
    def _shield(cr, cx, cy):
        cr.move_to(cx, cy - 7.6)
        cr.curve_to(cx + 2.0, cy - 6.0, cx + 4.2, cy - 5.3, cx + 6.2, cy - 5.2)
        cr.curve_to(cx + 6.5, cy + 0.8, cx + 4.6, cy + 5.2, cx, cy + 7.6)
        cr.curve_to(cx - 4.6, cy + 5.2, cx - 6.5, cy + 0.8, cx - 6.2, cy - 5.2)
        cr.curve_to(cx - 4.2, cy - 5.3, cx - 2.0, cy - 6.0, cx, cy - 7.6)
        cr.close_path()

    def draw(self, cr, w, h):
        self.draw_plate(cr, w, h)
        cx, cy = w / 2, h / 2
        state = self.vpn.state
        cr.set_line_cap(1)
        cr.set_line_join(1)
        self._shield(cr, cx, cy)
        # Filled against hollow, as well as green against amber, so the two
        # states do not depend on telling the colours apart.
        if state == UP:
            rgba(cr, self.theme["ok"])
            cr.fill()
            rgba(cr, with_alpha(self.theme["bg"], 1.0))
            cr.set_line_width(1.8)
            cr.move_to(cx - 2.8, cy - 0.1)
            cr.line_to(cx - 0.7, cy + 2.1)
            cr.line_to(cx + 3.0, cy - 2.3)
            cr.stroke()
            return
        if state == BUSY:
            beat = 0.5 + 0.5 * math.sin(now() * math.tau * PULSE_HZ)
            colour = with_alpha(self.theme["accent"], 0.35 + 0.65 * beat)
            rgba(cr, with_alpha(colour, 0.25 * beat))
            cr.fill_preserve()
        else:
            colour = self.theme["warn"]
        rgba(cr, colour)
        cr.set_line_width(1.6)
        cr.stroke()
        if state == DOWN:
            for width, col in ((3.6, with_alpha(self.theme["bg"], 1.0)), (1.6, colour)):
                rgba(cr, col)
                cr.set_line_width(width)
                cr.move_to(cx - 6.4, cy + 6.4)
                cr.line_to(cx + 6.4, cy - 6.4)
                cr.stroke()

    def tooltip(self):
        lines = []
        for vpn in self.vpn.vpns:
            if vpn.state == UP:
                lines.append("  ·  ".join(
                    t for t in (f"{vpn.name}: on", vpn.ip4) if t))
            elif vpn.state == BUSY:
                lines.append(f"{vpn.name}: changing…")
        return "\n".join(lines) or "VPN off"

    # -- popup -------------------------------------------------------------
    def on_click(self, button, x, y, event):
        if button != 1:
            return False
        if self.popup:
            self.close_popup()
        else:
            self.open_popup(self._build_popup())
        return True

    def _build_popup(self):
        pop = Popup(self.dock, padding=13)
        pop.content.set_size_request(280, -1)
        pop.content.get_style_context().add_class("td-popup")
        pop.content.pack_start(label("VPN", "td-title"), False, False, 0)
        pop.content.pack_start(separator(), False, False, 4)

        self._rows = {}
        for vpn in self.vpn.vpns:
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            text.pack_start(label(vpn.name), False, False, 0)
            detail = label("", "td-dim")
            text.pack_start(detail, False, False, 0)
            toggle = Gtk.Switch()
            toggle.set_valign(Gtk.Align.CENTER)
            toggle.connect("notify::active", self._on_toggle, vpn.path)
            row = Gtk.Box(spacing=8)
            row.set_margin_top(4)
            row.set_margin_bottom(4)
            row.pack_start(text, True, True, 0)
            row.pack_end(toggle, False, False, 0)
            pop.content.pack_start(row, False, False, 0)
            self._rows[vpn.path] = (toggle, detail)
        self._sync_rows()
        pop.connect("destroy", lambda *_a: self._rows.clear())
        pop.open_at(self.dock.item_center_root(self))
        return pop

    def _sync_popup(self):
        if self.popup is None:
            return
        if {vpn.path for vpn in self.vpn.vpns} != set(self._rows):
            self.close_popup()      # a profile came or went; rare enough
            return
        self._sync_rows()

    def _sync_rows(self):
        # Moving a switch to match reality must not count as a request.
        self._syncing = True
        for vpn in self.vpn.vpns:
            toggle, detail = self._rows[vpn.path]
            if vpn.state != BUSY:
                toggle.set_active(vpn.state == UP)
            toggle.set_sensitive(vpn.state != BUSY)
            status = {UP: "On", BUSY: "Changing…", DOWN: "Off"}[vpn.state]
            parts = [status, vpn.error or vpn.ip4 or KINDS[vpn.kind]]
            detail.set_text("  ·  ".join(parts))
            detail.set_tooltip_text(vpn.error or None)
        self._syncing = False

    def _on_toggle(self, toggle, _param, path):
        if self._syncing:
            return
        for vpn in self.vpn.vpns:
            if vpn.path == path:
                self.vpn.set_up(vpn, toggle.get_active())
