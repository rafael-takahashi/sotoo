"""Install/remove the Firefox native messaging host manifest."""

from __future__ import annotations

import json
from pathlib import Path

HOST_NAME = "sotoo"
EXTENSION_ID = "sotoo@local"

# ~/.mozilla is where Firefox reads them; newer builds also look under XDG config.
MANIFEST_DIRS = (
    Path.home() / ".mozilla" / "native-messaging-hosts",
    Path.home() / ".config" / "mozilla" / "native-messaging-hosts",
)


def host_executable() -> Path:
    return Path(__file__).resolve().parent.parent / "bin" / "sotoo-nmhost"


def manifest() -> dict:
    return {
        "name": HOST_NAME,
        "description": "sotoo intention prompt",
        "path": str(host_executable()),
        "type": "stdio",
        "allowed_extensions": [EXTENSION_ID],
    }


def install() -> list[Path]:
    written = []
    for d in MANIFEST_DIRS:
        if d == MANIFEST_DIRS[1] and not d.parent.exists():
            continue  # don't create ~/.config/mozilla if Firefox doesn't use it
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{HOST_NAME}.json"
        path.write_text(json.dumps(manifest(), indent=2) + "\n")
        written.append(path)
    return written


def uninstall() -> list[Path]:
    removed = []
    for d in MANIFEST_DIRS:
        path = d / f"{HOST_NAME}.json"
        if path.exists():
            path.unlink()
            removed.append(path)
    return removed
