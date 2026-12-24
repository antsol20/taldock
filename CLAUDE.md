# taldock — notes for future sessions

A dock/panel replacing `xfce4-panel` on Xubuntu 26.04 (Xfce 4.20, X11).
Read `README.md` first for what it does and how it is configured; this file
records the things that are not obvious from the code.

## Layout of the code

| File | Role |
| --- | --- |
| `dock.py` | The window: geometry, struts, layout, painting, input dispatch |
| `launchers.py` | Centre zone — icon state, magnification, indicators, menus |
| `windows.py` | libwnck wrapper: window→app matching and grouping |
| `appmenu.py` | Applications menu popup |
| `windowlist.py` | Hover popup listing an app's windows and browser tabs |
| `popup.py` | Shared rounded popup window + the CSS for popup contents |
| `widgets/` | Status-area cells (`PanelItem` subclasses), registered in `dock.WIDGETS` |
| `sni.py`, `dbusmenu.py` | StatusNotifier tray host and its menu renderer |
| `pulse.py`, `nm.py` | ctypes libpulse binding; NetworkManager over GDBus |
| `vpn.py` | VPN profiles, their state and switching, also from NetworkManager |
| `talflow.py` | Hold-to-talk dictation: record, transcribe, deliver |
| `hotkey.py` | Passive X key grab that reports release as well as press |
| `xtype.py` | Synthetic typing through XTest, and the X focus query |
| `tabs.py` | Unix-socket server receiving browser tab lists |
| `x11.py` | ctypes libX11 shim for what GDK does not expose |

The whole bar is one `GtkDrawingArea`. Status widgets are **not** GTK
widgets — they are `PanelItem` objects the dock paints in sequence and
hit-tests by x position. Add a widget by subclassing `PanelItem`
(`measure`/`draw`/`on_click`) and registering it in `dock.WIDGETS`.

## Traps already hit — do not reintroduce

- **`Gdk.Rectangle(x=…, y=…)` silently returns zeros.** It is a boxed struct
  and PyGObject ignores constructor arguments. Use `util.rect()`.
- **`Gdk.property_change` and `Gdk.Window.add_filter` are not introspectable**
  in PyGObject. That is why `x11.py` exists (struts go through libX11), and
  why the tray is StatusNotifier-only rather than XEmbed — XEmbed needs raw
  `ClientMessage` handling that GDK will not hand us.
- **Never call our own D-Bus service synchronously.** Once taldock owns
  `org.kde.StatusNotifierWatcher`, a `call_sync` to it blocks the main loop
  that must answer it — a hard deadlock that stopped struts being applied.
  `sni.py` short-circuits when the watcher's owner is our own unique name.
- **Hover popups must not take a seat grab.** The grab makes the dock see a
  leave, which closes the popup, which restores the hover: a flicker loop.
  `Popup(..., grab=False)` for hover, `grab=True` for click-opened popups.
- **A handler returning `True` stops later handlers.** Cost an hour of
  debugging when instrumenting `_on_motion` from outside.
- **Magnification layout must be continuous in `pointer_x`.** The first
  version anchored the row to the icon nearest the pointer; when the nearest
  icon changed, the row jumped ~10px in a single motion event, which is what
  made it feel jerky. `layout()` now expands the row about the pointer's
  fractional position along it. `tools/check_layout_continuity.py` is a
  regression check for exactly this.
- **`GLib.spawn_async(["/usr/bin/env", cmd])` always succeeds**, because
  `/usr/bin/env` exists; the failure happens in the child where no exception
  can reach you. A fallback list built that way silently never gets past its
  first entry, which is why "Open System Monitor" did nothing. Use
  `util.launch_first()`, which resolves each binary with
  `GLib.find_program_in_path` first.
- **Never `grab_focus()` a list row while a search entry is open.** It moves
  focus off the entry, so Backspace and the arrow keys stop reaching it and
  typing feels broken. Selection is a style class plus
  `listbox.select_row()`; focus stays in the entry. Category buttons are
  `set_can_focus(False)` for the same reason.
- **Tray icons need the `-symbolic` variant.** Themed tray art is drawn for
  a light panel: nm-applet's `nm-signal-*` is a 22px raster whose dominant
  colour is pure black, so on our bar only its brightest bar survived and it
  read as "one tall bar, or none". `ICONS.symbolic_surface()` prefers the
  monochrome scalable variant and tints it with the panel foreground.
- **A grabbed popup's dismiss test must use root coordinates.** With a seat
  grab GTK routes clicks on our *own* other windows -- the bar -- to the
  popup's `button-press-event`, but does **not** translate the coordinates:
  `event.x/y` still refer to the window the click landed on. Comparing those
  against the popup's allocation called a click on the bar "inside" whenever
  it happened to fall within the popup's width, so the applications menu
  swallowed clicks on the menu button (and on the left third of the bar)
  instead of closing, and could not be toggled shut. `Popup._on_button`
  subtracts the popup window's origin from `event.x_root/y_root`. Note the
  symptom is position-dependent: clicking the bar *beyond* the popup's width
  always worked, which makes this look like a menu-button bug rather than a
  coordinate bug.

