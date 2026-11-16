"""GTK4 prompt window. Lives in the daemon (GTK main thread) so it opens instantly.

Styled after the user's Rofi/Waybar theme: centered, Rofi's width (35%), translucent black, 7px radius, JetBrainsMono Nerd Font. Override anything
with ~/.config/sotoo/style.css.

Keys: Enter = continue, Tab = next field, Ctrl+Enter = skip (proceed without an
intention), Esc = cancel. Shows only what is being opened -- never past intentions.
"""

from __future__ import annotations

import asyncio
import logging

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import paths  # noqa: E402
from .broker import PromptRequest, PromptResult  # noqa: E402
from .protocol import parse_budget  # noqa: E402

log = logging.getLogger(__name__)

try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402
except (ValueError, ImportError):
    LayerShell = None

# Same width as the Rofi window (35%), but centered on screen.
WIDTH_FRACTION = 0.35
MIN_WIDTH = 420

# Nerd Font glyphs (rofi's prompt uses U+F002 search)
ICON_INTENT = ""  # pencil
ICON_BUDGET = ""  # clock
ICON_TARGET = ""  # external link
ICON_ERROR = ""  # warning

CSS = """
window.sotoo {
  background: transparent;
  font-family: "JetBrainsMono Nerd Font Propo";
  font-size: 11pt;
  color: #e8eaed;
}
.sotoo-card {
  background-color: rgba(0, 0, 0, 0.64);
  border-radius: 7px;
}

/* rofi inputbar: flat, padded, glyph + entry */
.sotoo-inputbar { padding: 15px 25px; }
.sotoo-icon { min-width: 1.4em; opacity: 0.9; }

entry.sotoo-entry {
  background: transparent;
  border: none;
  box-shadow: none;
  outline: none;
  min-height: 0;
  padding: 0;
  color: #e8eaed;
  caret-color: #e8eaed;
}
entry.sotoo-entry > text > placeholder { color: rgba(232, 234, 237, 0.45); }
entry.sotoo-entry > text > selection { background-color: rgba(200, 200, 200, 0.2); }

/* waybar module pill */
.sotoo-pill {
  background-color: rgba(200, 200, 200, 0.2);
  border-radius: 7px;
  padding: 2px 9px;
  font-size: 10pt;
}

/* rofi listview / elements */
.sotoo-list { padding: 0 10px 4px 10px; }
.sotoo-row {
  padding: 10px;
  margin: 0 5px 5px 5px;
  border-radius: 7px;
}
.sotoo-row:focus-within { background-color: rgba(200, 200, 200, 0.2); }
.sotoo-error { color: #eb4d4b; }

/* footer: hints + waybar-style buttons */
.sotoo-footer { padding: 0 15px 12px 25px; }
.sotoo-hint { color: rgba(232, 234, 237, 0.45); font-size: 9pt; }
button.sotoo-btn {
  background: transparent;
  border: none;
  border-radius: 7px;
  box-shadow: inset 0 -1px transparent;
  padding: 4px 10px;
  min-height: 0;
  color: #e8eaed;
  font-size: 10pt;
}
button.sotoo-btn:hover,
button.sotoo-btn:focus-visible {
  background: rgba(150, 150, 150, 0.1);
  box-shadow: inset 0 -1px #e8eaed;
}
button.sotoo-btn.sotoo-primary { background-color: rgba(200, 200, 200, 0.2); }
button.sotoo-btn.sotoo-primary:hover { background-color: #e8eaed; color: #323d49; }
"""

_SOURCE_LABEL = {"rofi": "", "firefox": "firefox · "}


def layer_shell_usable() -> bool:
    return LayerShell is not None and LayerShell.is_supported()


def _prompt_width() -> int:
    try:
        monitors = Gdk.Display.get_default().get_monitors()
        widths = [monitors.get_item(i).get_geometry().width for i in range(monitors.get_n_items())]
        if widths:
            return max(MIN_WIDTH, int(min(widths) * WIDTH_FRACTION))
    except Exception:  # pragma: no cover - display quirks
        log.debug("could not read monitor geometry", exc_info=True)
    return 560


def _icon(glyph: str) -> Gtk.Label:
    label = Gtk.Label(label=glyph, xalign=0)
    label.add_css_class("sotoo-icon")
    return label


def _entry(placeholder: str, max_length: int) -> Gtk.Entry:
    entry = Gtk.Entry(placeholder_text=placeholder, max_length=max_length, hexpand=True, has_frame=False)
    entry.add_css_class("sotoo-entry")
    return entry


def _button(label: str, primary: bool = False) -> Gtk.Button:
    btn = Gtk.Button(label=label, focus_on_click=False)
    btn.add_css_class("sotoo-btn")
    if primary:
        btn.add_css_class("sotoo-primary")
    return btn


