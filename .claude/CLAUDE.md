# sotoo

Local-first intentionality prompt for the user's Arch Linux + Hyprland desktop. When an
app is launched from Rofi or a Firefox tab enters a website, a small GTK
prompt asks "What are you going to do?" (intention + optional time budget). It adds
friction against autopilot use; it is **not a blocker**: no gamification, scores,
analytics or task management unless the user asks (from the original brief).

Architecture: one daemon process (`sotoo daemon`): GTK4 main loop on the main thread
(the prompt stays loaded so it opens instantly), asyncio on a worker thread (Unix-socket
IPC, budget reminders, screen-share detectors in `screenshare.py`). Integrations are thin clients:
Rofi → `sotoo launch -- <cmd>` (`launcher.py`) → socket; Firefox extension → native
messaging host `bin/sotoo-nmhost` (`nmhost.py`) → socket. `GateState` (`state.py`) is
the single source of truth for "prompt or bypass" (disabled / screen sharing / paused);
`Broker` (`broker.py`) decides each request, removes duplicate prompts (same key joins the open
prompt), queues the rest (one prompt on screen at a time) and records to SQLite
(`store.py`).

## Status (2026-11-18)
- Done: daemon + IPC + prompt + store + CLI (step 1), Rofi integration (step 2), Firefox
  extension + native host (step 3, tested by the user with a temporary add-on), systemd
  user service + `install.sh` (step 5, 2026-11-18; installed and running on the user's
  machine).
- Screen-share detection (step 4, 2026-11-18): verified with a real Firefox share on
  the user's machine (prompts off ~0.4 s after the share started, back <1 s after it
  ended; a Rofi launch during the share bypassed). Sharing is the union of GateState
  sources `hyprland`, `pipewire` and `manual` (`sotoo sharing on`).
- Extension signed (unlisted on AMO, v0.1.0, 2026-11-18) and installed permanently in
  the user's Firefox. `firefox/sign.sh` needs `AMO_JWT_ISSUER`/`AMO_JWT_SECRET` in the
  environment (the user enters them with `read`; never ask for them in chat). AMO
  won't sign a version twice: bump `version` in the manifest before re-signing. The
  signed file is `web-ext-artifacts/<hash>-<version>.xpi`; `.amo-upload-uuid` is
  web-ext's upload record (gitignored).
- Releases (`release.yml`, on `v*` tags): both CI workflows in full, then the tag must
  equal `sotoo/__init__.py`'s version. The extension has its **own** version
  (`manifest.json`) and is signed + attached only if `firefox/extension/` changed since
  the previous tag (`.github/extension-status.sh`; changed without a version bump fails).
  Repo secrets `AMO_JWT_ISSUER`/`AMO_JWT_SECRET` are set. Pushing and tagging are the
  user's to approve.

## Development rules

### TDD
1. **Red**: write a failing test for the next small behavior first; confirm it fails for
   the right reason (an assertion, not a typo or import error).
2. **Green**: minimum code to pass. No speculative features.
3. **Refactor** with all tests green; run the full suite after.
- Never weaken, skip or delete a test to make it pass. If a test is wrong, say so and fix
  it as its own step.
- **Every bug fix comes with a regression test** that reproduces it first, marked
  `# Regression: <what went wrong>`. If it can only be reproduced live (GTK on screen,
  real Firefox, real screen share), verify by hand and say so in the commit message.

