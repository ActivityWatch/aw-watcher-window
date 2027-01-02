"""
Time per named workspace, from the timeline written with --track-workspaces.

    python -m aw_watcher_window.workspace_report [--days N] [--workspace NAME]

Two numbers are kept apart. "On workspace" is how long the workspace was in view.
"Active" is the part of that during which the same host's AFK watcher said
not-afk; it is the only one that says anything about work. When there is no AFK
data the active time is reported as unavailable, never as the raw duration and
never as zero.

The intersection is done by the server's query engine, so it is the same one
the web UI and other queries use.
"""

import argparse
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from aw_client import ActivityWatchClient

from .workspace import EVENT_TYPE, desktop_id

# aw-query string literals only know \" as an escape, so anything else is refused
# rather than risking a literal that means something other than what was meant.
_UNSAFE = set("\"'\\;\n\r")


def _literal(value: str) -> str:
    if not value or _UNSAFE & set(value):
        raise ValueError(f"{value!r} cannot be written as a query string")
    return f'"{value}"'


@dataclass
class WorkspaceTime:
    name: str
    on_workspace: float
    active: Optional[float] = None
    afk_covered: Optional[float] = None
    apps: List[Tuple[str, float]] = field(default_factory=list)


@dataclass
class Report:
    workspaces: List[WorkspaceTime]
    active_unavailable: Optional[str] = None
    apps_unavailable: Optional[str] = None


def find_bucket(
    buckets: Dict[str, dict], type_: str, hostname: str, override: Optional[str]
) -> Tuple[Optional[str], Optional[str]]:
    """
    (bucket id, None), or (None, why not). Looked up by what a bucket is and whose it
    is, not by assembling its id from the hostname: a synced bucket is named differently.
    """
    if override:
        if override not in buckets:
            return None, f"bucket {override} does not exist"
        return override, None
    found = [
        bid
        for bid, b in buckets.items()
        if b.get("type") == type_ and b.get("hostname") == hostname
    ]
    if not found:
        return None, f"no {type_} bucket for host {hostname}"
    if len(found) > 1:
        return None, f"several {type_} buckets for host {hostname} ({', '.join(sorted(found))}); pass one"
    return found[0], None


def build_report(
    client,
    hostname: str,
    start: datetime,
    end: datetime,
    workspace: Optional[str] = None,
    afk_bucket: Optional[str] = None,
    window_bucket: Optional[str] = None,
    desktop_bucket: Optional[str] = None,
) -> Report:
    buckets = client.get_buckets()
    desktop, desktop_why = find_bucket(buckets, EVENT_TYPE, hostname, desktop_bucket)
    if desktop is None:
        raise SystemExit(
            f"No workspace timeline: {desktop_why}. "
            "Start aw-watcher-window with --track-workspaces."
        )
    afk, afk_why = find_bucket(buckets, "afkstatus", hostname, afk_bucket)
    win, win_why = find_bucket(buckets, "currentwindow", hostname, window_bucket)
    period = [(start, end)]

    head = f"desktops = query_bucket({_literal(desktop)});\n"
    afk_part = ""
    if afk:
        afk_part = f"afk = query_bucket({_literal(afk)});\n"
    listing = (
        head
        + afk_part
        + 'RETURN = {"workspaces": merge_events_by_keys(desktops, ["desktop_id", "desktop_name"])'
        + (', "afk_covered": sum_durations(afk)' if afk else "")
        + "};"
    )
    listed = client.query(listing, period)[0]
    rows = []
    for event in listed["workspaces"]:
        data = event["data"]
        if workspace is not None and data["desktop_id"] != desktop_id(workspace):
            continue
        rows.append((data["desktop_id"], data["desktop_name"], float(event["duration"])))

    active_why = afk_why
    if afk and not listed.get("afk_covered"):
        afk, active_why = None, "the AFK watcher recorded nothing in this period"
    report = Report(
        [WorkspaceTime(name, dur) for _, name, dur in rows],
        active_unavailable=active_why,
        apps_unavailable=win_why,
    )
    if not afk:
        return report

    for (did, _, _), entry in zip(rows, report.workspaces):
        query = (
            head
            + f'desktops = filter_keyvals(desktops, "desktop_id", [{_literal(did)}]);\n'
            + f"afk = query_bucket({_literal(afk)});\n"
            + 'not_afk = filter_keyvals(afk, "status", ["not-afk"]);\n'
            + "active = filter_period_intersect(desktops, not_afk);\n"
            + "seen = filter_period_intersect(desktops, afk);\n"
        )
        if win:
            query += (
                f"windows = query_bucket({_literal(win)});\n"
                "windows = filter_period_intersect(windows, active);\n"
                'apps = sort_by_duration(merge_events_by_keys(windows, ["app"]));\n'
            )
            apps = '"apps": apps'
        else:
            apps = '"apps": []'
        query += (
            'RETURN = {"active": sum_durations(active), '
            f'"afk_covered": sum_durations(seen), {apps}}};'
        )
        result = client.query(query, period)[0]
        entry.afk_covered = float(result["afk_covered"])
        # AFK observations elsewhere in the period say nothing about this workspace.
        if entry.afk_covered <= 0:
            continue
        entry.active = float(result["active"])
        entry.apps = [(e["data"]["app"], float(e["duration"])) for e in result["apps"]]
    return report


