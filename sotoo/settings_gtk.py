"""`sotoo settings`: a small GTK4 window for the config file.

Every change is saved to ~/.config/sotoo/config.toml right away and the daemon is asked
to reload it. Runs as its own process (not inside the daemon), so it can't break prompts.
Logic lives in settings.py; this module only builds widgets.
"""

from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import client, paths, settings  # noqa: E402
from . import config as config_mod  # noqa: E402

CSS = """
window.sotoo-settings {
  background-color: rgba(12, 12, 12, 0.96);
  font-family: "JetBrainsMono Nerd Font Propo";
  font-size: 11pt;
  color: #e8eaed;
}
.sotoo-settings stackswitcher button {
  background: transparent; border: none; box-shadow: none;
  border-radius: 7px; padding: 4px 14px; color: rgba(232, 234, 237, 0.6);
}
.sotoo-settings stackswitcher button:checked { background-color: rgba(200, 200, 200, 0.2); color: #e8eaed; }
.sotoo-settings list { background: transparent; }
.sotoo-settings list > row { background: transparent; border-radius: 7px; padding: 6px 10px; }
.sotoo-settings list > row:hover { background-color: rgba(200, 200, 200, 0.08); }
.sotoo-settings entry, .sotoo-settings spinbutton, .sotoo-settings dropdown > button {
  background-color: rgba(200, 200, 200, 0.12); border: none; box-shadow: none; outline: none;
  border-radius: 7px; color: #e8eaed; min-height: 36px;
}
.sotoo-settings entry { padding: 0 14px; }
.sotoo-settings entry > image { margin-right: 8px; opacity: 0.7; }
.sotoo-settings entry:focus-within { background-color: rgba(200, 200, 200, 0.18); }
.sotoo-settings entry > text > placeholder { color: rgba(232, 234, 237, 0.4); }
.sotoo-settings dropdown > button { padding: 0 14px; }
.sotoo-settings dropdown > button > box { border-spacing: 10px; }
.sotoo-settings popover > contents {
  background-color: rgb(24, 24, 24); border: 1px solid rgba(200, 200, 200, 0.15);
  border-radius: 7px; padding: 6px; box-shadow: none;
}
.sotoo-settings popover listview > row { padding: 8px 14px; border-radius: 7px; color: #e8eaed; }
.sotoo-settings popover listview > row:hover { background-color: rgba(200, 200, 200, 0.1); }
.sotoo-settings popover listview > row:selected { background-color: rgba(200, 200, 200, 0.2); }
.sotoo-settings button.sotoo-flat { background: transparent; border: none; box-shadow: none; padding: 2px 8px; }
.sotoo-settings button.sotoo-flat:hover { background-color: rgba(200, 200, 200, 0.15); }
.sotoo-settings button.sotoo-add {
  background-color: rgba(200, 200, 200, 0.2); border: none; box-shadow: none;
  border-radius: 7px; padding: 0 18px; min-height: 36px; color: #e8eaed;
}
.sotoo-settings button.sotoo-add:hover { background-color: rgba(200, 200, 200, 0.3); }
.sotoo-settings switch:checked { background-color: rgba(232, 234, 237, 0.75); }
.sotoo-dim { color: rgba(232, 234, 237, 0.5); font-size: 9.5pt; }
.sotoo-heading { font-weight: bold; }
.sotoo-status { color: rgba(232, 234, 237, 0.55); font-size: 9.5pt; }
.sotoo-error { color: #f28b82; }
"""

APP_MODES = [("list", "Only the apps I turn on"), ("all", "Every app, except the ones I turn off")]
SITE_MODES = [("list", "Only the sites below"), ("all", "Every site, except the ones below")]


def _label(text: str, *classes: str, xalign: float = 0.0) -> Gtk.Label:
    # One line, ellipsized: wrapping labels make GTK ask for more height than Hyprland's
    # tile gives, and the window content gets clipped.
    lbl = Gtk.Label(label=text, xalign=xalign, ellipsize=Pango.EllipsizeMode.END)
    for c in classes:
        lbl.add_css_class(c)
    return lbl


def _page() -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=12, margin_bottom=8, margin_start=16, margin_end=16)


def _mode_dropdown(choices, current: str, on_change) -> Gtk.DropDown:
    dd = Gtk.DropDown.new_from_strings([label for _, label in choices])
    dd.set_selected(next((i for i, (v, _) in enumerate(choices) if v == current), 0))
    dd.connect("notify::selected", lambda d, _p: on_change(choices[d.get_selected()][0]))
    return dd


class SettingsWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, cfg: config_mod.Config, readonly_reason: str | None, page: str = "apps"):
        super().__init__(application=app, title="Sotoo", default_width=620, default_height=700)
        self.add_css_class("sotoo-settings")
        self.cfg = cfg
        self.readonly_reason = readonly_reason
        self._loading = False

        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        stack.add_titled(self._apps_page(), "apps", "Apps")
        stack.add_titled(self._sites_page(), "websites", "Websites")
        stack.add_titled(self._general_page(), "general", "General")
        stack.set_visible_child_name(page)
        switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER, margin_top=12)

        self.status = _label("", "sotoo-status", xalign=0.5)
        self.status.set_margin_bottom(10)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in (switcher, stack, self.status):
            root.append(w)
        self.set_child(root)
        self.set_titlebar(Gtk.Box())  # no client-side title bar; Hyprland draws the frame

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        if readonly_reason:
            self._set_status(readonly_reason, error=True)

    # ---- saving ------------------------------------------------------------------
    def _save(self) -> None:
        if self._loading:
            return
        if self.readonly_reason:
            self._set_status(self.readonly_reason, error=True)
            return
        try:
            config_mod.save(self.cfg)
        except OSError as exc:
            self._set_status(f"Couldn't save: {exc}", error=True)
            return
        try:
            client.request({"op": "reload"})
            self._set_status("Saved.")
        except client.Unavailable:
            self._set_status("Saved. The daemon isn't running; it reads this when it starts.")

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status.set_text(text)
        (self.status.add_css_class if error else self.status.remove_css_class)("sotoo-error")

    def _on_key(self, _ctl, keyval, _code, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    # ---- apps ----------------------------------------------------------------------
    def _apps_page(self) -> Gtk.Widget:
        page = _page()
        row = Gtk.Box(spacing=10)
        row.append(_label("Ask when I open", "sotoo-heading"))
        row.append(_mode_dropdown(APP_MODES, self.cfg.launch_mode, self._on_app_mode))
        page.append(row)
        page.append(_label("Apps launched from Rofi. The switch means sotoo asks first.", "sotoo-dim"))

        self.app_search = Gtk.SearchEntry(placeholder_text="Search apps")
        page.append(self.app_search)
        self.app_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.app_switches: dict[str, Gtk.Switch] = {}
        self.app_rows: dict[Gtk.ListBoxRow, settings.App] = {}

        apps = settings.desktop_apps()
        known = {a.target for a in apps}
        listed = [t for t in self.cfg.distracting_targets + self.cfg.exempt_targets if t not in known]
        apps += [settings.App(t, t) for t in dict.fromkeys(listed)]  # set by hand, no desktop entry
        for app in apps:
            self.app_list.append(self._app_row(app, app.target not in known))

        query = {"q": ""}
        self.app_list.set_filter_func(
            lambda r: not query["q"] or query["q"] in (self.app_rows[r].name + " " + self.app_rows[r].target).casefold()
        )

        def on_search(entry):
            query["q"] = entry.get_text().strip().casefold()
            self.app_list.invalidate_filter()

        self.app_search.connect("search-changed", on_search)
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.set_child(self.app_list)
        page.append(scroller)
        return page

    def _app_row(self, app: settings.App, missing: bool) -> Gtk.ListBoxRow:
        box = Gtk.Box(spacing=12)
        icon = Gtk.Image(pixel_size=24)
        if app.icon.startswith("/"):
            icon.set_from_file(app.icon)
        else:
            icon.set_from_icon_name(app.icon or "application-x-executable")
        box.append(icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        text.append(_label(app.name))
        text.append(_label(app.target + ("  (not installed)" if missing else ""), "sotoo-dim"))
        box.append(text)
        sw = Gtk.Switch(valign=Gtk.Align.CENTER, active=settings.app_asks(self.cfg, app.target))
        sw.connect("notify::active", lambda s, _p: self._on_app_switch(app.target, s.get_active()))
        box.append(sw)
        self.app_switches[app.target] = sw
        row = Gtk.ListBoxRow(child=box, activatable=False)
        self.app_rows[row] = app
        return row

    def _on_app_switch(self, target: str, active: bool) -> None:
        if self._loading:
            return
        settings.set_app_asks(self.cfg, target, active)
        self._save()

    def _on_app_mode(self, mode: str) -> None:
        self.cfg.launch_mode = mode
        self._loading = True
        for target, sw in self.app_switches.items():
            sw.set_active(settings.app_asks(self.cfg, target))
        self._loading = False
        self._save()

    # ---- websites ------------------------------------------------------------------
    def _sites_page(self) -> Gtk.Widget:
        page = _page()
        row = Gtk.Box(spacing=10)
        row.append(_label("Ask when I enter", "sotoo-heading"))
        row.append(_mode_dropdown(SITE_MODES, self.cfg.site_mode, self._on_site_mode))
        page.append(row)
        self.sites_hint = _label("", "sotoo-dim")
        page.append(self.sites_hint)

        add = Gtk.Box(spacing=8)
        self.site_entry = Gtk.Entry(placeholder_text="Add a site: example.com, or paste a link", hexpand=True)
        self.site_entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, "list-add-symbolic")
        self.site_entry.connect("activate", lambda _e: self._on_add_site())
        button = Gtk.Button(label="Add")
        button.add_css_class("sotoo-add")
        button.connect("clicked", lambda _b: self._on_add_site())
        add.append(self.site_entry)
        add.append(button)
        page.append(add)

        self.site_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.set_child(self.site_list)
        page.append(scroller)
        page.append(_label("Subdomains are included. Web searches never ask.", "sotoo-dim"))
        self._fill_sites()
        return page

    def _fill_sites(self) -> None:
        self.site_list.remove_all()
        self.sites_hint.set_text(
            "These sites ask first." if self.cfg.site_mode == "list" else "Every site asks first, except these."
        )
        for site in settings.site_list(self.cfg):
            box = Gtk.Box(spacing=8)
            box.append(_label(site, xalign=0.0))
            box.get_first_child().set_hexpand(True)
            rm = Gtk.Button(label="")  # nf-fa-xmark
            rm.add_css_class("sotoo-flat")
            rm.connect("clicked", lambda _b, s=site: self._on_remove_site(s))
            box.append(rm)
            self.site_list.append(Gtk.ListBoxRow(child=box, activatable=False))

    def _on_add_site(self) -> None:
        if settings.add_site(self.cfg, self.site_entry.get_text()):
            self.site_entry.set_text("")
            self._fill_sites()
            self._save()

    def _on_remove_site(self, site: str) -> None:
        settings.remove_site(self.cfg, site)
        self._fill_sites()
        self._save()

    def _on_site_mode(self, mode: str) -> None:
        self.cfg.site_mode = mode
        self._fill_sites()
        self._save()

    # ---- general -------------------------------------------------------------------
    def _general_page(self) -> Gtk.Widget:
        page = _page()
        grid = Gtk.Grid(row_spacing=14, column_spacing=16)
        rows = [
            ("Ask on a blank new tab", "Before any site is opened (Ctrl+T).", self._switch("prompt_new_tab")),
            ("Skip prompts while sharing my screen", "Takes effect after a daemon restart.", self._switch("screenshare_detection")),
            ("Site allowance (minutes)", "How long an answered site stays allowed in that tab.", self._spin("default_site_allowance", 1, 24 * 60)),
            ("Prompt timeout (seconds)", "An unanswered prompt cancels after this.", self._spin("prompt_timeout", 10, 3600)),
        ]
        for i, (title, hint, widget) in enumerate(rows):
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            text.append(_label(title))
            text.append(_label(hint, "sotoo-dim"))
            widget.set_valign(Gtk.Align.CENTER)
            grid.attach(text, 0, i, 1, 1)
            grid.attach(widget, 1, i, 1, 1)
        page.append(grid)
        page.append(_label(f"Saved to {paths.config_path()}", "sotoo-dim"))
        return page

    def _switch(self, attr: str) -> Gtk.Switch:
        sw = Gtk.Switch(active=getattr(self.cfg, attr), halign=Gtk.Align.END)

        def changed(s, _p):
            setattr(self.cfg, attr, s.get_active())
            self._save()

        sw.connect("notify::active", changed)
        return sw

    def _spin(self, attr: str, lo: float, hi: float) -> Gtk.SpinButton:
        spin = Gtk.SpinButton.new_with_range(lo, hi, 1)
        spin.set_value(getattr(self.cfg, attr))
        spin.set_halign(Gtk.Align.END)

        def changed(s):
            setattr(self.cfg, attr, float(s.get_value()))
            self._save()

        spin.connect("value-changed", changed)
        return spin


def _load_for_editing(path: Path) -> tuple[config_mod.Config, str | None]:
    """The config, plus a reason not to overwrite it (a file we can't parse)."""
    try:
        tomllib.loads(path.read_text())
    except FileNotFoundError:
        pass
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return config_mod.Config(), f"Not saving: {path} has an error ({exc}). Fix it by hand first."
    return config_mod.load(path), None


def main(page: str = "apps") -> int:
    GLib.set_prgname("sotoo-settings")
    # One window per config file: opening it again focuses the open one (two windows
    # would overwrite each other's changes). A scratch config gets its own window.
    app_id = "dev.sotoo.Settings"
    if paths.config_path() != paths.default_config_path():
        app_id += ".c" + hashlib.sha1(str(paths.config_path()).encode()).hexdigest()[:8]
    app = Gtk.Application(application_id=app_id, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def on_activate(app_):
        win = app_.get_active_window()
        if win is None:
            settings_css = Gtk.CssProvider()
            settings_css.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), settings_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            Gtk.Settings.get_default().set_property("gtk-error-bell", False)
            cfg, reason = _load_for_editing(paths.config_path())
            win = SettingsWindow(app_, cfg, reason, page)
        win.present()

    app.connect("activate", on_activate)
    return app.run([])
