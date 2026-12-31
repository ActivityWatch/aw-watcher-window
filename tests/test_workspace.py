"""The opt-in workspace timeline: reading, skipping bad samples, one writer, off by default."""

import importlib
import logging
import sys
from unittest import mock

import pytest

from aw_watcher_window.exceptions import FatalError
from aw_watcher_window.workspace import (
    EVENT_TYPE,
    DesktopTimeline,
    bucket_id,
    decode_names,
    desktop_id,
    read_workspace,
    unsupported_reason,
)

watcher_main = importlib.import_module("aw_watcher_window.main")


def reader(props):
    """A root window with these properties; a callable value is called per read."""

    def read(name):
        value = props.get(name)
        return value() if callable(value) else value

    return read


def names(*labels):
    return b"".join(label.encode("utf-8") + b"\0" for label in labels)


def ewmh(current, labels, count=None):
    return {
        "_NET_CURRENT_DESKTOP": [current],
        "_NET_DESKTOP_NAMES": names(*labels),
        "_NET_NUMBER_OF_DESKTOPS": [len(labels) if count is None else count],
    }


def test_reads_the_workspace_in_view_by_name():
    data, why = read_workspace(reader(ewmh(1, ["Client A", "私用"])))
    assert why is None
    assert data == {
        "desktop_id": desktop_id("私用"),
        "desktop_name": "私用",
        "desktop_index": 1,
    }


def test_identity_is_the_name_not_the_index():
    first, _ = read_workspace(reader(ewmh(0, ["Client A", "B"])))
    moved, _ = read_workspace(reader(ewmh(1, ["B", "Client A"])))
    other, _ = read_workspace(reader(ewmh(1, ["B", "Client A"])))
    reused, _ = read_workspace(reader(ewmh(2, ["x", "y", "Client A"])))
    renamed, _ = read_workspace(reader(ewmh(0, ["Client A2", "B"])))
    assert moved is not None and other is not None
    # equal labels combine, wherever the desktop sits
    assert first["desktop_id"] == reused["desktop_id"]
    assert first["desktop_index"] != reused["desktop_index"]
    # a rename is a new group
    assert renamed["desktop_id"] != first["desktop_id"]


def test_id_is_safe_in_a_query_literal_for_any_name():
    for label in ['say "hi"', "a\\b", "x;y", "line\nbreak", "'q'", ""]:
        assert desktop_id(label).replace("-", "").replace(":", "").isalnum()


def test_an_unnamed_desktop_that_exists_is_recorded_without_a_name():
    props = ewmh(2, ["Only one"], count=3)
    data, why = read_workspace(reader(props))
    assert why is None and data["desktop_name"] == ""


@pytest.mark.parametrize(
    "props, fragment",
    [
        ({}, "_NET_CURRENT_DESKTOP"),
        ({"_NET_CURRENT_DESKTOP": [0]}, "_NET_DESKTOP_NAMES"),
        (
            {"_NET_CURRENT_DESKTOP": [0], "_NET_DESKTOP_NAMES": b"\xff\xfe\0"},
            "UTF-8",
        ),
        (ewmh(5, ["a", "b"]), "outside"),
        (ewmh(-1, ["a", "b"]), "outside"),
        (
            {"_NET_CURRENT_DESKTOP": [3], "_NET_DESKTOP_NAMES": names("a")},
            "no desktop count",
        ),
        ({"_NET_CURRENT_DESKTOP": [], "_NET_DESKTOP_NAMES": names("a")}, "_NET_CURRENT_DESKTOP"),
    ],
)
def test_malformed_or_missing_properties_skip_the_sample(props, fragment):
    data, why = read_workspace(reader(props))
    assert data is None
    assert fragment in why


def test_a_switch_between_reads_is_read_again():
    answers = iter([[0], [1], [1], [1]])
    props = ewmh(0, ["a", "b"])
    props["_NET_CURRENT_DESKTOP"] = lambda: next(answers)
    data, why = read_workspace(reader(props))
    assert why is None and data["desktop_name"] == "b"


def test_a_workspace_that_never_settles_is_skipped():
    counter = iter(range(100))
    props = ewmh(0, ["a", "b"])
    props["_NET_CURRENT_DESKTOP"] = lambda: [next(counter) % 2]
    data, why = read_workspace(reader(props))
    assert data is None and "kept changing" in why