class PromptWindow:
    def __init__(self, app: Gtk.Application, req: PromptRequest, on_done):
        self._on_done = on_done
        self._done = False

        win = Gtk.Window(application=app, title="sotoo", resizable=False, decorated=False)
        win.add_css_class("sotoo")
        win.set_default_size(_prompt_width(), -1)
        if layer_shell_usable():
            LayerShell.init_for_window(win)
            LayerShell.set_namespace(win, "sotoo")
            LayerShell.set_layer(win, LayerShell.Layer.OVERLAY)
            LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.EXCLUSIVE)
            # no anchors -> the compositor centers it on the focused output

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("sotoo-card")

        # -- inputbar: [pencil] [What are you going to do?.........] [target pill]
        inputbar = Gtk.Box(spacing=10)
        inputbar.add_css_class("sotoo-inputbar")
        self.intention = _entry("What are you going to do?", 280)
        target = Gtk.Label(
            label=f"{ICON_TARGET}  {_SOURCE_LABEL.get(req.source, req.source + ' · ')}{req.target}",
            ellipsize=3,  # END
            max_width_chars=28,
            valign=Gtk.Align.CENTER,
        )
        target.add_css_class("sotoo-pill")
        inputbar.append(_icon(ICON_INTENT))
        inputbar.append(self.intention)
        inputbar.append(target)
        card.append(inputbar)

        # -- list rows (rofi elements)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        rows.add_css_class("sotoo-list")
        budget_row = Gtk.Box(spacing=10)
        budget_row.add_css_class("sotoo-row")
        self.budget = _entry("Time budget (optional) · 20m, 1h", 16)
        budget_row.append(_icon(ICON_BUDGET))
        budget_row.append(self.budget)
        rows.append(budget_row)

        self.error_row = Gtk.Box(spacing=10, visible=False)
        self.error_row.add_css_class("sotoo-row")
        self.error_row.add_css_class("sotoo-error")
        self.error = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        self.error_row.append(_icon(ICON_ERROR))
        self.error_row.append(self.error)
        rows.append(self.error_row)
        card.append(rows)

        # -- footer: hints left, buttons right
        footer = Gtk.Box(spacing=6)
        footer.add_css_class("sotoo-footer")
        hint = Gtk.Label(label="↵ continue · ⇥ budget · ctrl+↵ skip · esc cancel", xalign=0, hexpand=True)
        hint.add_css_class("sotoo-hint")
        footer.append(hint)
        cancel, skip, cont = _button("cancel"), _button("skip"), _button("continue", primary=True)
        cancel.connect("clicked", lambda *_: self.finish(PromptResult("cancel", reason="user")))
        skip.connect("clicked", lambda *_: self.finish(PromptResult("proceed", reason="skipped")))
        cont.connect("clicked", lambda *_: self._submit())
        for b in (cancel, skip, cont):
            footer.append(b)
        card.append(footer)

        self.intention.connect("activate", lambda *_: self._submit())
        self.budget.connect("activate", lambda *_: self._submit())
        for entry in (self.intention, self.budget):
            entry.connect("changed", lambda *_: self.error_row.set_visible(False))

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)  # before entries eat Ctrl+Enter
        keys.connect("key-pressed", self._on_key)
        win.add_controller(keys)
        win.connect("close-request", self._on_close_request)

        win.set_child(card)
        self.window = win
        win.present()
        self.intention.grab_focus()

    def _on_key(self, _ctrl, keyval, _code, state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.finish(PromptResult("cancel", reason="user"))
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            self.finish(PromptResult("proceed", reason="skipped"))
            return True
        return False

    def _on_close_request(self, *_):
        if not self._done:
            self.finish(PromptResult("cancel", reason="closed"))
        return False

    def _show_error(self, msg: str, entry: Gtk.Entry) -> None:
        self.error.set_label(msg)
        self.error_row.set_visible(True)
        entry.grab_focus()

    def _submit(self) -> None:
        intention = self.intention.get_text().strip()
        if not intention:
            self._show_error("Say what you're opening this for, or ctrl+↵ to skip.", self.intention)
            return
        try:
            budget = parse_budget(self.budget.get_text())
        except ValueError as exc:
            self._show_error(str(exc), self.budget)
            return
        self.finish(PromptResult("proceed", intention=intention, budget_minutes=budget))

    def finish(self, result: PromptResult) -> None:
        if self._done:
            return
        self._done = True
        self.window.destroy()
        self._on_done(result)


def _quiet() -> None:
    """No error bell: GTK beeps (system bell sound) on keys an entry rejects."""
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-error-bell", False)


def _load_css() -> None:
    _quiet()
    display = Gdk.Display.get_default()
    base = Gtk.CssProvider()
    base.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(display, base, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    user_css = paths.config_path().parent / "style.css"
    if user_css.exists():
        user = Gtk.CssProvider()
        user.load_from_path(str(user_css))
        Gtk.StyleContext.add_provider_for_display(display, user, Gtk.STYLE_PROVIDER_PRIORITY_USER)


class GtkPrompter:
    """Prompter implementation bridging the asyncio thread and the GTK main thread."""

    def __init__(self, app: Gtk.Application):
        self.app = app
        self._current: PromptWindow | None = None
        _load_css()

    async def ask(self, request: PromptRequest) -> PromptResult:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[PromptResult] = loop.create_future()

        def resolve(result: PromptResult) -> None:  # GTK thread
            self._current = None
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(result))

        def show() -> bool:  # GTK thread
            try:
                self._current = PromptWindow(self.app, request, resolve)
            except Exception as exc:
                log.exception("could not show prompt")
                loop.call_soon_threadsafe(lambda: fut.done() or fut.set_exception(exc))
            return GLib.SOURCE_REMOVE

        GLib.idle_add(show)
        try:
            return await fut
        except asyncio.CancelledError:
            self.dismiss(PromptResult("cancel", reason="aborted"))
            raise

    def dismiss(self, result: PromptResult) -> None:
        def close() -> bool:
            if self._current is not None:
                self._current.finish(result)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(close)