- **PyGObject does not expose the XF86 keysyms.** There is no
  `Gdk.KEY_XF86AudioRaiseVolume` -- the lookup raises `AttributeError` at the
  moment the key is pressed, inside a signal handler, so it surfaces as a
  traceback in the dock's log rather than as an import error, and the key
  simply appears to do nothing. `popup.py` spells the four values out from
  `X11/XF86keysym.h`.

- **A popup with a seat grab swallows the media keys.** While one is open
  xfsettingsd never sees them, so the xfconf shortcut that runs
  `taldock --volume-up` cannot fire -- the same mechanism that forces
  Super-to-close to be handled inside the applications menu. `Popup._on_key`
  routes them to the dock, which is why the volume keys work while the mixer
  itself is open. Any popup that overrides `_on_key` has to call
  `self._media_key(event)` on its way out, as `AppMenuPopup` does.

- **Do not connect `key-press-event` in a Popup subclass.** `Popup.__init__`
  already connects `self._on_key`, and Python resolves that to the
  subclass's override -- so `AppMenuPopup` connecting it again ran the
  handler twice for every keypress. It was invisible only because the
  handler returns `True` for everything it acts on, which stops the second
  invocation; the keys it ignores ran it twice for nothing. A media key
  reached that way would have stepped the volume twice.

- **A shared scratch keycode corrupts characters that are already in
  flight.** `xtype.py` types characters outside the layout by binding them to
  an unused keycode. Reusing one keycode for each in turn looks safe -- the
  key events are generated before the next `XChangeKeyboardMapping`, and X
  delivers events to a client in order -- but it is not: Xlib refreshes its
  keymap cache as soon as it *reads* the MappingNotify off the socket, which
  can happen while draining the connection and therefore before the
  application dispatches the earlier key events. An em dash came out as the
  smart quote typed after it. Each distinct character now gets its own
  keycode (18 are free on this machine), bound before any of them is typed
  and released only once the whole transcript has drained.

- **A chord containing Super is order-dependent on XFCE, and fails
  silently.** XFCE implements its bare-modifier shortcut
  (`/commands/custom/Super_L`, the applications menu) as a passive grab on
  Super with an *empty* modifier mask. Pressing Super with nothing else held
  activates it, and xfsettingsd then owns the keyboard until Super comes back
  up -- so the rest of the chord never reaches our own passive grab. Press
  Ctrl first and the mask no longer matches empty, the bare grab never fires,
  and the same chord works every time. That order dependence is the whole
  diagnostic difficulty: it presents as "worked once, then never again", with
  nothing in any log. Measured: 2/2 Ctrl-first, 0/2 Super-first, 4/4 either
  way with the bare Super binding temporarily removed. talflow's default
  shortcut is therefore `<Primary><Alt>space`, and
  `talflow.bare_modifier_conflicts()` warns in the popup if a configured one
  has the problem. Note this is the *same* trap as the Super-key note further
  down, seen from the other side -- there we avoid taking such a grab, here we
  are the victim of one.

- **`PA_SUBSCRIPTION_MASK_SERVER` is `0x0080`, not `0x0100`.** `0x0100` is
  the deprecated AUTOLOAD bit, and passing it made `pa_context_subscribe`
  reject the mask outright -- so **no** subscription events arrived at all,
  for sinks or sources. The bug hid for a long time because every setter in
  `pulse.py` updates its own cache and emits `changed` before calling
  libpulse, so anything done through the dock's own mixer looked perfectly
  live; only changes made elsewhere (pavucontrol, `wpctl`, a headset button,
  the hardware mic-mute key) were invisible. It surfaced only when talflow
  needed to know the microphone had been muted by something else. Verify a
  change of this kind against an external tool, never against the dock's own
  controls.

- **`hotkey.py` must pin the GTK version itself.** It calls
  `Gtk.accelerator_parse`, which returns two values under GTK 3 and three
  under GTK 4. Inside the dock the pin in `dock.py` has already happened, so
  an unpinned import works; run from a tool that has not loaded GTK and
  PyGObject picks GTK 4 and the call fails with `too many values to unpack`
  -- at parse time, not import time.

- **Xlib's default error handler calls `exit()`.** `XGrabKey` reports a
  combination that is already taken asynchronously, as BadAccess, so without
  a handler installed a taken shortcut would terminate the dock rather than
  report itself. `hotkey.py` installs one, chains anything that is not ours
  to GDK's (the handler is global to the process, not per-connection), and
  keeps the ctypes trampoline at module scope -- a collected closure would
  segfault the next time Xlib called it.