### Tests
- Python: `python3 -m unittest discover -s tests -t .` (stdlib unittest; no pytest installed).
- Extension logic: `node --test firefox/test/*.test.js` (Node 22 needs file paths, not a dir).
- Extension lint (same checks AMO runs at signing): `cd firefox/extension && npx --yes web-ext@10.8.0 lint --source-dir .`
- CI is split by path (user's choice, 2026-11-18): `ci-python.yml` runs the Python suite
  only when Python-side files change (incl. `.github/*.sh` and the extension manifest,
  which tests read); `ci-extension.yml` runs node tests + web-ext lint
  (`--warnings-as-errors`) only when `firefox/**` changes. Docs-only pushes run nothing.
  When adding files a suite depends on, add them to that workflow's `paths`. Tests must
  not need GTK/PyGObject or a display (CI has plain Python 3.14 only).
- `install.sh` is tested against a throwaway `$HOME` with a fake `systemctl`
  (`SYSTEMCTL` env var): never run it against the real session in tests.
- The daemon runs as `sotoo.service` (systemd user unit symlinked from `systemd/`).
  To pick up code changes: `systemctl --user restart sotoo` (or re-run `install.sh`).
  Exit code 3 (`daemon.EXIT_ALREADY_RUNNING`) = socket already owned; the unit doesn't
  restart on it.
- Tests use fakes (`tests/helpers.py`: `FakePrompter`, `FakeClock`) and temp sockets.
  Never touch the user's real socket (`$XDG_RUNTIME_DIR/sotoo.sock`), DB or config.
- Live checks: run a separate daemon with `SOTOO_SOCKET=$XDG_RUNTIME_DIR/sotoo-smoke.sock`,
  `SOTOO_DATA=<scratch dir>`, `SOTOO_CONFIG=<scratch toml>`. Unix socket paths max out at
  108 bytes, so the scratchpad is too long for the socket. Stop it by PID: `pkill -f
  "sotoo daemon"` matches the calling shell too.
- Screenshots for visual checks: `grim -g "X,Y WxH"` (logical coords, monitor scale 1.2).
  They capture the user's screen: delete them right after looking.

### Code
- Python 3.14, **system `/usr/bin/python3`, no venv and no pip dependencies**: GTK
  (PyGObject, gtk4, gtk4-layer-shell) comes from pacman. Stdlib only otherwise
  (sqlite3, tomllib, asyncio, unittest).
- Package in `sotoo/`, entry points `bin/sotoo` and `bin/sotoo-nmhost` (add the repo to
  `sys.path`; `~/.local/bin/sotoo` is a symlink to `bin/sotoo`). Keep `cli.py` handlers
  thin glue.
- Paths come from `paths.py` and honor `SOTOO_SOCKET` / `SOTOO_DATA` / `SOTOO_CONFIG`.
- Wire protocol (`protocol.py`): one JSON line request and one JSON line response per
  connection. Ops: ping, status, intent, pause, resume, enable, disable, sharing, config,
  reload (re-reads the config file; screen-share settings still need a restart).
- Threads: anything touching GTK goes through `GLib.idle_add`; results come back with
  `loop.call_soon_threadsafe`. The SQLite store is shared across threads (lock +
  `check_same_thread=False`).
- Extension: decision logic lives in `firefox/extension/logic.js` (pure, node-testable);
  `background.js` only wires browser APIs.

### Behavior rules (user decisions)
- **Fail open everywhere.** Daemon missing, hung, crashed mid-prompt, or prompt UI broken
  → the app launches or the page loads. Never hold the user's apps hostage.
- Unanswered prompt → cancel after `prompt_timeout` (default 300 s).
- Prompt UI (`prompt_gtk.py`): layer-shell overlay, **centered** (user preferred it over
  Rofi's top position, 2026-11-16), Rofi's width (35%), styled after the user's
  Rofi/Waybar themes (`rgba(0,0,0,.64)`, `#e8eaed`, 7px radius, JetBrainsMono Nerd Font
  Propo). Enter continues (intention required), Ctrl+Enter skips, Esc cancels. GTK
  error bell is off (the user hated the beep). User CSS overrides:
  `~/.config/sotoo/style.css`. Never show past intentions in the prompt.
- Time budget = **one desktop notification** when it runs out (notify-send → mako),
  nothing closed or blocked (user's choice, 2026-11-16). Reminders due during screen
  sharing are held until sharing ends; unexpired ones are re-armed from the DB on
  daemon start.
- Rofi (user's choice, 2026-11-19: "I should select the ones that I block"): `[launch]
  mode = "list"` prompts only for `distracting` executables; `"all"` prompts for everything
  except `exempt`. `"list"` is the default for both Rofi and Firefox (user, 2026-11-19). The user runs `"list"` for both
  Rofi and Firefox.
- Settings window (user's request, 2026-11-19, instead of `sotoo block`/`unblock`):
  `sotoo settings [apps|websites|general]` / Rofi entry "Sotoo" (written by `install.sh`). Separate
  GTK process (`settings_gtk.py`, widgets only; logic in `settings.py`). Tabs: Apps
  (installed `.desktop` apps mapped to the executable name Rofi passes, via
  `launcher.target_name`), Websites, General. Saves on every change with
  `config.save` (full rewrite from `config.dump`, atomic) then sends `reload`. Refuses
  to save over a config it can't parse. The extension re-reads config on window focus
  (plus every 5 min), so changes apply when the user switches back to Firefox. Text is single-line/ellipsized: wrapping
  labels made GTK clip the window when Hyprland tiled it.
- Launching a browser from Rofi covers its first new tab (no double prompt;
  `broker.BROWSER_TARGETS`, 15 s).
- Firefox (user's choice, 2026-11-16): a blank Ctrl+T tab does **not** prompt
  (`prompt_new_tab = false`, the default); with `site_mode = "all"` (the user's
  setting until 2026-11-19, now `"list"`) **entering any http(s) site prompts**, whether typed or opened
  from a link. Staying on a site (in-site links, reloads) never prompts. Local files and
  localhost never prompt. Web search pages (`logic.js` `SEARCH_PAGES`, host + path)
  never prompt, and neither does a site opened from one (same tab, or a new tab whose
  opener is on a search page): "the whole search is already the intent" (user,
  2026-11-18). Known gap: typing a URL in a tab that's on a search page also skips. `ignored_sites` exempts sites; `"list"` mode only prompts for
  `distracting_sites`. An answer allows that site **in that tab only** for the budget
  (default 30 min); the same site in another tab asks again (user's decision,
  2026-11-18, issue #1). Nothing blocks except cancelling a prompt. The first site after a new-tab answer is covered by it.

### Privacy
- Everything stays local: no network calls except the user running `firefox/sign.sh`.
- The extension sends only hostnames (or "new tab") to the daemon, never URLs. No content
  scripts and no pages websites can reach (`web_accessible_resources`).
- The native host forces `source = "firefox"` and only allows ping/status/config/intent:
  the extension can't pause or disable sotoo.
- DB dir 0700 / file 0600, socket 0600.

### Domain notes (verified 2026-11-16)
- Rofi 2.0 drun launches through `-run-command` (`{cmd}`), or `-run-shell-command`
  (`{terminal} -e {cmd}`) for `Terminal=true` apps. Quoted args survive, `%U` is
  stripped, and the desktop entry's `Path=` sets the cwd. Both flags also apply to Rofi's
  RUN mode.
- Hyprland 0.57 uses the **Lua config** (`~/.config/hypr/hyprland.lua`), managed by
  **chezmoi**: edit `~/.local/share/chezmoi/dot_config/hypr/hyprland.lua`, the user runs
  `chezmoi apply`. The SUPER+R bind uses the `menu` variable, which falls back to plain Rofi
  if `sotoo` isn't on PATH. `hl.dsp.exec_cmd` runs through `/bin/sh` with
  `~/.local/bin` on PATH. `hyprctl dispatch` takes Lua: `hyprctl dispatch
  'hl.dsp.exec_cmd([[...]])'`.
- Firefox 159 release (profiles in `~/.mozilla`). Native host manifest:
  `~/.mozilla/native-messaging-hosts/sotoo.json` (+ `~/.config/mozilla/...`), written by
  `sotoo firefox-host install`. Extension id `sotoo@local`, MV2 (blocking `webRequest`),
  `strict_min_version` 142 (needed for `data_collection_permissions`).
- `tabs.onUpdated` reports a link-opened tab's **target** URL before its request is made.
  Track the page a tab is on with `webNavigation.onCommitted` instead. After a cancel,
  Firefox's "blocked" page keeps the blocked URL, so it must not count as being on that
  site.
- Ctrl+T tabs are `about:newtab`/`about:home`; link-opened tabs start as `about:blank`.
- Screen sharing (probed 2026-11-18, Firefox WebRTC share via xdph 1.5):
  - Hyprland's event socket (`.socket2.sock`) sends `screencast>>1,<monitor|window>`
    once at start (30 ms after the portal's `Start`) and `screencast>>0` once at the
    end (0.5 s after `Session.Close`), plus `screencastv2>>` duplicates with the output
    name. It fires for **every** screencopy client, including a one-shot `grim`, so
    it only counts after `screencast_min_seconds` (1.5). The event names no client,
    so a missed `>>0` can't be recovered: the state expires after
    `screencast_max_hours`, and a lost socket switches the source off.
  - PipeWire: the portal cast is a `Video/Source` node with `node.name =
    xdg-desktop-portal-hyprland` and `media.name = xdph-streaming-<n>` (plus the
    consumer's `Stream/Input/Video` node). Polled with `pw-dump` every 2 s; it catches
    shares that started before the daemon did. Portal casts only.
  - D-Bus (`org.freedesktop.portal.ScreenCast` CreateSession/SelectSources/Start,
    `Session.Close`) is visible to `dbus-monitor` but deliberately unused: it needs bus
    eavesdropping and only covers portal casts, which PipeWire already does.
  - Not detectable: XWayland apps grabbing through X11, camera-only calls. Window
    shares (`screencast>>1,window`) are handled but weren't tested live.

### Git
- Only commit when the user asks. Keep commits small.
- Conventional Commits: `<type>(<optional scope>): <description>` (`feat`, `fix`,
  `test`, `refactor`, `docs`, `chore`, `build`), e.g. `feat(firefox): prompt when
  entering any site`.