def test_decode_names_drops_only_the_final_terminator():
    assert decode_names(names("a", "", "c")) == ["a", "", "c"]
    assert decode_names("ab\0".encode("latin1")) == ["ab"]


class FakeClient:
    client_name = "aw-watcher-window"
    client_hostname = "host"

    def __init__(self, buckets=None, down=False, create_fails=False):
        self.buckets = buckets or {}
        self.down = down
        self.create_fails = create_fails
        self.created = []
        self.beats = []
        self.last_heartbeat = {}
        self.request_queue = self

    def get_buckets(self):
        if self.down:
            raise ConnectionError("server down")
        return self.buckets

    def create_bucket(self, bid, type_, queued=False):
        self.created.append((bid, type_, queued))
        if self.create_fails and not queued:
            raise ConnectionError("cannot create")

    def heartbeat(self, bid, event, pulsetime, queued=False):
        self.beats.append((bid, event.data, pulsetime))

    def add_request(self, endpoint, data):
        # what the real client's queue is given for a chain start
        bid, _, pulse = endpoint[len("buckets/") :].partition("/heartbeat?pulsetime=")
        self.beats.append((bid, data["data"], float(pulse)))


def timeline(client, props, pulse=2.5):
    return DesktopTimeline(client, reader(props), pulse)


def test_heartbeats_go_to_their_own_bucket_with_the_poll_pulsetime():
    client = FakeClient()
    t = timeline(client, ewmh(0, ["Client A"]))
    t.poll()
    t.poll()
    # created now, and registered with the queue for a replaced server
    assert client.created == [
        (bucket_id("host"), EVENT_TYPE, False),
        (bucket_id("host"), EVENT_TYPE, True),
    ]
    assert [b[0] for b in client.beats] == [bucket_id("host")] * 2
    # the first heartbeat of a run never extends an earlier event
    assert [b[2] for b in client.beats] == [0.0, 2.5]


def test_heartbeats_further_apart_than_the_pulsetime_still_extend_the_span():
    # The window poll backs off up to 60 s on a persistent error and the workspace
    # poll goes with it: each heartbeat must still reach back to the previous one.
    now = [100.0]
    client = FakeClient()
    t = DesktopTimeline(client, reader(ewmh(0, ["Client A"])), 2.5, clock=lambda: now[0])
    for step in (0, 1.0, 4.0, 8.0, 60.0, 200.0):
        now[0] += step
        t.poll()
    pulses = [b[2] for b in client.beats]
    assert pulses[:2] == [0.0, 2.5]
    assert all(p >= gap for p, gap in zip(pulses[2:5], (4.0, 8.0, 60.0)))
    # a gap that long is a suspend or a stopped process, not a span
    assert pulses[5] == 2.5


def test_a_skipped_sample_does_not_let_the_next_extend_the_span_before_it(caplog):
    client = FakeClient()
    props = ewmh(0, ["Client A"])
    t = timeline(client, props)
    t.poll()
    good = props["_NET_DESKTOP_NAMES"]
    props["_NET_DESKTOP_NAMES"] = None
    with caplog.at_level(logging.WARNING):
        t.poll()
        t.poll()
    props["_NET_DESKTOP_NAMES"] = good
    t.poll()
    # start; the event held back is sent; the start after the gap reaches back to none
    assert [b[2] for b in client.beats] == [0.0, 2.5, 0.0]
    # said once, not on every poll
    assert sum("Skipping workspace samples" in r.message for r in caplog.records) == 1


def test_a_failing_reader_skips_samples_but_a_closed_display_is_fatal():
    client = FakeClient()

    def broken(_name):
        raise RuntimeError("boom")

    DesktopTimeline(client, broken, 1.0).poll()
    assert client.beats == []

    def closed(_name):
        raise FatalError()

    with pytest.raises(FatalError):
        DesktopTimeline(client, closed, 1.0).poll()


def test_another_writer_for_this_host_turns_tracking_off(caplog):
    other = {
        "aw-watcher-desktop_host": {
            "type": EVENT_TYPE,
            "hostname": "host",
            "client": "some-other-watcher",
        }
    }
    client = FakeClient(other)
    t = timeline(client, ewmh(0, ["Client A"]))
    with caplog.at_level(logging.ERROR):
        t.poll()
        t.poll()
    assert client.beats == [] and client.created == []
    assert t.disabled
    assert "already records the desktop" in caplog.text