- **An animation's `t` must be clamped where it is *drawn*, not only where
  it is expired.** `LauncherZone`'s tick callback clears `bounce_t0` once
  `BOUNCE_SEC` has passed and then queues a draw, but `draw()` takes its own
  `now()` a few milliseconds later -- so the final frame of a launch bounce
  can arrive at `t = 1.002`. `(1.0 - t) ** 1.5` on a negative base returns a
  **complex** number in Python rather than raising, which travels silently
  down to `cr.translate()` and surfaces there as `TypeError: must be real
  number, not complex`, inside the draw handler, aborting `_on_draw` -- so
  the entire bar, status widgets included, fails to paint that frame. It is
  rare enough (one frame at the end of a bounce) to look like a random
  flicker. Found in `~/.xsession-errors` while chasing something else.

- **A `Gtk.IconSize` is a request, not a size.** `set_from_gicon(icon,
  LARGE_TOOLBAR)` asks for 24px, but an icon theme with no 24px variant
  hands back the next size up and GTK3 draws it unscaled: `claude-desktop`
  (16/32/48/… only) came out 32px in the applications menu beside a 24px
  ChatGPT, pushing its text 8px right. `set_pixel_size()` is what forces
  the scale. Measure with a `Gtk.OffscreenWindow` rather than by eye.

- **Animate off the frame clock** (`add_tick_callback`), not a 16ms timeout,
  and ease `pointer_x` toward the raw pointer: motion events arrive coalesced
  and unevenly, so following them directly stutters.

## Behaviour worth knowing before you change it

- **A status cell is its painted width plus `CELL_PAD` each side.** Widths
  used to be picked by eye per widget, and the gaps between neighbours ranged
  from 10 to 18px. In `measure()`, return what `draw()` actually paints plus
  `CELL_PAD * 2`, and centre by painted extent: glyphs whose origin is not
  their middle (the Wi-Fi fan, the speaker) carry an offset, and stacked text
  uses `PanelItem.text_ink()` because a Pango box includes empty descent.
  Check it by measuring a `tools/cap.py` capture, not by eye.
- **Status widgets come and go at runtime.** The bar's right-click menu calls
  `Dock.set_widget_visible()`, which records the name in `hidden_widgets`
  (leaving `widgets`, and so the order, alone) and destroys just that item.
  So `destroy()` must really let go: connect to the dock's services with
  `PanelItem.listen()`, never a bare `connect`, and remove your own timers.
  A new widget also needs a `WIDGET_LABELS` entry to appear in the menu.
  Hiding dictation shuts `Talflow` down, shortcut and X connections included;
  a request still in flight finishes against `_closed` and is dropped.
- **Status dividers collapse.** `Dock._collapse_separators()` hides a `sep`
  unless a visible widget sits on both sides, because widgets can measure
  zero -- an empty system tray, a machine with no battery -- which would
  otherwise leave two dividers stacked together. Measure first, collapse,
  then place.
- **`Config.save()` keeps hand-written keys.** It writes keys that differ
  from `DEFAULTS` *plus* any key that was present in the file on load
  (`self._explicit`). Without that second half, spelling a setting out at
  its default value would be silently deleted by the next save -- and a save
  fires whenever a launcher is pinned or dragged.
- **The applications menu is sized from config, and measured, not guessed.**
  `menu_width` / `menu_height` / `menu_sidebar_width` drive it;
  `_fit_to_screen()` measures the chrome and clamps the list so the card
  cannot run off the top of the screen. It must run **after** `show_all()`:
  an unshown window reports only a minimum size, so the chrome measures as
  nonsense (this was got wrong first time). The category column is inside
  its own scroller, because 11 buttons are taller than a small list and
  would otherwise set a floor `menu_height` could not go below.
- **`margin` and `side_margin` are different axes.** The bar always spans
  the monitor; `margin` is the gap to the edge it sits on and `side_margin`
  the gap at the two ends, so only the latter changes its width. Asked for
  in that order it is easy to reduce `margin` expecting a wider bar and see
  the bar move down by a few pixels instead -- both are in the README table
  now for that reason.

- **The applications menu has two keyboard columns, without moving focus.**
  Focus must stay in the search entry (see the `grab_focus` trap above), so
  `AppMenuPopup.pane` is our own notion of which column the arrows drive,
  drawn with the `td-idle` / `td-active` style classes rather than GTK
  focus. Left/Right switch columns but only once the caret has run out of
  query text in that direction (`_caret_can_leave`), or a typed search could
  not be edited. `_move_category` sets `_syncing_category` while it toggles
  a radio button, because `_on_category` otherwise cannot tell an arrow key
  from a mouse click -- and a click should hand the arrows back to the apps.

- **GTK themes bold the selected row; we undo it.** Dracula's
  `widgets/cell-row.css` has `row:selected { font: bold; }`, so keyboard
  selection rendered bold while mouse hover -- which has no such rule --
  did not, and the two read as different things. `popup.py` sets
  `font-weight: normal` on selected row labels; the accent background is
  the whole selection cue. Check the theme before assuming our CSS is at
  fault: `grep -rn 'bold' /usr/share/themes/<name>/gtk-3.0`.

