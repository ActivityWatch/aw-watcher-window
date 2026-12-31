"""The report, run through the real aw-query engine on an in-memory datastore."""

from datetime import datetime, timedelta, timezone

import pytest
from aw_core import Event
from aw_datastore import Datastore
from aw_datastore.storages import MemoryStorage
from aw_query import query as run_query

from aw_watcher_window.workspace import bucket_id, desktop_id
from aw_watcher_window.workspace_report import (
    build_report,
    find_bucket,
    format_report,
    _literal,
)

START = datetime(2026, 12, 31, tzinfo=timezone.utc)
END = START + timedelta(seconds=120)
HOST = "host"


def as_the_server_sends_it(value):
    """The HTTP client gets JSON: events as dicts, durations in seconds."""
    if isinstance(value, Event):
        return value.to_json_dict()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, dict):
        return {k: as_the_server_sends_it(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_the_server_sends_it(v) for v in value]
    return value


class DatastoreClient:
    """Just enough of ActivityWatchClient to run a report: buckets and queries."""

    def __init__(self):
        self.ds = Datastore(MemoryStorage, testing=True)

    def add(self, bid, type_, spans, hostname=HOST):
        self.ds.create_bucket(bid, type_, "test", hostname)
        for seconds, duration, data in spans:
            self.ds[bid].insert(
                Event(timestamp=START + timedelta(seconds=seconds), duration=duration, data=data)
            )

    def get_buckets(self):
        return {bid: dict(b) for bid, b in self.ds.buckets().items()}

    def query(self, text, periods):
        return [
            as_the_server_sends_it(run_query("report", text, start, end, self.ds))
            for start, end in periods
        ]


def populated(afk=True, window=True):
    client = DatastoreClient()
    work, home = "Client A", "私用"
    client.add(
        bucket_id(HOST),
        "current-desktop",
        [
            (0, 60, {"desktop_id": desktop_id(work), "desktop_name": work, "desktop_index": 0}),
            (60, 60, {"desktop_id": desktop_id(home), "desktop_name": home, "desktop_index": 1}),
        ],
    )
    if afk:
        client.add(
            f"aw-watcher-afk_{HOST}",
            "afkstatus",
            [
                (0, 45, {"status": "not-afk"}),
                (45, 30, {"status": "afk"}),
                (75, 45, {"status": "not-afk"}),
            ],
        )
    if window:
        client.add(
            f"aw-watcher-window_{HOST}",
            "currentwindow",
            [(0, 120, {"app": "editor", "title": "same title"})],
        )
    return client


def by_name(report):
    return {w.name: w for w in report.workspaces}


def test_active_time_is_the_not_afk_part_of_each_workspace():
    report = build_report(populated(), HOST, START, END)
    w = by_name(report)
    assert (w["Client A"].on_workspace, w["Client A"].active) == (60, 45)
    assert (w["私用"].on_workspace, w["私用"].active) == (60, 45)
    assert w["Client A"].apps == [("editor", 45)]
    assert report.active_unavailable is None


def test_one_workspace_by_name():
    report = build_report(populated(), HOST, START, END, workspace="私用")
    assert [w.name for w in report.workspaces] == ["私用"]


def test_a_workspace_name_cannot_add_lines_or_escape_codes_to_the_report():
    report = build_report(populated(), HOST, START, END)
    report.workspaces[0].name = "Client A\nClient B\x1b[2J"
    text = format_report(report)
    report.workspaces[0].apps = [("ed\x1b[2Jitor", 5.0)]
    text = format_report(report)
    assert "\x1b" not in text
    assert "Client A\\nClient B\\x1b[2J" in text
    assert len(text.splitlines()) == len(format_report(build_report(populated(), HOST, START, END)).splitlines())


def test_without_an_afk_bucket_active_time_is_unavailable_not_the_raw_duration():
    report = build_report(populated(afk=False), HOST, START, END)
    assert all(w.active is None for w in report.workspaces)
    assert "no afkstatus bucket" in report.active_unavailable
    text = format_report(report)
    assert "unavailable" in text and "0:01:00" in text


def test_an_afk_bucket_that_covers_nothing_is_unavailable_not_zero():
    client = populated(afk=False)
    client.add(
        f"aw-watcher-afk_{HOST}",
        "afkstatus",
        [(1000, 10, {"status": "not-afk"})],  # outside the period
    )
    report = build_report(client, HOST, START, END)
    assert all(w.active is None for w in report.workspaces)
    assert "recorded nothing" in report.active_unavailable


def test_without_window_events_active_time_still_comes_out():
    report = build_report(populated(window=False), HOST, START, END)
    w = by_name(report)["Client A"]
    assert (w.active, w.apps) == (45, [])
    assert report.apps_unavailable


def test_no_timeline_is_an_error_that_says_how_to_get_one():
    with pytest.raises(SystemExit, match="--track-workspaces"):
        build_report(populated().__class__(), HOST, START, END)


def test_two_afk_buckets_for_one_host_are_not_guessed_between():
    client = populated()
    client.add("aw-watcher-afk_other-name", "afkstatus", [(0, 120, {"status": "not-afk"})])
    report = build_report(client, HOST, START, END)
    assert all(w.active is None for w in report.workspaces)
    assert "several afkstatus buckets" in report.active_unavailable
    pinned = build_report(client, HOST, START, END, afk_bucket=f"aw-watcher-afk_{HOST}")
    assert by_name(pinned)["Client A"].active == 45


def test_buckets_are_found_by_what_they_are_not_by_assembling_an_id():
    buckets = {
        "aw-watcher-afk_host-synced-from-host": {"type": "afkstatus", "hostname": "host"},
        "aw-watcher-afk_elsewhere": {"type": "afkstatus", "hostname": "elsewhere"},
    }
    assert find_bucket(buckets, "afkstatus", "host", None) == (
        "aw-watcher-afk_host-synced-from-host",
        None,
    )


@pytest.mark.parametrize("value", ['a"b', "a\\b", "a;b", "a\nb", "a'b", ""])
def test_nothing_the_query_language_cannot_hold_is_put_in_a_query(value):
    with pytest.raises(ValueError):
        _literal(value)


def test_a_name_with_odd_characters_still_reports():
    client = DatastoreClient()
    odd = 'say "hi"; \\ \n'
    client.add(
        bucket_id(HOST),
        "current-desktop",
        [(0, 60, {"desktop_id": desktop_id(odd), "desktop_name": odd, "desktop_index": 0})],
    )
    client.add(f"aw-watcher-afk_{HOST}", "afkstatus", [(0, 120, {"status": "not-afk"})])
    report = build_report(client, HOST, START, END)
    assert report.workspaces[0].name == odd and report.workspaces[0].active == 60


def test_afk_data_elsewhere_in_the_period_does_not_make_a_workspace_measured():
    client = populated(afk=False)
    # AFK observations exist for the first workspace only
    client.add(f"aw-watcher-afk_{HOST}", "afkstatus", [(0, 60, {"status": "not-afk"})])
    report = build_report(client, HOST, START, END)
    w = by_name(report)
    assert w["Client A"].active == 60
    assert w["私用"].active is None  # not 0: nobody observed it
    text = format_report(report)
    assert "unavailable where the AFK watcher recorded nothing" in text


def test_partial_afk_coverage_is_marked():
    client = populated(afk=False)
    client.add(f"aw-watcher-afk_{HOST}", "afkstatus", [(0, 30, {"status": "not-afk"})])
    report = build_report(client, HOST, START, END)
    w = by_name(report)["Client A"]
    assert (w.active, w.afk_covered) == (30, 30)
    assert "0:00:30*" in format_report(report)


def test_a_timeline_under_another_id_is_found_by_type_and_host():
    client = DatastoreClient()
    client.add(
        "aw-watcher-desktop_host-synced-from-host",
        "current-desktop",
        [(0, 60, {"desktop_id": desktop_id("a"), "desktop_name": "a", "desktop_index": 0})],
    )
    client.add(f"aw-watcher-afk_{HOST}", "afkstatus", [(0, 120, {"status": "not-afk"})])
    report = build_report(client, HOST, START, END)
    assert report.workspaces[0].name == "a"


def test_two_timelines_for_a_host_are_not_guessed_between():
    client = populated()
    client.add("aw-watcher-desktop_other-id", "current-desktop", [])
    with pytest.raises(SystemExit, match="several current-desktop buckets"):
        build_report(client, HOST, START, END)
    report = build_report(client, HOST, START, END, desktop_bucket=bucket_id(HOST))
    assert len(report.workspaces) == 2
