"""Guard privacy and delivery wiring that must survive the Swift refactor.

The native helper is compiled and its state tests run on macOS CI. These
source-level checks also run on Linux, where Cocoa is unavailable.
"""

from pathlib import Path


SOURCE = (Path(__file__).parents[1] / "aw_watcher_window" / "macos.swift").read_text()


def test_app_exclusion_precedes_context_and_heartbeat_delivery():
    emit = SOURCE.split("  func emitHeartbeat(", 1)[1].split("  deinit", 1)[0]
    exclusion = emit.index("if appShouldBeExcluded(applicationName)")
    drop = emit.index("heartbeatSender.dropForExclusion()", exclusion)
    early_return = emit.index("return", drop)
    assert exclusion < drop < early_return < emit.index("AXUIElementCopyAttributeValue")
    assert early_return < emit.index("SBApplication.init")
    assert early_return < emit.index("sendHeartbeat(Heartbeat(")


def test_heartbeat_delivery_still_uses_master_queue():
    send = SOURCE.split("func sendHeartbeat(_ heartbeat: Heartbeat)", 1)[1]
    send = send.split("func sendHeartbeatSingle", 1)[0]
    assert "heartbeatSender.enqueue(heartbeat)" in send
    assert "final class HeartbeatSender" in SOURCE
    assert "var oldHeartbeat" not in SOURCE
    assert "try await createBucket()" in SOURCE


def test_focus_events_schedule_settle_rereads():
    """Both the activation and the focused-window callbacks must re-read the
    foreground window shortly after, not only on the 10 s poll (#183)."""
    activation = SOURCE.split("@objc func focusedAppChanged(", 1)[1].split("  func scheduleSettleReads", 1)[0]
    assert "scheduleSettleReads()" in activation
    focus = SOURCE.split("if notification == kAXFocusedWindowChangedNotification as CFString {", 1)[1]
    focus = focus.split("} else if", 1)[0]
    assert "refreshFocusedWindow(for: application)" in focus
    assert "scheduleSettleReads()" in focus
    settle = SOURCE.split("func scheduleSettleReads()", 1)[1].split("  func reconcileCurrentForegroundApp", 1)[0]
    assert "settleGeneration" in settle and "focusSettleDelays" in settle
    # Only the two external focus callbacks may schedule re-reads. Checking
    # every call site also covers refresh/update/emit on the settle path.
    assert SOURCE.count("scheduleSettleReads()") == 3  # declaration + two calls


def test_heartbeat_rate_limit_preserves_changed_data():
    enqueue = SOURCE.split("func enqueue(_ heartbeat: Heartbeat)", 1)[1]
    enqueue = enqueue.split("func dropForExclusion()", 1)[0]
    assert "last.data == heartbeat.data" in enqueue
    assert "heartbeat.timestamp.timeIntervalSince(last.timestamp) <= 0.5" in enqueue
    assert enqueue.index("last.data == heartbeat.data") < enqueue.index("lastEnqueued = heartbeat")