- **Dead tray items have to be found by asking.** An app is meant to drop
  its bus name or call `UnregisterStatusNotifierItem` when it destroys its
  tray icon. The Claude desktop app does neither: it destroys the object,
  keeps the connection open, and the bus then answers property reads with
  `UnknownMethod` ("Method is no longer available") and method calls with
  `Failed` ("Object destroyed"). Nothing is signalled, so the last icon we
  fetched sat in the tray for ever and did nothing when clicked.
  `TrayItem.is_alive()` / `probe()` ask the peer; a dead answer emits `gone`
  and the host drops the item. `StatusNotifierHost._reap` is the one piece
  of polling in the dock (`REAP_INTERVAL_S`), and it is async on purpose --
  a synchronous sweep would stall the bar for the call timeout whenever a
  tray application hung. Distinguish carefully: a timeout means busy, not
  dead, and plenty of items (nm-applet) legitimately implement no
  `Activate`.

- **Joining Wi-Fi needs no secret agent, and a failed join must clean up
  after itself.** nm-applet is NetworkManager's secret agent -- it is what
  used to prompt for passphrases -- and this machine masks it, because
  taldock draws its own Wi-Fi icon. We do not reimplement it. Saved profiles
  here report `psk-flags: 0`, meaning NM stores the passphrase itself, so
  `connect_new()` passes the passphrase straight into
  `AddAndActivateConnection` and NM saves it; that is what
  `nmcli device wifi connect <ssid> password <pw>` does too. The consequence
  to respect: a *wrong* passphrase is saved just as silently. Every later
  attempt would then find that profile through `saved_connection_for()`,
  reuse the bad passphrase and fail identically, with nothing left to ask
  again -- the network becomes permanently unjoinable from the dock. So
  `_ConnectAttempt.finish()` deletes the profile it created on any failure.
  Note also that NM answers `AddAndActivateConnection` when it *accepts* the
  request, not when the network is up: the verdict comes from watching the
  ActiveConnection's `State`, with a timeout, and never from the call
  returning. WPA2/WPA3 transitional APs advertise both PSK and SAE and must
  be joined as `sae`, or the join fails on a WPA3-only AP.

