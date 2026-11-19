"""Optional TOML configuration. Missing file or keys fall back to defaults."""

from __future__ import annotations

import json
import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths


@dataclass
class Config:
    # Seconds an unanswered prompt stays open before it counts as "cancel".
    prompt_timeout: float = 300.0
    # Rofi launches (basename of the executable). "all": every launch prompts except
    # exempt_targets; "list": only distracting_targets prompt.
    launch_mode: str = "list"
    exempt_targets: list[str] = field(default_factory=list)
    distracting_targets: list[str] = field(default_factory=list)

    # Firefox
    prompt_new_tab: bool = False  # blank tabs are fine; prompt when a site is requested
    # "list": prompt when entering distracting_sites; "all": when entering any http(s)
    # site except ignored_sites (localhost etc. are always ignored; files never prompt).
    site_mode: str = "list"
    distracting_sites: list[str] = field(default_factory=list)
    ignored_sites: list[str] = field(default_factory=list)
    # Minutes a site stays allowed in a tab after answering when no budget is given.
    default_site_allowance: float = 30.0

    # Screen sharing
    screenshare_detection: bool = True
    # A Hyprland screencopy must last this long to count as sharing (ignores screenshots).
    screencast_min_seconds: float = 1.5
    # Safety net: sharing state seen only via Hyprland events expires after this.
    screencast_max_hours: float = 4.0
    pipewire_poll_seconds: float = 2.0

    def to_public(self) -> dict:
        """The subset integrations (e.g. the Firefox extension) may read."""
        return {
            "prompt_new_tab": self.prompt_new_tab,
            "site_mode": self.site_mode,
            "distracting_sites": list(self.distracting_sites),
            "ignored_sites": list(self.ignored_sites),
            "default_site_allowance": self.default_site_allowance,
        }


_SECTIONS = {
    "prompt": {"timeout_seconds": "prompt_timeout"},
    "launch": {"mode": "launch_mode", "exempt": "exempt_targets", "distracting": "distracting_targets"},
    "firefox": {
        "prompt_new_tab": "prompt_new_tab",
        "site_mode": "site_mode",
        "distracting_sites": "distracting_sites",
        "ignored_sites": "ignored_sites",
        "default_allowance_minutes": "default_site_allowance",
    },
    "screenshare": {
        "enabled": "screenshare_detection",
        "min_active_seconds": "screencast_min_seconds",
        "max_hours": "screencast_max_hours",
        "pipewire_poll_seconds": "pipewire_poll_seconds",
    },
}


_CHOICES = {"site_mode": ("list", "all"), "launch_mode": ("list", "all")}


def load(path: Path | None = None) -> Config:
    path = path or paths.config_path()
    cfg = Config()
    try:
        raw = tomllib.loads(path.read_text())
    except FileNotFoundError:
        return cfg
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"sotoo: ignoring unreadable config {path}: {exc}", file=sys.stderr)
        return cfg
    for section, keys in _SECTIONS.items():
        table = raw.get(section, {})
        if not isinstance(table, dict):
            continue
        for key, attr in keys.items():
            if key in table:
                default = getattr(cfg, attr)
                value = table[key]
                if isinstance(default, bool) and isinstance(value, bool):
                    setattr(cfg, attr, value)
                elif isinstance(default, float) and isinstance(value, (int, float)) and not isinstance(value, bool):
                    setattr(cfg, attr, float(value))
                elif isinstance(default, list) and isinstance(value, list):
                    setattr(cfg, attr, [str(v) for v in value])
                elif attr in _CHOICES and value in _CHOICES[attr]:
                    setattr(cfg, attr, value)
                else:
                    print(f"sotoo: config {section}.{key} has wrong type, ignored", file=sys.stderr)
    return cfg


# Comments written above each key by dump(); the settings window rewrites the file.
_COMMENTS = {
    "prompt_timeout": "An unanswered prompt counts as \"cancel\" after this many seconds.",
    "launch_mode": "Which Rofi launches ask? \"list\": only the distracting apps; \"all\": every launch except exempt.",
    "distracting_targets": "Executable names (e.g. \"codium\" for VSCodium).",
    "exempt_targets": "Only used in \"all\" mode.",
    "prompt_new_tab": "Also ask on a blank new tab (Ctrl+T), before any site is requested.",
    "site_mode": "Which sites ask? \"list\": only distracting_sites; \"all\": any http(s) site except ignored_sites.",
    "distracting_sites": "Subdomains included.",
    "ignored_sites": "Only used in \"all\" mode. Localhost is always ignored.",
    "default_site_allowance": "Minutes a site stays allowed in a tab after you answer.",
    "screenshare_detection": "Skip prompts while the screen is being shared.",
}


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)  # a valid TOML basic string


def dump(cfg: Config) -> str:
    """The whole config as TOML (what load() reads back)."""
    out = ["# sotoo configuration. Written by `sotoo settings`; editing by hand works too.", ""]
    for section, keys in _SECTIONS.items():
        out.append(f"[{section}]")
        for key, attr in keys.items():
            if attr in _COMMENTS:
                out.append(f"# {_COMMENTS[attr]}")
            out.append(f"{key} = {_toml_value(getattr(cfg, attr))}")
        out.append("")
    return "\n".join(out)


def save(cfg: Config, path: Path | None = None) -> Path:
    """Write the config atomically (a crash never leaves half a file)."""
    path = path or paths.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(dump(cfg))
    os.replace(tmp, path)
    return path
