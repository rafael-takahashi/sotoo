"""`sotoo` command line."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from . import client, launcher


def _fmt_status(s: dict) -> str:
    if s.get("bypass_reason") is None:
        line = "active: prompts on"
    else:
        line = f"inactive: {s['bypass_reason']}"
    if s.get("sharing_sources"):
        line += f" (sharing detected by: {', '.join(s['sharing_sources'])})"
    if s.get("paused_until"):
        line += f" (paused until {dt.datetime.fromtimestamp(s['paused_until']):%H:%M})"
    return line


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sotoo", description="Ask what you're opening things for.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("daemon", help="run the daemon (normally via systemd)")
    pset = sub.add_parser("settings", help="open the settings window")
    pset.add_argument("page", nargs="?", choices=["apps", "websites", "general"], default="apps")
    pl = sub.add_parser("launch", help="prompt, then exec COMMAND (rofi run-command)")
    pl.add_argument("command", nargs=argparse.REMAINDER)
    pa = sub.add_parser("ask", help="prompt and print the decision as JSON (exit 1 on cancel)")
    pa.add_argument("--source", default="cli")
    pa.add_argument("target")
    sub.add_parser("status")
    pp = sub.add_parser("pause", help="pause prompts (indefinitely, or for MINUTES)")
    pp.add_argument("minutes", nargs="?", type=float)
    sub.add_parser("resume", help="re-enable prompts; clears pause and stale sharing state")
    sub.add_parser("enable")
    sub.add_parser("disable")
    ps = sub.add_parser("sharing", help="manually mark screen sharing on/off")
    ps.add_argument("state", choices=["on", "off"])
    pf = sub.add_parser("firefox-host", help="install/remove the Firefox native messaging manifest")
    pf.add_argument("action", choices=["install", "uninstall"])
    plog = sub.add_parser("log", help="show recent intentions (read locally)")
    plog.add_argument("-n", type=int, default=15)
    args = p.parse_args(argv)

    if args.cmd == "daemon":
        from .daemon import main as daemon_main

        return daemon_main()

    if args.cmd == "settings":
        from .settings_gtk import main as settings_main

        return settings_main(args.page)

    if args.cmd == "launch":
        cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
        return launcher.launch(cmd)

    if args.cmd == "firefox-host":
        from . import firefox_host

        paths_ = firefox_host.install() if args.action == "install" else firefox_host.uninstall()
        for path in paths_:
            print(f"{'wrote' if args.action == 'install' else 'removed'} {path}")
        return 0

    if args.cmd == "log":
        from .store import default_store

        store = default_store()
        for row in reversed(store.recent(args.n)):
            when = dt.datetime.fromtimestamp(row["ts"]).strftime("%m-%d %H:%M")
            budget = f" [{row['budget_minutes']:g}m]" if row["budget_minutes"] else ""
            what = row["intention"] or f"({row['reason'] or '-'})"
            print(f"{when}  {row['decision']:<7} {row['source']}:{row['target']}  {what}{budget}")
        return 0

    try:
        if args.cmd == "ask":
            resp = client.ask_intent(args.source, args.target)
            print(json.dumps(resp))
            return 1 if resp["decision"] == "cancel" else 0
        msg = {"op": args.cmd}
        if args.cmd == "pause" and args.minutes:
            msg["minutes"] = args.minutes
        if args.cmd == "sharing":
            msg["active"] = args.state == "on"
        print(_fmt_status(client.request(msg)))
        return 0
    except client.Unavailable as exc:
        print(f"sotoo: daemon unavailable: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
