import re

import aw_watcher_window.main as main_module
from aw_watcher_window.privacy_filter import compile_privacy_rules
from aw_watcher_window.title_churn import TitleChurnLimiter


def _run_heartbeat_loop(monkeypatch, windows, **kwargs):
    heartbeats = []
    pending = list(windows)

    class FakeClient:
        def heartbeat(self, *args, **kw):
            heartbeats.append(args[1])

    def fake_get_current_window(_strategy):
        if pending:
            return pending.pop(0)
        raise main_module.FatalError("done")

    monkeypatch.setattr(main_module, "get_current_window", fake_get_current_window)
    monkeypatch.setattr(main_module, "sleep", lambda *_: None)
    main_module.heartbeat_loop(
        FakeClient(), "bucket", poll_time=1.0, strategy="swift", **kwargs
    )
    return heartbeats, None


def _run(frames, period):
    """Feed (app, title) frames `period` seconds apart; return what gets recorded."""
    limiter = TitleChurnLimiter()
    recorded = []
    for i, (app, title) in enumerate(frames):
        out = limiter.filter({"app": app, "title": title}, True, i * period)
        recorded.append((out["app"], out["title"]))
    return recorded


def _changes(recorded):
    return sum(1 for a, b in zip(recorded, recorded[1:]) if a != b)


def test_spinner_ten_frames_a_second_is_bounded():
    frames = [("term", f"frame {i}") for i in range(10 * 3600)]  # one hour at 10 Hz
    # 30 changes go through, then one per 10 s: about 390 an hour, not 36,000.
    assert _changes(_run(frames, 0.1)) <= 30 + 360 + 2


def test_fps_counter_once_a_second_is_bounded():
    frames = [("Cemu", f"Cemu - FPS: {59 + i % 7}.{i % 10}") for i in range(3600)]
    recorded = _run(frames, 1.0)
    assert _changes(recorded) <= 30 + 360 + 2
    # Its time stays on the app throughout.
    assert {app for app, _ in recorded} == {"Cemu"}


def test_quickly_going_through_files_loses_nothing():
    # One file every 2.5 s for two minutes: 24 switches a minute, 48 in all.
    frames = [("vim", f"file{i}.py") for i in range(48)]
    assert _run(frames, 2.5) == frames


def test_a_burst_of_tab_switches_loses_nothing():
    # 25 tabs one a second: busy, but under the limit.
    frames = [("firefox", f"tab {i}") for i in range(25)]
    assert _run(frames, 1.0) == frames


def test_an_app_change_is_never_held():
    limiter = TitleChurnLimiter()
    for i in range(200):
        limiter.filter({"app": "Cemu", "title": f"fps {i}"}, True, i * 0.5)
    out = limiter.filter({"app": "Slack", "title": "general"}, True, 100.0)
    assert out == {"app": "Slack", "title": "general"}


def test_the_current_title_is_recorded_when_the_churn_stops():
    limiter = TitleChurnLimiter()
    t = 0.0
    for i in range(120):
        limiter.filter({"app": "Cemu", "title": f"fps {i}"}, True, t)
        t += 0.5
    # The title holds still from here on; it is recorded within one interval.
    seen_at = None
    for step in range(1, 40):
        t += 0.5
        out = limiter.filter({"app": "Cemu", "title": "Cemu - paused"}, True, t)
        if out["title"] == "Cemu - paused":
            seen_at = step * 0.5
            break
    assert seen_at is not None and seen_at <= 10.0


def test_held_title_keeps_the_time_on_the_last_recorded_title():
    limiter = TitleChurnLimiter()
    outs = [
        limiter.filter({"app": "Cemu", "title": f"fps {i}"}, True, i * 0.1)
        for i in range(400)
    ]
    # The 30 changes are let through, then churn starts (one poll per 0.1 s).
    recorded_at = max(i for i, o in enumerate(outs) if o["title"] == f"fps {i}")
    assert recorded_at < 399
    # A held poll returns the title recorded last, not the newest one it was given.
    held = limiter.filter({"app": "Cemu", "title": "fps newest"}, True, 400 * 0.1)
    assert held["title"] == outs[recorded_at]["title"] != "fps newest"
    assert held == {"app": "Cemu", "title": outs[recorded_at]["title"]}


def test_the_history_of_changes_has_an_upper_limit():
    limiter = TitleChurnLimiter()
    for i in range(5000):
        limiter.filter({"app": "Cemu", "title": f"fps {i}"}, True, i * 0.01)
    assert len(limiter._changes["Cemu"]) <= limiter.max_changes + 1


def test_a_title_a_rule_replaced_is_not_held():
    limiter = TitleChurnLimiter()
    for i in range(200):
        limiter.filter({"app": "Cemu", "title": f"fps {i}"}, True, i * 0.1)
    # Switch to an excluded window of the same app, and back.
    out = limiter.filter({"app": "Cemu", "title": "excluded"}, False, 20.05)
    assert out["title"] == "excluded"
    out = limiter.filter({"app": "Cemu", "title": "fps 999"}, True, 20.15)
    assert out["title"] == "fps 999"


