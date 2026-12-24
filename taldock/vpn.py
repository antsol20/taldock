"""VPN profiles and their state, from NetworkManager over GDBus.

Event-driven like `nm.py`, but fully asynchronous: reading the saved profiles
costs one round trip each, and nothing here is worth holding up the first
draw for.

"Up" is NetworkManager's word, not proof that the tunnel passes traffic.
WireGuard has no connection to speak of -- the interface is up whether or not
the far end is reachable -- and its last-handshake time, the honest answer, is
readable only by root.
"""
from __future__ import annotations

from gi.repository import Gio, GLib, GObject

from .nm import NM, NM_PATH

SETTINGS_PATH = NM_PATH + "/Settings"
PROFILE_IFACE = NM + ".Settings.Connection"
ACTIVE_IFACE = NM + ".Connection.Active"
PROPS_IFACE = "org.freedesktop.DBus.Properties"

#: connection.type values that are VPNs: "vpn" is every plugin (OpenVPN,
#: OpenConnect, ...); WireGuard is a device type of its own.
VPN_TYPES = ("wireguard", "vpn")

DOWN, BUSY, UP = "down", "busy", "up"
# NM_ACTIVE_CONNECTION_STATE. Deactivated is DOWN, and so is anything unknown.
_STATES = {1: BUSY, 2: UP, 3: BUSY}

CALL_TIMEOUT_MS = 5000


class Vpn:
    __slots__ = ("path", "name", "kind", "state", "active_path", "ip4", "error")

    def __init__(self, path, name, kind):
        self.path = path            # the saved profile
        self.name = name
        self.kind = kind
        self.state = DOWN
        self.active_path = None
        self.ip4 = ""
        self.error = ""             # why the last attempt from here failed


class VpnMonitor(GObject.Object):
    """Every VPN profile NetworkManager knows about, up or not."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self):
        super().__init__()
        self.vpns = []
        self._generation = 0        # discards replies to superseded reads
        self._reload_source = 0
        self._state_source = 0
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error:
            self._bus = None
            return
        for iface, member, path, arg0, handler in (
                (PROPS_IFACE, "PropertiesChanged", None, ACTIVE_IFACE,
                 self._queue_states),
                (PROPS_IFACE, "PropertiesChanged", NM_PATH, NM,
                 self._on_manager),
                (NM + ".Settings", "NewConnection", SETTINGS_PATH, None,
                 self._queue_reload),
                (NM + ".Settings", "ConnectionRemoved", SETTINGS_PATH, None,
                 self._queue_reload),
                (PROFILE_IFACE, "Updated", None, None, self._queue_reload)):
            self._bus.signal_subscribe(NM, iface, member, path, arg0,
                                       Gio.DBusSignalFlags.NONE, handler)
        # Also does the first read, and survives NetworkManager restarting.
        Gio.bus_watch_name_on_connection(
            self._bus, NM, Gio.BusNameWatcherFlags.NONE,
            lambda *_a: self._queue_reload(), self._on_nm_gone)

    @property
    def state(self):
        """One answer for the icon: busy beats up beats down."""
        states = {vpn.state for vpn in self.vpns}
        return next((s for s in (BUSY, UP) if s in states), DOWN)

    # -- reading -----------------------------------------------------------
    def _call(self, path, iface, method, args, on_reply):
        """`on_reply(result, error)`; result is the unpacked reply tuple."""
        def done(bus, res):
            try:
                reply = bus.call_finish(res).unpack()
            except GLib.Error as exc:
                # "GDBus.Error:<name>: <text>"; strip_remote_error() works on a
                # copy under PyGObject, so it changes nothing.
                on_reply(None, exc.message.rsplit(": ", 1)[-1])
                return
            on_reply(reply, None)
        self._bus.call(NM, path, iface, method, args, None,
                       Gio.DBusCallFlags.NONE, CALL_TIMEOUT_MS, None, done)

    def _on_nm_gone(self, *_a):
        self._generation += 1
        self.vpns = []
        self.emit("changed")

    def _on_manager(self, _bus, _sender, _path, _iface, _signal, params):
        if "ActiveConnections" in params.unpack()[1]:
            self._queue_states()

    # Signals come in bursts, so both reads are coalesced.
    def _queue_reload(self, *_a):
        if not self._reload_source:
            self._reload_source = GLib.timeout_add(50, self._reload)

    def _queue_states(self, *_a):
        if not self._state_source:
            self._state_source = GLib.timeout_add(30, self._read_states)

    def _reload(self):
        self._reload_source = 0
        self._generation += 1
        generation = self._generation
        found = []

        def listed(reply, _error):
            if generation != self._generation or reply is None:
                return
            pending = set(reply[0])
            if not pending:
                self._profiles_read([])

            def got(path, settings):
                if generation != self._generation:
                    return
                conn = (settings[0] if settings else {}).get("connection", {})
                if conn.get("type") in VPN_TYPES:
                    found.append(Vpn(path, conn.get("id", ""), conn["type"]))
                pending.discard(path)
                if not pending:
                    self._profiles_read(found)

            for path in reply[0]:
                self._call(path, PROFILE_IFACE, "GetSettings", None,
                           lambda r, _e, p=path: got(p, r))

        self._call(SETTINGS_PATH, NM + ".Settings", "ListConnections", None,
                   listed)
        return GLib.SOURCE_REMOVE

    def _profiles_read(self, found):
        old = {vpn.path: vpn for vpn in self.vpns}
        for vpn in found:
            if vpn.path in old:
                vpn.error = old[vpn.path].error
        self.vpns = sorted(found, key=lambda v: v.name.lower())
        self._read_states()

    def _read_states(self):
        if self._state_source:
            GLib.source_remove(self._state_source)
            self._state_source = 0
        if not self.vpns:
            self.emit("changed")
            return GLib.SOURCE_REMOVE
        # One call for every active connection and its addresses.
        self._call("/org/freedesktop", "org.freedesktop.DBus.ObjectManager",
                   "GetManagedObjects", None, self._on_objects)
        return GLib.SOURCE_REMOVE

    def _on_objects(self, reply, _error):
        if reply is None:
            return
        objects = reply[0]
        active = {}
        for path, ifaces in objects.items():
            props = ifaces.get(ACTIVE_IFACE)
            if props and _STATES.get(props.get("State")):
                active[props.get("Connection")] = (path, props)
        for vpn in self.vpns:
            path, props = active.get(vpn.path, (None, {}))
            vpn.active_path = path
            vpn.state = _STATES.get(props.get("State"), DOWN)
            config = objects.get(props.get("Ip4Config"), {})
            addresses = config.get(NM + ".IP4Config", {}).get("AddressData")
            vpn.ip4 = addresses[0].get("address", "") if addresses else ""
            if vpn.state == UP:
                vpn.error = ""
        self.emit("changed")

    # -- switching ---------------------------------------------------------
    def set_up(self, vpn, wanted):
        """Bring `vpn` up or down; the outcome arrives through `changed`."""
        def replied(_reply, error):
            # The list may have been rebuilt while the call was out.
            current = next((v for v in self.vpns if v.path == vpn.path), None)
            if current is not None:
                current.error = error or ""
            self._queue_states()

        if wanted:
            self._call(NM_PATH, NM, "ActivateConnection",
                       GLib.Variant("(ooo)", (vpn.path, "/", "/")), replied)
        elif vpn.active_path:
            self._call(NM_PATH, NM, "DeactivateConnection",
                       GLib.Variant("(o)", (vpn.active_path,)), replied)
        else:
            self._queue_states()
