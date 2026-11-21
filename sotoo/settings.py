"""Settings logic without GTK: which apps are installed, and what each switch changes.

The window (`settings_gtk.py`) only wires these to widgets.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .launcher import target_name

_FIELD_CODE = re.compile(r"^%[fFuUdDnNickvm]$")


@dataclass(frozen=True)
class App:
    name: str
    target: str  # the executable name sotoo sees when Rofi launches it
    icon: str = ""
    path: str = ""
    search: str = ""  # what else drun matches on: generic name, keywords, categories, exec
    desktop_id: str = ""


def data_dirs() -> list[Path]:
    """XDG data dirs in precedence order (user first), plus Flatpak exports."""
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    system = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [home, *system.split(":")]
    for extra in (str(Path(home) / "flatpak" / "exports" / "share"), "/var/lib/flatpak/exports/share"):
        if extra not in dirs:
            dirs.append(extra)
    return [Path(d) for d in dirs if d]


def _exec_argv(exec_line: str) -> list[str] | None:
    try:
        argv = shlex.split(exec_line)
    except ValueError:
        return None
    argv = [a.replace("%%", "%") for a in argv if not _FIELD_CODE.match(a)]
    return argv or None


def _read_entry(path: Path) -> dict | None:
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # keys are case-sensitive; keep Name apart from Name[pt_BR]
    try:
        parser.read_string(path.read_text(errors="replace"))
    except (OSError, configparser.Error):
        return None
    if not parser.has_section("Desktop Entry"):
        return None
    return dict(parser.items("Desktop Entry"))


def _shown_here(entry: dict) -> bool:
    desktops = set(filter(None, os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")))
    only = set(filter(None, entry.get("OnlyShowIn", "").split(";")))
    if only and not only & desktops:
        return False
    return not set(filter(None, entry.get("NotShowIn", "").split(";"))) & desktops


def _try_exec_ok(entry: dict) -> bool:
    try_exec = entry.get("TryExec")
    if not try_exec:
        return True
    if try_exec.startswith("/"):
        return os.access(try_exec, os.X_OK)
    return shutil.which(try_exec) is not None


def _search_terms(entry: dict, argv: list[str]) -> str:
    words = [entry.get("GenericName", "")]
    words += entry.get("Keywords", "").split(";") + entry.get("Categories", "").split(";")
    words.append(os.path.basename(argv[0]))
    return " ".join(w for w in words if w)


def desktop_entries(dirs: list[Path] | None = None) -> list[App]:
    """Every entry Rofi's drun would list, sorted by name."""
    seen_ids: set[str] = set()
    apps: list[App] = []
    for base in dirs if dirs is not None else data_dirs():
        root = Path(base) / "applications"
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.desktop")):
            desktop_id = str(path.relative_to(root)).replace(os.sep, "-")
            if desktop_id in seen_ids:
                continue  # an earlier (user) dir already decided this entry
            seen_ids.add(desktop_id)
            entry = _read_entry(path)
            if not entry or entry.get("Type", "Application") != "Application":
                continue
            if entry.get("NoDisplay") == "true" or entry.get("Hidden") == "true":
                continue
            if not _shown_here(entry) or not _try_exec_ok(entry):
                continue
            argv = _exec_argv(entry.get("Exec", ""))
            if not argv:
                continue
            target = target_name(argv)
            if target:
                apps.append(
                    App(
                        entry.get("Name") or target,
                        target,
                        entry.get("Icon", ""),
                        str(path),
                        _search_terms(entry, argv),
                        desktop_id,
                    )
                )
    return sorted(apps, key=lambda a: a.name.casefold())


def desktop_apps(dirs: list[Path] | None = None) -> list[App]:
    """One entry per program (the first by name), sorted by name."""
    by_target: dict[str, App] = {}
    for app in desktop_entries(dirs):
        by_target.setdefault(app.target, app)
    return list(by_target.values())


def app_asks(cfg: Config, target: str) -> bool:
    if cfg.launch_mode == "list":
        return target in cfg.distracting_targets
    return target not in cfg.exempt_targets


def _set_member(items: list[str], value: str, present: bool) -> None:
    if present and value not in items:
        items.append(value)
    elif not present and value in items:
        items.remove(value)


def set_app_asks(cfg: Config, target: str, asks: bool) -> None:
    if cfg.launch_mode == "list":
        _set_member(cfg.distracting_targets, target, asks)
    else:
        _set_member(cfg.exempt_targets, target, not asks)


def site_list(cfg: Config) -> list[str]:
    """The list the Websites tab edits: sites that ask ("list") or never ask ("all")."""
    return cfg.distracting_sites if cfg.site_mode == "list" else cfg.ignored_sites


def normalize_site(entry: str) -> str:
    """Same rules as the extension's normalizeSite (logic.js)."""
    s = str(entry or "").strip().lower()
    s = re.sub(r"^[a-z]+://", "", s)
    s = re.sub(r"[/?#].*$", "", s)
    s = re.sub(r":\d+$", "", s)
    s = re.sub(r"^\*\.", "", s)
    s = re.sub(r"^www\.", "", s)
    return s.rstrip(".")


def add_site(cfg: Config, entry: str) -> str | None:
    """Add to the current list; returns the normalized site, or None if empty or present."""
    site = normalize_site(entry)
    items = site_list(cfg)
    if not site or site in items:
        return None
    items.append(site)
    return site


def remove_site(cfg: Config, site: str) -> None:
    _set_member(site_list(cfg), site, False)
