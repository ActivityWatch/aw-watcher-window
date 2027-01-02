import argparse
from collections.abc import Mapping

import tomlkit

from aw_core.config import load_config_toml

# Only end-user options belong here. load_config_toml() writes this template into
# the user's config file on first run; it comments out keys but NOT table headers,
# so anything listed here is authored into every fresh install's config.
default_config = """
[aw-watcher-window]
exclude_title = false
exclude_titles = []
exclude_apps = []
poll_time = 1.0
track_workspaces = false
strategy_macos = "swift"
""".strip()

# Research Edition defaults, deliberately kept out of default_config: these are
# study/dev knobs, not end-user options, and should not be persisted into the
# config of users who are not part of a study. They are still read normally when
# a user does set them (see load_config), which is how the Research Edition build
# and study participants configure them.
#
# The Research Edition release build rewrites the flag below with
#   sed -i 's/^research_enabled = false$/research_enabled = true/'
# (ActivityWatch/activitywatch, .github/workflows/release.yml). Keep that line at
# column 0 and byte-identical.
research_defaults = """
research_enabled = false
""".strip()


def load_config():
    config = load_config_toml("aw-watcher-window", default_config)["aw-watcher-window"]
    # Research defaults fill in only what the user's config didn't set.
    for key, value in tomlkit.parse(research_defaults).items():
        config.setdefault(key, value)
    return config


def parse_args():
    config = load_config()

    default_poll_time = config["poll_time"]
    default_exclude_title = config["exclude_title"]
    default_exclude_titles = config["exclude_titles"]
    # .get() for backward compatibility: configs loaded from older dicts (and
    # tests that mock load_config) may predate this key.
    default_exclude_apps = config.get("exclude_apps", [])
    # `exclude_apps = "1Password"` is natural TOML for a single app, but
    # `nargs='+'` would pass the string through as-is and main.py would then
    # iterate it character-by-character, never matching the intended pattern.
    if isinstance(default_exclude_apps, str):
        default_exclude_apps = [default_exclude_apps]
    default_strategy_macos = config["strategy_macos"]
    default_research_enabled = config.get("research_enabled", False)
    default_track_workspaces = config.get("track_workspaces", False)

    parser = argparse.ArgumentParser(
        description="A cross platform window watcher for Activitywatch.\nSupported on: Linux (X11), macOS and Windows."
    )
    parser.add_argument("--host", dest="host")
    parser.add_argument("--port", dest="port")
    parser.add_argument("--testing", dest="testing", action="store_true")
    parser.add_argument(
        "--exclude-title",
        dest="exclude_title",
        action="store_true",
        default=default_exclude_title,
    )
    parser.add_argument(
        "--exclude-titles",
        dest="exclude_titles",
        nargs='+',
        action="extend",
        help="Exclude window titles by name or regular expression. Can specify multiple times."
    )
    parser.add_argument(
        "--exclude-apps",
        dest="exclude_apps",
        nargs='+',
        action="extend",
        help="Exclude apps/window classes by name or regular expression — matching windows are not logged at all."
    )
    parser.add_argument("--verbose", dest="verbose", action="store_true")
    parser.add_argument(
        "--poll-time", dest="poll_time", type=float, default=default_poll_time
    )
    parser.add_argument(
        "--strategy",
        dest="strategy",
        default=default_strategy_macos,
        choices=["jxa", "applescript", "swift"],
        help="(macOS only) strategy to use for retrieving the active window",
    )
    research_group = parser.add_mutually_exclusive_group()
    research_group.add_argument(
        "--research",
        dest="research_enabled",
        action="store_true",
        default=default_research_enabled,
        help="Enable Research Edition mode: browser titles are classified into study categories, non-browser titles are dropped. Category map must be set in the config file.",
    )
    research_group.add_argument(
        "--no-research",
        dest="research_enabled",
        action="store_false",
        help="Disable Research Edition mode, even when enabled in the config file.",
    )
    workspace_group = parser.add_mutually_exclusive_group()
    workspace_group.add_argument(
        "--track-workspaces",
        dest="track_workspaces",
        action="store_true",
        default=default_track_workspaces,
        help="(Linux/X11 only) Also record which workspace is in view, by its name, in a separate bucket. Off by default: workspace names can name clients or private projects.",
    )
    workspace_group.add_argument(
        "--no-track-workspaces",
        dest="track_workspaces",
        action="store_false",
        help="Do not record workspaces, even when enabled in the config file.",
    )
    parsed_args = parser.parse_args()
    # The config values are applied here and not as argparse defaults, since
    # "extend" would add the command line patterns to them instead of replacing them
    if parsed_args.exclude_titles is None:
        parsed_args.exclude_titles = default_exclude_titles
    if parsed_args.exclude_apps is None:
        parsed_args.exclude_apps = default_exclude_apps
    if isinstance(parsed_args.exclude_titles, str):
        parsed_args.exclude_titles = [parsed_args.exclude_titles]
    elif not isinstance(parsed_args.exclude_titles, list) or not all(
        isinstance(title, str) for title in parsed_args.exclude_titles
    ):
        parser.error("exclude_titles must be a string or a list of strings")
    if isinstance(parsed_args.exclude_apps, str):
        parsed_args.exclude_apps = [parsed_args.exclude_apps]
    elif not isinstance(parsed_args.exclude_apps, list) or not all(
        isinstance(app, str) for app in parsed_args.exclude_apps
    ):
        parser.error("exclude_apps must be a string or a list of strings")
    parsed_args.research_category_map = dict(config.get("research_category_map", {}))
    parsed_args.research_app_category_map = dict(config.get("research_app_category_map", {}))
    privacy_filter_cfg = config.get("privacy_filter", [])
    # A single [aw-watcher-window.privacy_filter] table is a common TOML
    # mistake; list(mapping) would yield the keys and silently drop the rule.
    if isinstance(privacy_filter_cfg, Mapping):
        privacy_filter_cfg = [privacy_filter_cfg]
    parsed_args.privacy_filter_rules = list(privacy_filter_cfg or [])
    return parsed_args