def _hms(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _printable(name: str) -> str:
    """A workspace name for a terminal: control characters shown, not obeyed."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in name)


def format_report(report: Report, top_apps: int = 3) -> str:
    lines = [f"{'workspace':<28} {'on workspace':>12} {'active':>12}"]
    partial = False
    for w in sorted(report.workspaces, key=lambda w: -w.on_workspace):
        shown = _printable(w.name) or "(unnamed)"
        active = _hms(w.active) if w.active is not None else "unavailable"
        if (
            w.active is not None
            and w.afk_covered is not None
            and w.afk_covered < w.on_workspace - 1
        ):
            active += "*"
            partial = True
        lines.append(f"{shown:<28} {_hms(w.on_workspace):>12} {active:>12}")
        for app, seconds in w.apps[:top_apps]:
            lines.append(f"    {_printable(app):<24} {_hms(seconds):>12}")
    if not report.workspaces:
        lines.append("(no workspace time in this period)")
    if report.active_unavailable:
        lines.append(f"Active time unavailable: {report.active_unavailable}.")
    if report.apps_unavailable and report.active_unavailable is None:
        lines.append(f"App breakdown unavailable: {report.apps_unavailable}.")
    lines.append(
        "On workspace is how long it was in view; active is the not-afk part of that."
    )
    if any(
        w.active is None for w in report.workspaces
    ) and report.active_unavailable is None:
        lines.append("Active time unavailable where the AFK watcher recorded nothing.")
    if partial:
        lines.append("* The AFK watcher covers only part of this time; active is what it covered.")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", dest="host")
    parser.add_argument("--port", dest="port")
    parser.add_argument("--testing", action="store_true")
    parser.add_argument("--hostname", help="Report this host's buckets (default: this host)")
    parser.add_argument("--days", type=float, default=1.0, help="Look back this many days")
    parser.add_argument("--workspace", help="Only this workspace, by name")
    parser.add_argument("--desktop-bucket")
    parser.add_argument("--afk-bucket")
    parser.add_argument("--window-bucket")
    args = parser.parse_args(argv)
    client = ActivityWatchClient(
        "aw-watcher-window-report", host=args.host, port=args.port, testing=args.testing
    )
    end = datetime.now(timezone.utc)
    report = build_report(
        client,
        args.hostname or client.client_hostname,
        end - timedelta(days=args.days),
        end,
        workspace=args.workspace,
        afk_bucket=args.afk_bucket,
        window_bucket=args.window_bucket,
        desktop_bucket=args.desktop_bucket,
    )
    print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
