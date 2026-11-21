# sotoo

Before an app launches from Rofi, or a Firefox tab enters a website, a small GTK prompt
asks "What are you going to do?". It adds friction against autopilot use. It is **not a
blocker**: no gamification, scores, analytics or task management unless the user asks.

One daemon (`sotoo daemon`) runs a GTK4 main loop on the main thread (the prompt stays
loaded so it opens instantly) and asyncio on a worker thread (Unix-socket IPC,
screen-share detectors). Integrations are thin clients of the socket:
- Rofi → `sotoo menu` (`menu.py`): its own `rofi -dmenu` app list, launched via GLib
- Firefox extension → native host `bin/sotoo-nmhost` (`nmhost.py`)
- settings window → `sotoo settings` (`settings_gtk.py`)

`GateState` (`state.py`) decides prompt vs bypass (disabled / screen sharing / paused).
`Broker` (`broker.py`) handles each request: the same key joins the open prompt, and
everything else queues, so only one prompt is on screen at a time.

## Rules

- **Comments explain why, never what.** Write one only for context the code can't
  carry: a user decision, a constraint, a workaround, a platform quirk. If a comment
  restates the code, delete it, or rename things until it isn't needed. Docstrings
  state the contract, not the steps. No section-divider comments.
- **Dependencies:**
  - Before adding one (npm, PyPI, a GitHub Action), look up the exact name in its
    registry. It must exist, be the intended project (source repo, maintainer) and have
    a history. Show the user what you found.
  - A name that doesn't exist or appeared recently may be a slopsquat. Never install
    it to find out.
  - Runtime stays stdlib + pacman. web-ext is pinned in `firefox/package-lock.json`;
    install with `npm ci --ignore-scripts`.
- **Fail open everywhere.** A daemon that's missing, hung or crashed, or a broken
  prompt UI, means the app launches or the page loads anyway.
- **Nothing is persisted.** There is no log, no DB and no time budget; the user had
  them removed. Intentions live in memory until the app or page opens. Don't add
  storage back, and don't log intentions (targets at debug level only).
  - The one exception (user decision 2026-11-21): `sotoo menu` adds 1 to an app's
    count in Rofi's own drun history (`rofi3.druncache`) when it launches, as drun
    did, to keep the most-used-first ordering. Never intentions.
- TDD:
  - Write a failing test first, and check that it fails on an assertion.
  - Write the minimum code to pass, then refactor with the suite green.
  - Never weaken, skip or delete a test to get green. A test that is wrong gets fixed
    as its own step.
  - Every bug fix gets a regression test, marked `# Regression: <what went wrong>`.
  - If a bug can only be reproduced live (GTK on screen, real Firefox, a real screen
    share), verify it by hand and say so in the commit message.
- Python 3.14, using the system `/usr/bin/python3`:
  - No venv and no pip. GTK comes from pacman; everything else is stdlib.
  - Tests must run without GTK or a display: CI has plain Python.
- Extension: decisions live in `logic.js` (pure, node-tested). `background.js` only
  wires up browser APIs.
- Threads: anything touching GTK goes through `GLib.idle_add`, and results come back
  with `loop.call_soon_threadsafe`.
- GTK styling: the user's system theme (Breeze) leaks into widgets. Override the
  states too (`:hover`, `:focus`, `:selected`), not just the base look.
- Git:
  - Commit only when asked, in small Conventional Commits (`feat(firefox): …`).
  - The user pushes and tags.

## Commands

```sh
python3 -m unittest discover -s tests -t .
node --test firefox/test/*.test.js            # needs file paths, not a dir
(cd firefox && npm ci --ignore-scripts && npx --no-install web-ext lint --source-dir extension --warnings-as-errors)
npm --prefix firefox audit --audit-level=high
systemctl --user restart sotoo                # pick up daemon code changes
```

- **Never touch the user's real socket or config in tests.** The real ones are
  `$XDG_RUNTIME_DIR/sotoo.sock` and `~/.config/sotoo/config.toml`.
- **Live checks:**
  - Use `SOTOO_SOCKET=$XDG_RUNTIME_DIR/sotoo-smoke.sock` and
    `SOTOO_CONFIG=<scratch toml>`. The scratchpad path is too long for a socket, which
    is limited to 108 bytes.
  - Stop the daemon by PID: `pkill -f "sotoo daemon"` matches the calling shell too.
- **install.sh** is tested with a throwaway `$HOME` and a fake `SYSTEMCTL`.
- **Exit code 3** means another daemon owns the socket; the unit doesn't restart on
  it.
- **Screenshots:**
  - Use `grim -g "X,Y WxH"` with logical coordinates (scale 1.2).
  - They capture the user's screen: delete them right after looking.
  - A settings window the user has open covers mine. A scratch `SOTOO_CONFIG` gets its
    own app id.
- **CI is split by path:**
  - `ci-python.yml` runs for Python-side files.
  - `ci-extension.yml` runs for `firefox/**`.
  - When a test starts reading a new file, add it to that workflow's `paths`.

## Behaviour (user decisions)

### Prompt
- Layer-shell overlay, **centred**, 35% of the screen wide.
- Styled after the user's Rofi/Waybar: `rgba(0,0,0,.64)`, `#e8eaed`, 7px radius,
  JetBrainsMono Nerd Font Propo.
