# sotoo

[![ci-python](https://github.com/rafael-takahashi/sotoo/actions/workflows/ci-python.yml/badge.svg)](https://github.com/rafael-takahashi/sotoo/actions/workflows/ci-python.yml)
[![ci-extension](https://github.com/rafael-takahashi/sotoo/actions/workflows/ci-extension.yml/badge.svg)](https://github.com/rafael-takahashi/sotoo/actions/workflows/ci-extension.yml)
· [releases](https://github.com/rafael-takahashi/sotoo/releases)

A small prompt that asks **"What are you going to do?"** before you open an app or a
website, for Arch Linux + Hyprland, Rofi and Firefox.

Most distraction starts on autopilot: SUPER+R, a few letters, Enter; Ctrl+T, a few
letters, Enter. sotoo puts one question in between. Type what you're opening it for (and,
optionally, how long it should take) and carry on. It is **not a blocker**: there are
no scores, streaks or reports, and it always lets you through if something breaks.

```
SUPER+R → firefox  ┐                                  ┌─ continue → launches / loads
                   ├─→  What are you going to do?  ───┤
a new website      ┘    [intention] [budget: 20m]     └─ cancel   → nothing opens
```

- **Rofi**: launching one of your distracting apps from Rofi asks first (or every app,
  if you prefer). Esc means it doesn't launch.
- **Firefox**: entering a website asks, either any website or only a list of
  distracting ones. A blank new tab doesn't ask; going somewhere from it does. Moving around inside a site or reloading never asks
  again.
- **Time budget**: say `20m` and you get one quiet notification when it's up. Nothing
  gets closed.
- **Local**: one Python daemon, a Unix socket, a SQLite file in your home directory. No
  accounts, no network.

## How the prompt works

It opens in the centre of the screen, styled like Rofi (translucent black, rounded,
JetBrainsMono Nerd Font).

| Key        | Action                                                        |
|------------|---------------------------------------------------------------|
| Enter      | Continue (an intention is required)                           |
| Tab        | Move to the time budget (`20`, `20m`, `1.5h`, `45 min`)        |
| Ctrl+Enter | Skip: open without an intention (recorded as `skipped`)       |
| Esc        | Cancel: the app doesn't launch, the tab closes, the page is blocked |

An unanswered prompt cancels itself after 5 minutes. Only one prompt is shown at a time:
asking twice for the same thing joins the open prompt, and anything else waits its turn.

## Requirements

- Arch Linux with Hyprland (layer-shell), Rofi 2.x, Firefox 142+
- System Python 3 with GTK 4: `pacman -S python-gobject gtk4 gtk4-layer-shell`
- `libnotify` (`notify-send`) and a notification daemon (mako, dunst, …) for budget reminders
- Node.js only for development: extension tests, lint and signing it yourself (`npx web-ext`)

There are no pip dependencies; sotoo runs on the system `python3`.

## Install

```sh
git clone https://github.com/rafael-takahashi/sotoo ~/dev/projects/sotoo
~/dev/projects/sotoo/install.sh
```

The installer is safe to re-run; after a `git pull`, run it again to restart the daemon
on the new code. It:

- links `~/.local/bin/sotoo` to the repo (it won't replace a file that isn't a symlink)
- writes `~/.config/sotoo/config.toml` from `config.example.toml` if you don't have one
- registers the Firefox native messaging host
- enables the `sotoo.service` systemd user service, which starts with your graphical
  session and restarts if it crashes (a daemon you started by hand is stopped first)

It doesn't touch your Rofi or Hyprland config (see below). `./install.sh --uninstall`
removes all of it except your config and log.

```sh
systemctl --user status sotoo      # or: sotoo status
journalctl --user -u sotoo -f      # daemon logs
```

### Rofi

sotoo wraps Rofi's launch command, so neither Rofi nor your theme changes. Point your
launcher keybind at:

```sh
rofi -show drun \
  -run-command 'sotoo launch -- {cmd}' \
  -run-shell-command 'sotoo launch -- {terminal} -e {cmd}'
```

In a Hyprland Lua config, with a fallback to plain Rofi if sotoo isn't installed:

```lua
local menu = "command -v sotoo >/dev/null"
    .. " && exec rofi -show drun -run-command 'sotoo launch -- {cmd}'"
    .. " -run-shell-command 'sotoo launch -- {terminal} -e {cmd}'"
    .. " || exec rofi -show drun"

hl.bind(mainMod .. " + R", hl.dsp.exec_cmd(menu))
```

The app's arguments and working directory are passed through untouched, and
`sotoo launch` replaces itself with the app (`exec`). The same flags also apply to Rofi's
RUN mode.

### Firefox

1. The native messaging host (which lets the extension talk to the daemon) is registered
   by `install.sh`. To do just that: `sotoo firefox-host install`.
2. Install the signed extension from
   [Releases](https://github.com/rafael-takahashi/sotoo/releases): download
   `sotoo-<version>.xpi` from the newest release that has one, then in Firefox go to
   `about:addons` → ⚙ → *Install Add-on From File…*. Or from a terminal (the newest
   release with an `.xpi`; releases that didn't change the extension have none):
   ```sh
   for t in $(gh release list -R rafael-takahashi/sotoo --json tagName --jq '.[].tagName'); do
     gh release download "$t" -R rafael-takahashi/sotoo -p 'sotoo-*.xpi' -D ~/Downloads 2>/dev/null && break
   done
   firefox ~/Downloads/sotoo-*.xpi      # Firefox asks you to confirm
   ```
   Releases below 1.0 are pre-releases, which GitHub's "latest release" link and
   `gh release download` without a tag skip, hence the loop.
   It's signed by Mozilla as an *unlisted* extension: private, never listed on
   addons.mozilla.org, but release Firefox keeps it across restarts.

   For development instead:
   - **Temporary:** `about:debugging#/runtime/this-firefox` → *Load Temporary Add-on…* →
     `firefox/extension/manifest.json`. It goes away when Firefox restarts.
   - **Sign it yourself** with an
     [AMO API key](https://addons.mozilla.org/developers/addon/api/key/):
     `AMO_JWT_ISSUER=user:… AMO_JWT_SECRET=… firefox/sign.sh`, then install the `.xpi` it
     saves in `firefox/web-ext-artifacts/`. Signing uploads the extension's code (not your
     data) to Mozilla for an automated review, and AMO never signs the same version twice.

### Updating

- **Daemon:** `git pull && ./install.sh` restarts the service on the new code.
- **Firefox extension:** only releases whose notes have a *Firefox extension* section with
  an `.xpi` change it. Install the new `.xpi` the same way; Firefox updates it in place.
  Other releases say the extension is unchanged and link to the last one that has it.

## Usage

```sh
sotoo status              # active, or why not (disabled / paused / screen sharing)
sotoo pause 30            # no prompts for 30 minutes
sotoo pause               # no prompts until `sotoo resume`
sotoo resume              # prompts back on (clears pause and sharing state)
sotoo sharing on|off      # say you're screen sharing (prompts and reminders stay hidden)
sotoo log [-n 15]         # recent intentions
sotoo ask TARGET          # prompt from a script; exits 1 on cancel
```

`sotoo log` reads the local database:

```
11-16 19:44  proceed  rofi:firefox         read the pg docs [20m]
11-16 20:32  cancel   firefox:youtube.com  (user)
11-16 20:36  proceed  firefox:claude.ai    (skipped)
```

## Configuration

Open **Sotoo** from Rofi (or run `sotoo settings`): switch on the apps that
should ask, list the websites, and change the general options. Every change is saved
and applied right away (Firefox picks up website changes when you switch back to it).

It writes `~/.config/sotoo/config.toml`, which you can also edit by hand (every key is
optional; see [`config.example.toml`](config.example.toml)). After a hand edit, restart
the daemon. The window rewrites the whole file, so comments you added by hand are lost.

```toml
[launch]
mode = "list"                       # "list": only distracting apps; "all": every launch
distracting = ["steam", "discord"]  # executable names ("codium" for VSCodium)
exempt = ["ghostty"]                # never prompt ("all" mode)

[firefox]
prompt_new_tab = false              # true: also ask on a blank Ctrl+T tab
site_mode = "list"                  # "list": only distracting_sites; "all": entering any website
distracting_sites = ["youtube.com", "reddit.com"]
ignored_sites = ["github.com"]      # never prompt ("all" mode); localhost is always ignored
default_allowance_minutes = 30      # how long an answered site stays allowed in that tab

[prompt]
timeout_seconds = 300
```

Restyle the prompt with `~/.config/sotoo/style.css` (GTK CSS; classes `.sotoo-card`,
`.sotoo-entry`, `.sotoo-pill`, `.sotoo-row`, `.sotoo-btn`).

## When it doesn't ask

- **Daemon not running or broken:** the app launches or the page loads anyway. sotoo
  never blocks you because of its own failure.
- **Paused or disabled:** `sotoo pause` / `sotoo disable`.
- **Screen sharing:** detected automatically (see below), or say so yourself with
  `sotoo sharing on`. While sharing, prompts are skipped, an open prompt closes, and
  budget reminders are held until you stop. Prompts come back within about a second of
  the share ending.
- **Firefox:**
  - moving around inside a site or reloading it
  - going back to a site in the same tab within its allowance
  - local files and localhost
  - web searches (Google, DuckDuckGo, Bing, Brave, Kagi, Startpage, Ecosia, Yahoo) and
    the results you open from them, in the same tab or a new one: the search is the intent
  - the first new tab after you launched Firefox from Rofi (that prompt already
    covered it)
  - the first site after you answered a new-tab prompt (that answer covers it)
  - tabs restored when Firefox starts

## How it works

```
Rofi ──run-command──> sotoo launch ──┐
Firefox extension ─> sotoo-nmhost ───┤ JSON lines over $XDG_RUNTIME_DIR/sotoo.sock (0600)
sotoo CLI ───────────────────────────┤
                                     ▼
                     sotoo daemon
                     ├─ GTK 4 prompt (layer-shell overlay, kept loaded so it opens instantly)
                     ├─ state: enabled / paused / sharing
                     ├─ broker: decide, join duplicate prompts, one prompt at a time
                     ├─ budget reminders (notify-send)
                     └─ log: ~/.local/share/sotoo/intents.db (SQLite, 0600)
```

| Module | Role |
|---|---|
| `sotoo/daemon.py` | GTK main loop + asyncio worker thread |
| `sotoo/broker.py` | per-request decision, joining duplicate prompts, queueing, timeouts |
| `sotoo/state.py` | enabled / paused / per-source sharing state with expiry |
| `sotoo/prompt_gtk.py` | the prompt window |
| `sotoo/server.py`, `client.py`, `protocol.py` | Unix-socket IPC |
| `sotoo/launcher.py` | `sotoo launch` for Rofi |
| `sotoo/nmhost.py` | Firefox native messaging host |
| `sotoo/budget.py` | time-budget notifications |
| `sotoo/screenshare.py` | screen-share detection (Hyprland events + PipeWire) |
| `firefox/extension/` | the WebExtension (`logic.js` is the pure, tested part) |

**Privacy.** Nothing leaves your machine:
- The extension sends only hostnames (or "new tab") to the daemon, never full URLs.
- It has no content scripts and no pages websites can reach.
- It can't pause or disable sotoo.
- Prompts never show past intentions.

## Limitations and roadmap

- **Screen-share detection** watches two things: Hyprland's screencast events, which
  fire for any app capturing the screen through the compositor, and the PipeWire stream
  that portal shares create (browsers, Discord, OBS, Meet/Teams/Zoom in the browser).
  It was tested with a Firefox screen share. Screenshots are ignored: a capture has to
  last 1.5 seconds to count. It can't see XWayland apps that grab the screen through X11 (some native Zoom
  builds), or sharing a camera instead of the screen. Use `sotoo sharing on|off` for
  those.
- Budget reminders don't know whether you closed the app early.
- Rofi passes the command line, not the app's display name, so the prompt shows
  `firefox`, not "Firefox Web Browser".

## Releasing

```sh
# bump __version__ in sotoo/__init__.py (and "version" in firefox/extension/manifest.json
# if the extension changed), commit, then:
git tag -a v0.2.0 -m "sotoo 0.2.0" && git push origin v0.2.0
```

The tag must match `sotoo/__init__.py`. The extension has its own version in
`firefox/extension/manifest.json`; bump it only when the extension changes.

A tag starts the `release` workflow, which runs three jobs:

```
python ─────┐   both test suites in full, in parallel
extension ──┴─→ release   starts only if both pass (needs: [python, extension])
```

The `release` job then runs these steps in order, and any failure stops the rest:

1. Check that the tag matches the package version.
2. Decide whether `firefox/extension/` changed since the previous tag
   (`.github/extension-status.sh`). If it changed but its version wasn't bumped, the
   release fails here, because AMO never signs a version twice.
3. If it changed: sign the extension on AMO (unlisted; takes a few minutes) and attach
   `sotoo-<version>.xpi`.
4. Publish the GitHub release, with notes built from the Conventional Commit subjects
   since the previous tag. Versions below 1.0 are marked as pre-releases.

Signing needs the `AMO_JWT_ISSUER` and `AMO_JWT_SECRET` repo secrets. A tagged commit
shows 5 checks on GitHub when it was also pushed to `main`: the 2 normal CI runs from the
push, plus the release's 3 jobs. The tests run again in the release on purpose, so nothing
is published without tests passing in the same run.

Normal pushes run only the suite whose files changed: `ci-python` for Python-side files,
`ci-extension` for `firefox/**`. Docs-only changes run nothing.

## Development

```sh
python3 -m unittest discover -s tests -t .                      # Python tests
node --test firefox/test/*.test.js                              # extension logic
(cd firefox/extension && npx --yes web-ext@10.8.0 lint --source-dir .)

# a throwaway daemon that doesn't touch your real one
SOTOO_SOCKET=$XDG_RUNTIME_DIR/sotoo-dev.sock SOTOO_DATA=/tmp/sotoo-dev \
SOTOO_CONFIG=/tmp/sotoo-dev.toml bin/sotoo daemon
```

Set `SOTOO_DEBUG=1` for debug logs. In Firefox, the extension logs its decisions at
debug level (about:debugging → sotoo → *Inspect* → Console).
