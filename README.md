aw-watcher-window
=================

Cross-platform window-Watcher for Linux (X11), macOS, Windows.

[![Build Status](https://travis-ci.org/ActivityWatch/aw-watcher-window.svg?branch=master)](https://travis-ci.org/ActivityWatch/aw-watcher-window)

## How to install

To install the pre-built application, go to https://activitywatch.net/downloads/

To build your own packaged application, run `make package`

To install the latest git version directly from github without cloning, run
`pip install git+https://github.com/ActivityWatch/aw-watcher-window.git`

To install from a cloned version, cd into the directory and run
`poetry install` to install inside an virtualenv. You can run the binary via `aw-watcher-window`.

If you want to install it system-wide it can be installed with `pip install .`, but that has the issue
that it might not get the exact version of the dependencies due to not reading the poetry.lock file.

## Usage

In order for this watcher to be available in the UI, you'll need to have a Away From Computer (afk) watcher running alongside it.

### Note to macOS users

To log current window title the terminal needs access to macOS accessibility API.
This can be enabled in `System Preferences > Security & Privacy > Accessibility`, then add the Terminal to this list. If this is not enabled the watcher can only log current application, and not window title.

## Privacy Filter

You can configure rules to **drop** or **redact** sensitive window events before they are sent to aw-server. This is a client-side pre-filter: matching events never leave the machine at all (on the Python heartbeat path; see the macOS note below).

Add `[[aw-watcher-window.privacy_filter]]` entries to your config file
(`~/.config/activitywatch/aw-watcher-window/aw-watcher-window.toml`):

```toml
# Drop private windows of Firefox ("Private Browsing") and Edge ("[InPrivate]").
# Chrome doesn't mark their titles on Windows and Linux, see below.
[[aw-watcher-window.privacy_filter]]
pattern = "(?i)private browsing|inprivate"
action  = "drop"

# Redact window titles that contain sensitive account information
[[aw-watcher-window.privacy_filter]]
pattern     = "(?i)bank|my account|password"
action      = "redact"
replacement = "REDACTED"   # optional; defaults to "excluded"

# Drop events from a specific app by matching its name
[[aw-watcher-window.privacy_filter]]
pattern = "(?i)signal|whatsapp"
field   = "app"            # optional; defaults to "title"
action  = "drop"

# Remove the dot that VS Code puts before the name of a file with unsaved changes
[[aw-watcher-window.privacy_filter]]
pattern     = "^\u25CF\\s*"
action      = "rewrite"
replacement = ""
app         = "code"       # optional; restricts the rule to one application

# Rewrite only Firefox titles: strip the browser suffix and trailing unread
# counters, then leading counters; preserve numbers in the middle of a title
[[aw-watcher-window.privacy_filter]]
pattern     = "(\\s*\\(\\d+\\+?\\)|\\s*[-\u2014] Mozilla Firefox)+$"
action      = "rewrite"
replacement = ""
app         = "firefox"

[[aw-watcher-window.privacy_filter]]
pattern     = "^(\\(\\d+\\+?\\)\\s*)+"
action      = "rewrite"
replacement = ""
app         = "firefox"
```

**Private windows in Chrome:** on Windows and Linux, their titles look like those of normal windows, so no rule can match them (`incognito` matches only the empty new tab). Open them with a fixed name instead: `chrome --incognito --window-name="Private window"`. Only that name is recorded then, not the page titles. On macOS the default watcher recognizes them by itself.

Rule fields:
- `pattern` — Python `re` regex (case-insensitive flag supported via `(?i)`)
- `field` — window-event field to match against (`"title"` by default; use `"app"` to match on application name)
- `action` — `"drop"` (discard the event), `"redact"` (replace the field value) or `"rewrite"` (apply `pattern.sub(replacement, value)` so the rest of the value survives)
- `replacement` — string to use when redacting (defaults to `"excluded"`); required, and may be empty, for `"rewrite"`
- `app` — optional application scope: the rule only applies to events whose `app` matches (case-insensitive; `"firefox"` also matches `firefox.exe`, its name on Windows)

Rules are applied in order. A `"drop"` rule exits immediately — subsequent rules are not evaluated for that event.

The first rule does not match Chrome, Chromium or Brave incognito windows under `--strategy jxa`. There the watcher sends those windows with an empty title and no URL, keeping the app name and `incognito = true`. A rule cannot drop them by the `incognito` field, because rules only match text. Nor does the first rule cover Safari private windows under `jxa`: the watcher cannot detect them and sends their page title and URL.

> **macOS note**: The default `swift` strategy sends heartbeats from a separate binary and cannot apply these rules. If `privacy_filter` is configured, the watcher **refuses to start** under `--strategy swift` so titles are not leaked. Use `--strategy jxa` or `--strategy applescript` on macOS.

## Workspace timeline (Linux/X11, opt-in)

If you name your workspaces after projects, the watcher can also record which one is in view, in a separate `aw-watcher-desktop_<hostname>` bucket (type `current-desktop`, the shape `aw-workspace-watcher-win` writes on Windows). Window events are unchanged.

It is **off by default**: a workspace name can name a client or a private project, and a title filter does not redact it. Turn it on with `--track-workspaces`, or in the config file:

```toml
[aw-watcher-window]
track_workspaces = true
```

`--no-track-workspaces` overrides the config. Research Edition, Wayland, macOS and Windows do not collect it; the watcher says why and carries on.

- It reads the root window's `_NET_CURRENT_DESKTOP` and `_NET_DESKTOP_NAMES`, so it also works with no focused window and with sticky windows, which have no workspace of their own. Your window manager has to set both.
- **The name is the identity.** X11 has no persistent workspace id. Two workspaces with the same name count as one, renaming one starts a new project, and giving a name back joins its old time. The index is recorded as it was at the time and is not an identity.
- A sample that cannot be trusted (missing or invalid properties, an index that does not exist) is skipped with one warning, never guessed, and never stops window tracking.
- If another program already keeps a `current-desktop` bucket for this host, the watcher turns this off instead of mixing two timelines.

Time per workspace, with the part you were actually at the computer taken from the AFK watcher:

```sh
python -m aw_watcher_window.workspace_report --days 7
python -m aw_watcher_window.workspace_report --workspace "Client A"
```

It shows how long each workspace was in view next to how much of that was not-afk, and the top apps in that active time. Without AFK data the active time is shown as unavailable, not as the raw duration. Use `--hostname`, `--desktop-bucket`, `--afk-bucket` or `--window-bucket` to pick other buckets.