def test_a_bucket_of_our_name_with_another_type_turns_tracking_off(caplog):
    other = {bucket_id("host"): {"type": "currentwindow", "client": "x", "hostname": "host"}}
    client = FakeClient(other)
    t = timeline(client, ewmh(0, ["a"]))
    with caplog.at_level(logging.ERROR):
        t.poll()
    assert t.disabled and client.beats == [] and client.created == []


def test_our_own_bucket_and_other_hosts_are_not_a_collision():
    buckets = {
        "aw-watcher-desktop_host": {
            "type": EVENT_TYPE,
            "hostname": "host",
            "client": "aw-watcher-window",
        },
        "aw-watcher-desktop_other": {
            "type": EVENT_TYPE,
            "hostname": "other",
            "client": "some-other-watcher",
        },
    }
    client = FakeClient(buckets)
    timeline(client, ewmh(0, ["a"])).poll()
    assert len(client.beats) == 1


def test_no_heartbeat_goes_out_if_the_bucket_cannot_be_created():
    client = FakeClient(create_fails=True)
    t = timeline(client, ewmh(0, ["a"]))
    t.poll()
    assert client.beats == [] and not t.disabled


def test_an_existing_bucket_of_ours_is_not_created_again():
    own = {"aw-watcher-desktop_host": {"type": EVENT_TYPE, "hostname": "host", "client": "aw-watcher-window"}}
    client = FakeClient(own)
    timeline(client, ewmh(0, ["a"])).poll()
    assert client.created == [("aw-watcher-desktop_host", EVENT_TYPE, True)]


def test_nothing_is_sent_until_the_server_can_be_asked():
    client = FakeClient(down=True)
    t = timeline(client, ewmh(0, ["a"]))
    t.poll()
    assert client.beats == [] and not t.disabled
    client.down = False
    t.poll()
    assert len(client.beats) == 1


@pytest.mark.parametrize(
    "platform, research, env, fragment",
    [
        ("darwin", False, {}, "Linux"),
        ("win32", False, {}, "Linux"),
        ("linux", True, {}, "Research"),
        ("linux", False, {"XDG_SESSION_TYPE": "wayland"}, "Wayland"),
        ("linux", False, {"WAYLAND_DISPLAY": "wayland-0"}, "Wayland"),
    ],
)
def test_unsupported_environments_say_so(platform, research, env, fragment):
    assert fragment in unsupported_reason(platform, research, env)


def test_x11_without_research_is_supported():
    assert unsupported_reason("linux", False, {"XDG_SESSION_TYPE": "x11"}) is None


def run_loop(timeline_obj, polls=2):
    """Run heartbeat_loop for a few polls; the window side is a plain window."""
    sleeps = []

    def stop_after(_):
        sleeps.append(1)
        if len(sleeps) >= polls:
            raise KeyboardInterrupt

    client = FakeClient()
    with mock.patch.object(watcher_main, "get_current_window", return_value=None), mock.patch.object(
        watcher_main, "sleep", side_effect=stop_after
    ), mock.patch("os.getppid", return_value=2):
        with pytest.raises(KeyboardInterrupt):
            watcher_main.heartbeat_loop(
                client, "aw-watcher-window_host", 1.0, None, desktop_timeline=timeline_obj
            )


def test_the_workspace_is_sampled_with_no_focused_window():
    client = FakeClient()
    t = timeline(client, ewmh(0, ["Client A"]))
    run_loop(t, polls=3)
    assert len(client.beats) == 3


def test_a_persistent_window_error_does_not_split_the_workspace_span():
    # heartbeat_loop as it runs when get_current_window keeps raising: the extra
    # backoff sleeps stretch the workspace polls apart, growing to 60 s.
    now = [1000.0]
    seen = []

    def fake_sleep(secs):
        now[0] += secs
        seen.append(secs)
        if len(seen) >= 400:
            raise KeyboardInterrupt

    client = FakeClient()
    t = DesktopTimeline(client, reader(ewmh(0, ["Client A"])), 2.5, clock=lambda: now[0])
    with mock.patch.object(
        watcher_main, "get_current_window", side_effect=ValueError("bad window")
    ), mock.patch.object(watcher_main, "sleep", side_effect=fake_sleep), mock.patch(
        "os.getppid", return_value=2
    ):
        with pytest.raises(KeyboardInterrupt):
            watcher_main.heartbeat_loop(
                client, "aw-watcher-window_host", 1.0, None, desktop_timeline=t
            )
    # gap before each heartbeat after the first
    assert max(b[2] for b in client.beats) > 30  # reached back over the 60 s backoff
    assert all(b[2] > 0 for b in client.beats[1:])