- Keys: Enter continues (an intention is required), Ctrl+Enter skips, Esc cancels.
- No error bell.
- Times out to cancel after `prompt_timeout` (300 s).
- User CSS goes in `~/.config/sotoo/style.css`.
- Never show past intentions.

### Which apps and sites ask
- Both are blacklists by default.
- **Rofi:** `[launch] mode = "list"` asks only for `distracting` executables; `"all"`
  asks for everything except `exempt`.
- **Firefox:** `site_mode` uses `distracting_sites`, or `ignored_sites` in `"all"` mode.
- The names in these lists are executables, as `launcher.target_name` reads them
  (`codium`, `herdr-app`, a Flatpak app id).
- A browser launched from Rofi covers its first new tab (15 s).

### Firefox
- A blank Ctrl+T tab doesn't ask (`prompt_new_tab = false`).
- **Entering** a listed site asks, whether typed, from a link, a bookmark, Back or a
  duplicated tab.
- **Staying** on it never asks: links within the site, reloads.
- An answer lets that navigation through, redirect hops included, until the page
  commits (`Passes`). There is no allowance window; the user said: "once I'm in the
  website there should be no reinterruption".
- Local files and localhost never ask.
- Web searches (`SEARCH_PAGES`, matched by host + path) never ask, and neither do
  results opened from them, in the same tab or a new tab opened from the search. In
  the user's words: "the whole search is already the intent".
  - Known gap: typing a URL in a tab that's on a search page also skips.
- The first site after a new-tab answer is covered by that answer.
- Nothing blocks except cancelling a prompt.

### Settings window
- Opens with `sotoo settings [apps|websites|general]`, or the Rofi entry "Sotoo"
  written by install.sh.
- Every change goes through `config.save` (a full, atomic rewrite), then a `reload`
  op.
- It refuses to overwrite a config it can't parse.
- The extension re-reads the config on window focus, and every 5 min.
- Labels are single-line and ellipsized: wrapping labels made GTK clip the window in a
  Hyprland tile.
- No tooltips and no decorative icons that look clickable.

### Screen sharing
- The prompt is skipped and an open prompt closes.
- Sharing is the union of the sources `hyprland`, `pipewire` and `manual`
  (`sotoo sharing on`).

## Privacy
- No network calls, except the user running `firefox/sign.sh`.
- The extension:
  - sends hostnames only, never URLs;
  - has no content scripts and no web-accessible resources.
- The native host forces `source = "firefox"` and only allows ping, status, config and
  intent.
- The socket is mode 0600.

## Releases
- `release.yml` runs on `v*` tags:
  - It runs both test suites first.
  - The tag must equal `sotoo/__init__.py`.
  - The extension has its **own** version (`manifest.json`). It's signed (unlisted on
    AMO) and attached only if `firefox/extension/` changed since the previous tag.
  - If the extension changed without a version bump, the release fails, because AMO
    never signs a version twice.
- AMO secrets:
  - They're repo secrets, already set.
  - For local `firefox/sign.sh`, the user enters them with `read`. Never ask for them
    in chat.

## Platform facts (verified on the user's machine)
- **Rofi 2.1:**
  - drun launches through GLib (`g_desktop_app_info_launch`) and ignores
    `-run-command`; there's no runtime switch. That silently broke the old
    `-run-command 'sotoo launch -- {cmd}'` hook, so `sotoo menu` lists and launches
    the apps itself.
  - GLib honours `Path=` and finds ghostty for `Terminal=true` (no xdg-terminal-exec
    installed).
  - Flatpak entries' Exec passes `--` and `@@u … @@`.
- **Hyprland 0.57:**
  - Uses a Lua config managed by chezmoi. Edit
    `~/.local/share/chezmoi/dot_config/hypr/hyprland.lua`; the user runs
    `chezmoi apply`.
  - SUPER+R runs `sotoo menu`, falling back to plain Rofi when `sotoo` isn't on PATH
    or exits non-zero (so Escape and cancel exit 0).
- **Firefox 159:**
  - The extension is MV2 with blocking `webRequest`, id `sotoo@local`, min version 142
    (for `data_collection_permissions`).
  - Host manifests live in `~/.mozilla/native-messaging-hosts/` and
    `~/.config/mozilla/…`.
  - `tabs.onUpdated` reports a link-opened tab's *target* URL before the request is
    made, so tabs are tracked with `webNavigation.onCommitted`.
  - The "blocked" page keeps the blocked URL, so it must not count as being on that
    site.
  - Ctrl+T tabs are `about:newtab`/`about:home`; link-opened tabs start as
    `about:blank`.
- **Screen sharing** (xdph 1.5):
  - Hyprland's `.socket2.sock` sends `screencast>>1,<monitor|window>` once at the
    start and `>>0` at the end. It does this for every screencopy client, `grim`
    included.
  - So it only counts after 1.5 s, and expires after `screencast_max_hours` in case a
    `>>0` is missed.
  - PipeWire: the portal cast is a `Video/Source` node with
    `node.name = xdg-desktop-portal-hyprland`, polled with `pw-dump` every 2 s.
  - D-Bus is deliberately unused: it needs eavesdropping and adds nothing over
    PipeWire.
  - Not detectable: XWayland apps grabbing through X11, and camera-only calls.