- **The VPN shield means "NetworkManager has it up", not "the tunnel works".**
  A WireGuard interface is `activated` whether or not the peer is reachable,
  and the last-handshake time that would settle it needs root. So the UI says
  "On", never "Connected"; do not strengthen the wording without a real
  check. WireGuard is connection type `wireguard`, every plugin is `vpn`, and
  both are switched with `ActivateConnection(profile, "/", "/")`. A tunnel
  made outside NM (Tailscale, a vendor's client) does not show. `VpnMonitor`
  is async throughout, unlike `NetworkMonitor`, to stay off the startup path.
  Test switching with a throwaway profile, not the user's real VPN:
  `nmcli con add save no type wireguard ... autoconnect no` with no peer
  touches no routes. Existing configs list `widgets` explicitly, so a new
  default widget has to be added to them by hand.

- **A mute displays as zero, in both places, and is not stored anywhere.**
  The mixer's percentage and slider, and the level bar that flashes under
  the tray icon, all show 0 while muted and the previous level again as soon
  as it is lifted. Nothing remembers that level: PulseAudio keeps it behind
  the mute, so the display is just `0.0 if muted else pulse.volume` in both
  `AudioItem.draw()` and the popup's `shown_volume()`. Do not "fix" either
  one back to the raw level -- showing 54% beside a slider that cannot be
  heard is two answers to the same question. The muted speaker also takes
  `warn` rather than `fg_dim`: muting is the answer to "why is there no
  sound", so it should not recede exactly when it is being looked for. An
  unavailable sound server still dims, because that one really is disabled.

- **The live-microphone dot is a separate mark, on purpose.** Output mute
  and microphone state are independent -- the speakers can be muted while
  the microphone is open -- so one glyph colour cannot say both. The speaker
  keeps saying *output*, and `_mic_pip()` adds a green dot for the input. It
  is placed clear of the speaker's arcs, which reach `cy±6.2s` at their
  widest, and of the mute cross, which stops at `cy-3.2s`; the ring of bar
  colour behind it is what keeps it legible where the two nearly touch.
  `pulse.mic_live` deliberately checks `mic_index` as well as `mic_mute`,
  because `mic_mute` starts False -- a machine with no input at all would
  otherwise claim a live microphone for ever. And note `_on_source` now
  emits `changed`: it did not, so the bar repainted on a microphone change
  only by luck, when the sink list that follows a refresh happened to emit
  first, and then with the old state still in hand.

- **Dictation is hold-to-talk, which is why it cannot use xfconf.** Every
  other shortcut in this project goes through
  `/commands/custom/<accel>`, but that mechanism runs a command on key
  *press* and says nothing whatsoever about release, so it cannot express
  "while held". `hotkey.py` grabs the combination from the X server instead.
  This does **not** contradict the Super-key note below: the danger there is
  grabbing a bare modifier, whose active grab lasts as long as the key is
  down. Grabbing a normal key with a modifier mask activates only for that
  one chord. Two details are load-bearing:
  `XkbSetDetectableAutoRepeat` (per-client, so it does not affect GDK) turns
  a held key into repeated KeyPress with **no** interleaved KeyRelease and
  exactly one real release at the end -- measured here as 48 presses and 1
  release for a 700ms hold, and without it a hold is indistinguishable from
  a burst of taps. And the combination has to be grabbed once for every
  state the lock modifiers can be in, or it silently stops working with Num
  Lock on.

- **Dictation starts recording on the modifiers, not on the shortcut's key.**
  PipeWire takes ~130ms from spawn to a capture stream actually delivering
  audio (measured: 131ms median through the dock, 123ms for a bare
  `pw-record`, so almost none of it is ours; ~75ms of that is the capture
  device resuming, since WirePlumber suspends it after about 5s idle). That
  is enough to clip the first syllable. `hotkey.py` therefore watches the
  modifier state and emits `armed` as soon as the chord's modifiers are all
  down; a hand-typed chord puts its last key 80-200ms later, which covers the
  gap, and the pre-roll audio is kept rather than trimmed -- a fraction of a
  second of room tone in front of the first word costs nothing.
  **Use XKB, not XInput2, to watch this.** XI2 raw key events would hand the
  dock every keycode typed anywhere on the desktop; `XkbSelectEventDetails`
  limited to `XkbModifierStateMask` reports the modifier mask and nothing
  else, which is exactly the question being asked. A pre-armed recorder is
  killed and its file discarded after `PREARM_MAX_MS`, so holding those
  modifiers for another shortcut entirely (Ctrl+Alt+Left switches workspace
  here) cannot leave the microphone open.

- **A muted microphone is refused, not recorded.** Holding the shortcut with
  the input muted would capture silence, pay for a request and come back
  "nothing heard" -- which is indistinguishable from the model mishearing.
  `Talflow.mic_muted` is deliberately `pulse.available and pulse.mic_mute`
  rather than `not pulse.mic_live`: the latter is also false when there is no
  sound server at all, and refusing then would be wrong, because `pw-record`
  talks to PipeWire directly and may work fine. The icon carries a struck
  through amber microphone whenever the condition holds, so it is visible
  before the key is pressed rather than only after nothing happens.

- **A transcript is typed, never pasted, and never into the wrong window.**
  Alacritty 0.16 binds paste to Ctrl+Shift+V and leaves Ctrl+V unbound, so a
  synthesised Ctrl+V arrives at the pty as the raw byte 0x16 -- readline's
  `quoted-insert` -- and pastes nothing while leaving the shell waiting to
  insert the next keystroke literally; xfce4-terminal is the same. Typing the
  characters needs no agreement with the target and leaves the clipboard
  alone. The second half matters just as much: synthetic keystrokes go
  wherever focus is *now*, so `talflow` records `_NET_ACTIVE_WINDOW` when
  recording starts and refuses to type if it has changed, putting the text on
  the clipboard instead. This project has already leaked XTest keystrokes
  into an unintended window twice while testing. Typing also waits for
  Ctrl/Super to actually be released, or the first characters would fire
  shortcuts in the target instead of entering text.

- **The transcription model was chosen by measurement, and the measurement
  is worth repeating, not trusting.** On the whisper.cpp JFK clip all
  fourteen working models scored 0.0% WER; on 77 seconds of real dictation
  they spread from 6.6% to 19.3%. Two traps in reading those numbers. First,
  much of the absolute WER is not model error at all: `pipewire` ->
  "pipe wire", `keycode` -> "key code", `autorepeat` -> "auto repeat" are the
  reference's compound spellings, and the speaker's own slips ("cannot" read
  as "could not") hit every model alike -- which is why CER, at roughly half
  the WER, is the better guide, and why the per-error listing matters more
  than either. Second, the latency column is a function of clip length:
  measured on 77s, `openai/gpt-transcribe` looked hopeless at 6.68s, but on
  an 8s clip -- an actual dictation -- every shortlisted model lands within
  about a second of the others, so latency stopped being a reason to choose
  anything. `microsoft/mai-transcribe-2` replaced parakeet because it made 11
  differing regions against parakeet's 15, and parakeet's extra four were
  meaning-changing mishearings (`state` -> "site", `input` -> "import",
  `whether` -> "where the") rather than spacing. It is one take by one
  speaker: re-run `tools/talflow_models.py` before believing it elsewhere.
  ElevenLabs Scribe v2 has since been measured too, and is competitive rather
  than clearly better: 6.6% WER (best equal) but 4.7% CER (worse than
  mai-transcribe-2's 4.0%), ~1.0s on an 8s clip, clean on silence, $0.22/hr
  against mai's $0.101. Its response carries no cost field, so the benchmark
  shows $0.000 for it -- read the price off the pricing page, not the tool.

- **`no_verbatim` cannot be scored by the benchmark, and it is a trap to
  try.** The option strips filler words and false starts, which only exist in
  spontaneous speech; `tools/dictation-sample.txt` is a written passage read
  aloud, so there is almost nothing for it to remove and no credit for
  removing it. Measured anyway it looked *worse* (7.8% vs 6.6% WER), but that
  was two unrelated mishearings, not the cleaning. Judge it by reading the
  output of an unscripted recording, where there is no ground truth to score
  against.

- **mai-transcribe-2's clean-up goes through an undocumented OpenRouter
  passthrough, and must be gated per model.** OpenRouter's transcription
  schema has no clean-up field, but it forwards `provider.options.azure` to
  Azure, where `enhancedMode.modelOptions.transcribeStyle` is `verbatim`
  (default) or `clean`. Proof it arrives: a bogus value comes back as Azure's
  own 400 ("must be the string 'verbatim' or 'clean'"); the flat
  `options.azure.transcribeStyle` spelling is silently dropped, as is any
  unknown top-level field -- so "no error" proves nothing, test with an
  invalid value. mai-transcribe-1.5 *rejects* `clean` with a 400, which is why
  `PROVIDERS[...]["clean_fields"]` is keyed by model id and a fallback model
  never inherits it. In multipart, the `provider` object travels as a JSON
  string, which OpenRouter parses. On the one real dictation tried, clean
  and verbatim gave identical text (mai-2 already omits a leading "uh" that
  1.5 transcribes) -- the effect has not yet been seen on filler-heavy speech.

- **The dock's stdout was `/dev/null`, so talflow's errors went nowhere.**
  xfce4-session starts clients with stdout discarded and only stderr on
  `~/.xsession-errors`. Two 429s were lost that way, bodies and all.
  `__main__._keep_stdout()` now points a discarded stdout at stderr, and
  talflow logs through `logging` to `~/.local/state/taldock/talflow.log`
  (warnings also to stderr). Look there first for any dictation failure.

- **mai-transcribe-2 has a single upstream on OpenRouter (Azure), so a busy
  Azure comes straight back as 429** -- there is nothing for OpenRouter to
  route around. Its reported uptime stayed 100% throughout, so do not read
  the endpoints page as evidence against a rate limit. The worker retries a
  busy answer (`retries`, honouring `Retry-After` up to 4s), then tries
  `fallback_model` (parakeet, served only by Together -- a different
  single upstream, not a redundant one). `transcribe()`
  itself stays a single attempt on purpose: `tools/talflow_models.py`
  benchmarks through it, and a hidden retry would be reported as latency.
  Only HTTP busy answers fall back -- a 401 or 400 would fail the same way on
  any model, and a network failure reaches the same host. The last
  `keep_recordings` WAVs are kept in `$XDG_RUNTIME_DIR/taldock/recordings/`,
  named by outcome, for replaying through the benchmark tool.

- **talflow keeps its own config file because it holds an API key.**
  `~/.config/taldock/talflow.json`, written 0600. `config.json` is the file a
  user would paste into a bug report about the bar's appearance, and
  `Config.save()` rewrites it whenever a launcher is pinned. The key falls
  back to `$TALFLOW_OPENROUTER_KEY` only while the file's `api_key` is empty.
  The popup has a "Reload settings" button precisely so pasting the key in
  does not mean restarting the dock.

- **The CPU/memory colour ramp is configurable.** `Theme.load_ramp` is green
  below `load_warn_at`, blends to amber by `load_crit_at`, then to red at
  100%; the gauge glow starts at `load_crit_at` so colour and halo cannot
  drift apart. Defaults are 0.40 and 0.70, verified under real load: 26%
  green, 51% yellow-green, 76% amber, 100% red. They were originally
  0.60/0.85, which made everything below 60% look identical -- a normally
  busy desktop never left green. Widen them again only if the gauges feel
  alarmist.

- **The dock slides off-screen under a fullscreen window; it does not
  unmap, and it does not lean on the window manager's stacking.** It was a
  `DOCK` with `keep_above`, and xfwm4 kept it over fullscreen video
  (`tools/fullscreen_check.py` measured 14% of the bar strip covered before
  the change). `FullscreenWatch` asks whether the *topmost window overlapping
  the bar* is fullscreen -- not whether the *active* one is -- so focusing a
  second monitor does not bring the bar back over a video, and a dialog or
  notification raised over the video (which does not touch the bar) does not
  either. A borderless window exactly the monitor's size counts too, for
  players and games that skip the EWMH state. Hiding moves the window, using
  the autohide slide (`_hide_px`, now in pixels), rather than unmapping it:
  unmapping drops the strut, so a maximised browser leaving fullscreen
  would lay out at full height and then again once the bar returned. The
  strut stays set throughout (checked via `_NET_WORKAREA`). Popups anchor to
  `bar_rect_root(resting=True)`, so Super still opens the menu in its usual
  place over the video.

## Things that look wrong but are deliberate

- **The applications menu is built once and reused**, not rebuilt per open.
  Realising its widget tree costs ~300ms; showing an already-realised one
  costs under a millisecond, and it is on the Super key. `Popup(persistent=
  True)` hides instead of destroying, `Dock.prewarm_app_menu()` pays the cost
  at startup, and rows are filtered with `Gtk.ListBox` filter/sort funcs
  rather than being rebuilt.
  **Because of that it has to be told when applications change.** `AppDatabase`
  watches the applications directories and re-indexes, which keeps the
  launchers and window matching current, but the menu's rows are built from
  that index once -- so before `AppDatabase` grew its `changed` signal, an
  application installed while the dock was running never appeared in the
  menu until the next restart. Beware when diagnosing this: the `.desktop`
  file's *mtime* is the package's build date and can be months old; `ctime`
  (or `/var/log/dpkg.log`) is what says when it actually landed. The rebuild
  is deliberately deferred while the menu is on screen -- `populate()` throws
  every row away, which would drop a typed search mid-keystroke, and it costs
  the ~300ms that prewarming exists to keep off the Super key. Note
  `Popup.dismiss()` emits `dismissed` *before* it hides, so the rebuild goes
  through an idle to land after the hide.
- **The dictation icon is the entire user interface, so the states have to
  read apart at 17px.** There is deliberately no waveform overlay -- it was
  asked for that way. Colour carries the state; a badge is the second cue.
  Recording and error share `crit`, and are separated by the pulse (recording
  is the only animated red) and the cross. `tools/talflow_states.py` renders
  all six side by side, offline, because a running dock cannot be put into
  the failure states on demand and constructing a second `Dock` would take
  the tray away from the real one.

- **The Super key goes through xfconf, not an X grab.** `XGrabKey` on
  `Super_L` activates an active grab for as long as the key is held, so every
  `Super`+key combo would stop reaching xfwm4. XFCE already binds a bare
  Super press (that is how Whisker Menu does it); `--bind-super` just
  repoints it and saves the old value.
- **`--menu` and the volume flags must not import gi -- or argparse.** They
  are on a keypress path, and a held volume key repeats, so `main()` answers
  a bare control flag from `CONTROL_FLAGS` before importing anything beyond
  `os`/`sys`. argparse alone cost ~25ms of a ~75ms round trip on this
  machine (it pulls in `re`, `dataclasses` and `_colorize`); deferring it,
  `shutil` and `subprocess` took the whole path to ~25ms.

- **The volume keys are ours now, because nothing else claimed them.**
  `xfce4-pulseaudio-plugin` grabbed `XF86AudioRaiseVolume` and friends, and
  it is a *panel plugin* -- it went with `xfce4-panel`, and neither it nor
  `xfce4-volumed-pulse` is installed, so the keys reached no one at all.
  `--bind-media` points them at `taldock --volume-up` etc. through the same
  xfconf mechanism as the Super key, and `install.sh` does it. Test them for
  real with `tools/drive.py key:XF86AudioRaiseVolume`: the keysyms are in
  the keymap, so this exercises xfsettingsd's dispatch too, not just our
  handler.
- **Super-to-close is handled inside the popup, not by the shortcut.** While
  the menu is open it holds a seat grab, so xfwm4 never sees the key and the
  xfconf shortcut cannot fire to toggle it shut. `AppMenuPopup._on_key`
  treats Super/Meta like Escape.
- **`ayatana-indicator-application` competes for the tray.** It autostarts
  (`/etc/xdg/autostart` plus a systemd user unit), claims
  `org.kde.StatusNotifierWatcher`, and does **not** allow name replacement --
  so whichever of it and taldock starts first wins, and tray items register
  with the winner. Symptom: the tray silently stays empty while
  `busctl --user status org.kde.StatusNotifierWatcher` names something else.
  It exists to feed `xfce4-indicator-plugin`, so it is masked on this
  machine. Check the name's owner before assuming the tray code is at fault.
- **Reply to `RegisterStatusNotifierItem` before building the item's proxy.**
  Constructing it queries the caller synchronously, and the caller may still
  be blocked on that very reply.
- **Only one Dock may exist per session.** A second one unlinks and rebinds
  the control and tab sockets, silently breaking the running dock's Super
  key. Both servers probe for a live socket first, and `main()` refuses to
  start a second instance. Test tools that construct a `Dock` directly get
  `secondary = True` and no sockets -- but `secondary` covers *only* the two
  socket servers. A second `Dock` still builds a `StatusNotifierHost`, which
  owns the watcher name with `REPLACE`, so it takes the tray away from the
  running dock. Test tray code against a throwaway item on the bus instead
  of constructing a `Dock`.

## Starting up at login

The dock's own startup is ~400ms to first draw (`TALDOCK_TIMING=1` prints
marks to stderr, which xfce4-session sends to `~/.xsession-errors`;
`tools/login-timeline.sh` reads them back). Everything else about login
latency is xfce4-session's sequencing, and it is worth understanding before
touching it:

- **xfce4-session starts its clients in groups of equal `Priority`, and a
  group whose clients never register with the session manager costs ~8
  seconds** before the next group starts. Autostart entries -- where taldock
  used to live -- run only after the last group. On this machine that put
  the dock 17 seconds into the session. `tools/session-slot.sh` moves it
  into the client list instead, where it starts at +1s.
- **The priority it gets matters more than the slot.** GTK3 dropped XSMP, so
  taldock never registers and any group it has to itself adds 8 seconds to
  everything after it -- including xfdesktop, so the desktop icons appear
  late and it looks like the dock broke something. Priority 30 shares
  `Thunar --daemon`'s group, which does not register either, so the wait is
  one the session already paid. Measure with offsets *from xfce4-session's
  own start*, not wall clock: two logins do not begin at the same second.
- **A failed spawn costs nothing.** The `xfce4-panel` entry left behind in
  the failsafe client list after the package was removed logs a warning in
  `~/.xsession-errors` and looks like the culprit, but a group with nothing
  running in it advances immediately.
- The autostart entry stays installed as a fallback. Both fire; the second
  one exits at `is_live()`, which its timing marks show ending at preflight.

## Verifying changes

There is no test suite; this is a GUI that must be looked at. The workflow
that works:

- `tools/drive.py` — XTest pointer/keyboard driver (`move:x,y`, `click:1`,
  `key:Escape`, `type:hello`). Keys are keysym names, so
  `key:XF86AudioRaiseVolume` fires a media key exactly as the hardware does.
- `tools/type_selftest.py` — round-trips `xtype.py` through a window it
  creates itself, so it cannot leak keystrokes into the user's session. Six
  cases including characters outside the layout.
- `tools/talflow_selftest.py` — the whole dictation pipeline: a real XTest
  hold of the shortcut (Ctrl+Alt+Space by default), a real recording, a real
  transcription round trip,
  and both delivery paths (typed / parked on the clipboard). It needs the
  dock's own talflow widget stopped, because only one X client can hold a
  given passive grab -- the second gets BadAccess, which the grabber reports
  rather than swallowing.
- `tools/talflow_models.py` — records a sample and races every transcription
  model on OpenRouter, scoring word error rate, latency and actual cost.
  **Do not benchmark with a clean, famous clip.** The whisper.cpp JFK sample
  scores 0.0% WER on all fourteen working models, so it separates nothing but
  latency; `tools/dictation-sample.txt` exists because a useful comparison
  needs this machine's microphone, this user's voice and the vocabulary
  actually dictated (product names, `xfconf`, tool names).
  **Test near-silence too, and weight it heavily.** A fumbled press records
  room tone, and on 4.9s of RMS-0 silence the models diverge completely:
  parakeet, both whispers, gpt-transcribe, gpt-4o-mini-transcribe, nova-3,
  voxtral-mini, chirp-3 and mai-transcribe-2 all correctly returned an empty
  string, while gpt-4o-transcribe produced Mandarin, voxtral-small invented a
  paragraph about films, qwen3-asr-flash offered "I think it's a good idea."
  and fish-audio emitted "no," roughly four hundred times. A model that
  hallucinates on silence will type that into whatever you were focused on.
- `tools/fullscreen_check.py` — fullscreens a magenta window of its own and
  samples the bar's strip: 100% magenta while fullscreen, back to the
  baseline afterwards. Run against the live dock.
- `tools/cap.py` — screen capture via `Gdk.pixbuf_get_from_window`. **Use
  this, not `xfce4-screenshooter`**: the screenshooter perturbs the pointer,
  so hover and magnification collapse before the frame is taken.
- Both used to be rewritten into the scratchpad each session, which is wiped
  between them; they live in `tools/` so they stop being rewritten.
- **Capture the applications menu from about y=460.** It is roughly 505px
  tall and opens upward from the bar, so a capture starting lower silently
  crops the top of the result list -- including the selected first row. That
  cost a false bug report ("typing a search selects nothing until you press
  Down"): the highlight was there, just above the crop.
- The screen blanks while unattended; `xfce4-screensaver-command --deactivate`
  brings it back (it blanks rather than locks on this machine).
- `pkill -f taldock` from a shell **kills the shell too**, because `-f`
  matches the shell's own command line. Loop over `pgrep -x python3` and
  check `/proc/$p/cmdline` instead.

Run a throwaway config with `--config` rather than editing `~/.config/taldock`.

## Known gaps

- **XEmbed tray icons are not supported**, only StatusNotifier/Ayatana. This
  machine's tray is SNI-only (`_NET_SYSTEM_TRAY_S0` was not even owned), so it
  has not mattered. Supporting XEmbed means a second X connection in `x11.py`
  driven by a GLib fd watch, since GDK cannot deliver the ClientMessages.
- **Dictation cannot fire while one of our own popups is open.** A popup
  holds a seat grab, which outranks a passive grab, so the shortcut never
  reaches `hotkey.py`. This is the same mechanism that forces the media keys
  to be routed through `Popup._on_key`; dictating into the dock's own menu is
  unlikely enough that it has not been worth the same treatment, which would
  additionally need key *release* delivered to the popup.
- **Fullscreen hiding assumes nothing lies beyond the bar's edge.** It
  slides the window past the monitor's bottom (or top) edge; with a second
  monitor stacked directly below, that would put it on that monitor.
- **Wayland is unsupported** and would need a full rewrite (layer-shell).
- Multi-monitor is implemented (`monitor` config key, `monitors-changed`
  handling) but has only been exercised on a single 1920×1080 display.
