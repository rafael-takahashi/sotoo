"""`sotoo menu`: Rofi's app list, asking before an app on the list opens.

Rofi 2.1's drun launches through GLib and no longer uses -run-command, so sotoo shows
the list itself (`rofi -dmenu`) and launches the chosen entry through GLib the same way.
"""

from __future__ import annotations

import re
import subprocess
import sys
from typing import Callable

from . import client
from .settings import App, desktop_entries

_CONTROL = re.compile(r"[\x00-\x1f]")


def _clean(text: str) -> str:
    return _CONTROL.sub(" ", text)


def rofi_rows(apps: list[App]) -> str:
    return "".join(f"{_clean(a.name)}\0icon\x1f{_clean(a.icon)}\x1fmeta\x1f{_clean(a.search)}\n" for a in apps)


def drun_label(dump_config: str) -> str:
    """The prompt drun shows (`display-drun`), from `rofi -dump-config` output."""
    m = re.search(r'^\s*display-drun:\s*"([^"]*)";', dump_config, re.MULTILINE)
    return m.group(1) if m else "drun"


def _rofi_label() -> str:
    try:
        out = subprocess.run(["rofi", "-dump-config"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    return drun_label(out)


def choose_with_rofi(rows: str, label: str, *, run=subprocess.run) -> int | None:
    result = run(
        ["rofi", "-dmenu", "-i", "-no-custom", "-format", "i", "-p", label],
        input=rows,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    try:
        index = int(result.stdout.strip())
    except ValueError:
        return None
    return index if index >= 0 else None


def open_with_gio(path: str) -> int:
    import gi

    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix as DesktopInfo
    except (ValueError, ImportError):
        from gi.repository import Gio as DesktopInfo
    from gi.repository import Gio, GLib

    try:
        DesktopInfo.DesktopAppInfo.new_from_filename(path).launch([], Gio.AppLaunchContext())
    except (GLib.Error, TypeError) as exc:
        print(f"sotoo menu: cannot open {path}: {exc}", file=sys.stderr)
        return 127
    return 0


def run(
    apps: list[App],
    *,
    choose: Callable[[str], int | None] | None = None,
    ask: Callable[..., dict] = client.ask_intent,
    open_app: Callable[[str], int] = open_with_gio,
    stderr=sys.stderr,
) -> int:
    if choose is None:
        label = _rofi_label()
        choose = lambda rows: choose_with_rofi(rows, label)  # noqa: E731
    index = choose(rofi_rows(apps))
    if index is None or index >= len(apps):
        return 0
    app = apps[index]
    try:
        decision = ask("rofi", app.target).get("decision")
    except client.Unavailable as exc:
        print(f"sotoo: daemon unavailable ({exc}); launching anyway", file=stderr)
        decision = "proceed"
    if decision == "cancel":
        return 0
    return open_app(app.path)


def main() -> int:
    return run(desktop_entries())
