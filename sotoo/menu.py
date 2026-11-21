"""`sotoo menu`: Rofi's app list, asking before an app on the list opens.

Rofi 2.1's drun launches through GLib and no longer uses -run-command, so sotoo shows
the list itself (`rofi -dmenu`) and launches the chosen entry through GLib the same way.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import client
from .settings import App, desktop_entries

_CONTROL = re.compile(r"[\x00-\x1f]")


def _clean(text: str) -> str:
    return _CONTROL.sub(" ", text)


def rofi_rows(apps: list[App]) -> str:
    return "".join(f"{_clean(a.name)}\0icon\x1f{_clean(a.icon)}\x1fmeta\x1f{_clean(a.search)}\n" for a in apps)


@dataclass(frozen=True)
class RofiSettings:
    label: str = "drun"
    history_path: Path | None = None  # None when Rofi's history is disabled
    max_history: int = 25


def _option(dump_config: str, name: str) -> str | None:
    m = re.search(rf"^\s*{re.escape(name)}:\s*(.*?);\s*$", dump_config, re.MULTILINE)
    return m.group(1).strip('"') if m else None


def rofi_settings(dump_config: str, cache_home: Path) -> RofiSettings:
    """drun's label and history file, from `rofi -dump-config` output (commented = default)."""
    label = _option(dump_config, "display-drun") or "drun"
    max_size = _option(dump_config, "max-history-size")
    if _option(dump_config, "disable-history") == "true":
        return RofiSettings(label, None)
    cache_dir = Path(_option(dump_config, "cache-dir") or cache_home)
    return RofiSettings(label, cache_dir / "rofi3.druncache", int(max_size) if max_size and max_size.isdigit() else 25)


def _rofi_settings() -> RofiSettings:
    try:
        out = subprocess.run(["rofi", "-dump-config"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return rofi_settings(out, cache_home)


def read_history(path: Path | None) -> dict[str, int]:
    """Rofi's drun launch counts: one `<count> <desktop id>` line per app."""
    counts: dict[str, int] = {}
    try:
        lines = path.read_text().splitlines() if path else []
    except OSError:
        return counts
    for line in lines:
        count, _, desktop_id = line.partition(" ")
        if count.isdigit() and desktop_id:
            counts[desktop_id] = int(count)
    return counts


def by_history(apps: list[App], counts: dict[str, int]) -> list[App]:
    return sorted(apps, key=lambda a: -counts.get(a.desktop_id, 0))


def record_launch(path: Path, desktop_id: str, max_size: int) -> None:
    """Count one launch the way drun does: sorted by count, capped at max_size."""
    counts = read_history(path)
    counts[desktop_id] = counts.get(desktop_id, 0) + 1
    # On a tie the app just launched goes first, so it isn't the one the cap drops.
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0] != desktop_id))[:max_size]
    tmp = path.with_name(path.name + ".sotoo-tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text("".join(f"{n} {d}\n" for d, n in ranked))
        os.replace(tmp, path)
    except OSError:
        pass  # the ordering is a convenience; the app opens regardless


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
    choose: Callable[[str], int | None],
    ask: Callable[..., dict] = client.ask_intent,
    open_app: Callable[[str], int] = open_with_gio,
    record: Callable[[str], None] = lambda desktop_id: None,
    stderr=sys.stderr,
) -> int:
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
    code = open_app(app.path)
    if code == 0:
        record(app.desktop_id)
    return code


def main() -> int:
    rofi = _rofi_settings()
    path = rofi.history_path
    return run(
        by_history(desktop_entries(), read_history(path)),
        choose=lambda rows: choose_with_rofi(rows, rofi.label),
        record=(lambda d: record_launch(path, d, rofi.max_history)) if path else (lambda d: None),
    )