def parse_with(monkeypatch, config, *argv):
    """parse_args with a fixed config, so a user's own config file cannot matter."""
    from aw_watcher_window import config as config_module

    base = {"exclude_title": False, "exclude_titles": [], "poll_time": 1.0, "strategy_macos": "swift"}
    monkeypatch.setattr(config_module, "load_config", lambda: {**base, **config})
    monkeypatch.setattr(sys, "argv", ["aw-watcher-window", *argv])
    return config_module.parse_args()


def test_workspace_tracking_is_off_unless_asked_for(monkeypatch):
    assert parse_with(monkeypatch, {}).track_workspaces is False
    assert parse_with(monkeypatch, {}, "--track-workspaces").track_workspaces is True


def test_the_config_file_turns_it_on_and_the_flag_overrides_it(monkeypatch):
    on = {"track_workspaces": True}
    assert parse_with(monkeypatch, on).track_workspaces is True
    assert parse_with(monkeypatch, on, "--no-track-workspaces").track_workspaces is False


def test_the_two_flags_exclude_each_other(monkeypatch):
    with pytest.raises(SystemExit):
        parse_with(monkeypatch, {}, "--track-workspaces", "--no-track-workspaces")


def test_the_x_connection_is_not_opened_until_the_first_sample():
    import subprocess

    code = (
        "import sys, aw_watcher_window.main, aw_watcher_window.workspace;"
        "sys.exit('aw_watcher_window.xlib' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


class QueueRecorder:
    def __init__(self):
        self.requests = []

    def add_request(self, endpoint, data):
        self.requests.append((endpoint, data))

    def register_bucket(self, *args):
        pass


def test_a_skipped_sample_splits_the_span_on_the_server_with_the_real_client(
    monkeypatch, tmp_path
):
    """
    The real aw_client holds an event back and sends it with the pulsetime of a later
    call, so a pulsetime of 0 on the first heartbeat after a gap is not enough: replay
    what it queues the way aw-server merges it.
    """
    from datetime import datetime, timedelta, timezone

    from aw_client import ActivityWatchClient
    from aw_core.models import Event
    from aw_transform import heartbeat_merge

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    class Client(ActivityWatchClient):
        def get_buckets(self):
            return {}

        def create_bucket(self, *args, **kwargs):
            pass

    client = Client("aw-watcher-window", testing=True)
    client.request_queue = queue = QueueRecorder()
    client.client_hostname = "host"

    t0 = datetime(2026, 12, 31, 8, 0, 0, tzinfo=timezone.utc)
    now = [0.0]

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return t0 + timedelta(seconds=now[0])

    monkeypatch.setattr("aw_watcher_window.workspace.datetime", FakeDatetime)
    props = ewmh(0, ["Client A", "Client B"])
    t = DesktopTimeline(client, reader(props), 2.5, clock=lambda: now[0])
    good = props["_NET_DESKTOP_NAMES"]
    for second in range(0, 8):
        now[0] = float(second)
        # a skipped sample at 2, then the same workspace again from 3 to 5
        props["_NET_DESKTOP_NAMES"] = None if second == 2 else good
        # the workspace changes at 6, which makes the client send what it holds
        props["_NET_CURRENT_DESKTOP"] = [1 if second >= 6 else 0]
        t.poll()

    server = []
    for endpoint, data in queue.requests:
        pulse = float(endpoint.partition("pulsetime=")[2])
        event = Event(**data)
        merged = heartbeat_merge(server[-1], event, pulse) if server else None
        if merged:
            server[-1] = merged
        else:
            server.append(event)

    spans = [
        (e.data["desktop_name"], e.timestamp.second, e.duration.total_seconds())
        for e in server
    ]
    # Client A is seen 0-1 and 3-5; the sample at 2 is unknown, so no span covers it
    assert spans[:2] == [("Client A", 0, 1.0), ("Client A", 3, 2.0)]
