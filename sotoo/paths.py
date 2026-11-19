"""Filesystem locations. Every path can be overridden by environment (used by tests)."""

from __future__ import annotations

import os
from pathlib import Path


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else Path.home() / fallback


def socket_path() -> Path:
    override = os.environ.get("SOTOO_SOCKET")
    if override:
        return Path(override)
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(runtime) / "sotoo.sock"


def data_dir() -> Path:
    override = os.environ.get("SOTOO_DATA")
    return Path(override) if override else _xdg("XDG_DATA_HOME", ".local/share") / "sotoo"


def default_config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "sotoo" / "config.toml"


def config_path() -> Path:
    override = os.environ.get("SOTOO_CONFIG")
    return Path(override) if override else default_config_path()
