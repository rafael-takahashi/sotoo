"""Rofi integration: `sotoo launch -- <cmd...>` asks, then execs the command unchanged.

Used as rofi's run-command, so argv, environment and working directory are exactly
what rofi would have used. We exec (not spawn) so the app replaces this process.
"""

from __future__ import annotations

import os
import sys
from typing import Callable

from . import client

# Wrappers rofi puts in front of the real program (run-shell-command, env, etc.).
_TERMINAL_FLAGS = ("-e", "-x", "--command", "--")
_PASSTHROUGH = {"env", "sh", "bash", "exec", "nohup", "setsid", "gtk-launch", "flatpak", "uwsm", "app2unit"}


def target_name(argv: list[str]) -> str:
    """Best-effort short name of what is being opened, for the prompt and the log."""
    args = list(argv)
    # "{terminal} -e {cmd}": name the command, not the terminal. Not for flatpak, whose
    # "--" separates the app's own arguments ("org.app -- @@u %u @@").
    if os.path.basename(args[0]) != "flatpak":
        for flag in _TERMINAL_FLAGS:
            if flag in args[1:]:
                idx = args.index(flag, 1)
                if idx + 1 < len(args):
                    args = args[idx + 1 :]
                    break
    # skip env assignments and trivial wrappers
    skip_next_run = False
    for arg in args:
        if skip_next_run and arg == "run":
            skip_next_run = False
            continue
        base = os.path.basename(arg)
        if "=" in arg and not arg.startswith("/") or arg.startswith(("-", "@@")):
            continue  # env assignments, flags, flatpak file-forwarding placeholders
        if base in _PASSTHROUGH:
            skip_next_run = base == "flatpak"
            continue
        return base or arg
    return os.path.basename(argv[0])


def launch(
    argv: list[str],
    *,
    ask: Callable[..., dict] = client.ask_intent,
    execvp: Callable[[str, list[str]], None] = os.execvp,
    stderr=sys.stderr,
) -> int:
    if not argv:
        print("sotoo launch: missing command", file=stderr)
        return 2
    try:
        decision = ask("rofi", target_name(argv)).get("decision")
    except client.Unavailable as exc:
        # Never hold the user's apps hostage to a broken daemon.
        print(f"sotoo: daemon unavailable ({exc}); launching anyway", file=stderr)
        decision = "proceed"
    if decision == "cancel":
        return 1
    try:
        execvp(argv[0], argv)
    except OSError as exc:
        print(f"sotoo launch: cannot run {argv[0]}: {exc}", file=stderr)
        return 127
    return 0  # only reached when execvp is stubbed (tests)