def test_loop_sends_the_held_title_and_still_applies_exclusions(monkeypatch):
    clock = iter(i * 0.1 for i in range(10_000))
    monkeypatch.setattr(main_module, "monotonic", lambda: next(clock))
    windows = [{"app": "Cemu", "title": f"fps {i}"} for i in range(200)]
    windows.append({"app": "Cemu", "title": "secret project"})
    windows.append({"app": "Cemu", "title": "fps 9000"})
    heartbeats, _ = _run_heartbeat_loop(
        monkeypatch, windows, exclude_titles=[re.compile("secret")]
    )
    titles = [h.data["title"] for h in heartbeats]
    assert len(heartbeats) == len(windows)
    assert len(set(titles)) < 60
    # The excluded title was seen by the rule, not held back behind an older title.
    assert titles[-2] == "excluded"
    assert titles[-1] == "fps 9000"


def test_a_changed_url_is_never_held():
    # A ticker tab keeps its title changing; going to another page is a real switch.
    limiter = TitleChurnLimiter()
    for i in range(200):
        limiter.filter(
            {"app": "Chrome", "title": f"Ticker {i}", "url": "https://a.example/"},
            True,
            i * 0.1,
        )
    other = {"app": "Chrome", "title": "Ticker 500", "url": "https://b.example/"}
    assert limiter.filter(other, True, 20.05) == other


def test_the_new_pages_title_is_not_held_after_a_url_change():
    # Browsers often report the new URL while the old page's title is still there.
    # That heartbeat is admitted for its URL and restarts the interval; the page's
    # own title a second later must not inherit the old page's churn.
    limiter = TitleChurnLimiter()
    for i in range(120):
        limiter.filter(
            {"app": "Chrome", "title": f"Ticker {i}", "url": "https://a.example/"},
            True,
            float(i),
        )
    old_title = {"app": "Chrome", "title": "Ticker 119", "url": "https://b.example/"}
    assert limiter.filter(old_title, True, 120.0) == old_title
    real = {"app": "Chrome", "title": "Page B", "url": "https://b.example/"}
    assert limiter.filter(real, True, 121.0) == real


def test_the_new_pages_title_is_not_held_after_a_url_change_through_another_app():
    # A link opened from Slack: the browser was not the last window, so the URL
    # change can only be seen against the URL the browser had last.
    limiter = TitleChurnLimiter()
    for i in range(120):
        limiter.filter(
            {"app": "Chrome", "title": f"Ticker {i}", "url": "https://a.example/"},
            True,
            float(i),
        )
    slack = {"app": "Slack", "title": "general", "url": None}
    assert limiter.filter(slack, True, 125.0) == slack
    old_title = {"app": "Chrome", "title": "Ticker 119", "url": "https://b.example/"}
    assert limiter.filter(old_title, True, 126.0) == old_title
    real = {"app": "Chrome", "title": "Page B", "url": "https://b.example/"}
    assert limiter.filter(real, True, 127.0) == real


def test_the_new_pages_title_is_not_held_after_a_reset_and_a_url_change():
    limiter = TitleChurnLimiter()
    for i in range(120):
        limiter.filter(
            {"app": "Chrome", "title": f"Ticker {i}", "url": "https://a.example/"},
            True,
            float(i),
        )
    limiter.reset()
    old_title = {"app": "Chrome", "title": "Ticker 119", "url": "https://b.example/"}
    assert limiter.filter(old_title, True, 125.0) == old_title
    real = {"app": "Chrome", "title": "Page B", "url": "https://b.example/"}
    assert limiter.filter(real, True, 126.0) == real


def test_loop_keeps_churn_limiting_when_a_rewrite_rule_only_trims_the_title(monkeypatch):
    # The rewrite keeps the counter, so the title still changes every poll.
    clock = iter(i * 1.0 for i in range(10_000))
    monkeypatch.setattr(main_module, "monotonic", lambda: next(clock))
    windows = [{"app": "Cemu", "title": f"Cemu (beta) - FPS {i}"} for i in range(3600)]
    rules = compile_privacy_rules(
        [{"pattern": r" \(beta\)", "field": "title", "action": "rewrite", "replacement": ""}]
    )
    heartbeats, _ = _run_heartbeat_loop(monkeypatch, windows, privacy_filter_rules=rules)
    titles = [h.data["title"] for h in heartbeats]
    assert all("(beta)" not in t for t in titles)
    # An hour at one title a second: 30, then one per 10 s.
    assert len(set(titles)) <= 30 + 360 + 2


def test_loop_never_holds_a_redacted_title(monkeypatch):
    clock = iter(i * 0.1 for i in range(10_000))
    monkeypatch.setattr(main_module, "monotonic", lambda: next(clock))
    windows = [{"app": "Cemu", "title": f"fps {i}"} for i in range(200)]
    windows.append({"app": "Cemu", "title": "secret project"})
    windows.append({"app": "Cemu", "title": "fps 9000"})
    rules = compile_privacy_rules(
        [{"pattern": "secret", "field": "title", "action": "redact", "replacement": "hidden"}]
    )
    heartbeats, _ = _run_heartbeat_loop(monkeypatch, windows, privacy_filter_rules=rules)
    titles = [h.data["title"] for h in heartbeats]
    assert titles[-2:] == ["hidden", "fps 9000"]


def test_a_still_title_is_recorded_within_an_interval_of_the_next_poll():
    # With the default 1 s poll a held title is re-read every second, so it lands
    # at most one poll after the interval is over.
    for offset in (0.0, 0.3, 0.9):
        probe = TitleChurnLimiter()
        for i in range(200):
            probe.filter({"app": "Cemu", "title": f"fps {i}"}, True, i * 0.1)
        t = 20.0 + offset
        while probe.filter({"app": "Cemu", "title": "paused"}, True, t)["title"] != "paused":
            t += 1.0
        assert t - 20.0 <= 10.0 + 1.0
