"""Guard privacy and delivery wiring that must survive the Swift refactor.

The native helper is compiled and its state tests run on macOS CI. These
source-level checks also run on Linux, where Cocoa is unavailable.
"""

import re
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


def test_enqueue_throttles_only_unchanged_heartbeats():
    enqueue = SOURCE.split("  func enqueue(_ heartbeat: Heartbeat)", 1)[1]
    enqueue = enqueue.split("  func dropForExclusion", 1)[0]
    assert "heartbeatIsThrottled(" in enqueue
    assert "dataUnchanged: lastEnqueued?.data == heartbeat.data" in enqueue


def _emit_heartbeat_source():
    return SOURCE.split("  func emitHeartbeat(", 1)[1].split("  deinit", 1)[0]


def test_zoom_lookup_runs_after_app_exclusion():
    emit = _emit_heartbeat_source()
    early_return = emit.index("return", emit.index("heartbeatSender.dropForExclusion()"))
    assert early_return < emit.index("zoomMeetingTopic(window:")


def test_zoom_lookup_skipped_when_titles_are_discarded():
    emit = _emit_heartbeat_source()
    branch = emit.index("ZOOM_BUNDLE_IDS.contains(application.bundleIdentifier")
    guard_end = emit.index("{", branch)
    condition = emit[branch:guard_end]
    assert "!researchEnabled" in condition and "!excludeTitle" in condition


def test_title_exclusion_also_checks_original_zoom_title():
    emit = _emit_heartbeat_source()
    filt = emit[emit.index("if researchEnabled {"):]
    # a rule matching either title must redact (contains, not allSatisfy)
    assert ".contains(where: titleShouldBeExcluded)" in filt
    # the original title must actually reach the check, and must be captured
    # in the Zoom branch before the topic replaces it
    assert "originalTitle: originalTitle)" in filt
    branch = emit[emit.index("ZOOM_BUNDLE_IDS.contains(application.bundleIdentifier"):emit.index("if researchEnabled {")]
    assert branch.index("originalTitle = windowTitle") < branch.index("data.title = ")


def test_zoom_lookup_checks_window_before_children_and_searches_from_end():
    helper = SOURCE.split("func zoomMeetingTopic(window: AXUIElement)", 1)[1]
    helper = helper.split("\n  }\n", 1)[0]
    assert helper.index("isZoomMeetingWindow(") < helper.index("kAXChildrenAttribute")
    # participant tiles come first and the topic button near the end, so
    # search from the end; only direct children, never the deeper tree
    assert "children.reversed()" in helper
    assert "ZOOM_CHILD_LIMIT" not in SOURCE
    assert "kAXDescriptionAttribute" in helper
    # never log the raw topic: no log call at all, and the debug line may only
    # say whether a topic was found
    assert "log(" not in helper and "print(" not in helper
    interpolations = re.findall(r"\\\(([^)]*)\)", helper)
    assert interpolations
    for expression in interpolations:
        if "topic" in expression or "description" in expression.lower():
            assert expression == "topic != nil"


def test_no_cached_zoom_topic():
    assert "var lastZoom" not in SOURCE and "var zoomTopic" not in SOURCE


def test_zoom_matched_by_bundle_id_not_localized_name():
    # Zoom's localizedName is "Zoom" (bundle name "zoom.us"); the bundle
    # identifier is the stable way to recognise it
    assert 'ZOOM_BUNDLE_IDS = ["us.zoom.xos"]' in SOURCE
    assert "ZOOM_APPS" not in SOURCE


def test_zoom_branch_does_not_log_the_topic():
    # the topic has not been through the exclusion rules inside the branch
    emit = _emit_heartbeat_source()
    branch = emit[emit.index("ZOOM_BUNDLE_IDS.contains(application.bundleIdentifier"):emit.index("if researchEnabled {")]
    for call in ("debug(", "log(", "print("):
        assert call not in branch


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


def test_long_gap_neither_extends_the_old_event_nor_merges_the_new_one():
    send = SOURCE.split("  private func send(_ heartbeat: Heartbeat)", 1)[1]
    send = send.split("let heartbeatSender", 1)[0]
    # The normal path, after the early return for an excluded app.
    send = send.split("let pulsetime = mergePulsetime(", 1)[1]
    # mergePulsetime returns nil for a long gap: the old event is only extended
    # when it is not nil, and the new heartbeat then goes out with pulsetime 0.
    guard = send.index("if let pulsetime = pulsetime, let last = lastSent")
    extend_old = send.index(
        "sendHeartbeatSingle(refreshedOldHeartbeat, pulsetime: pulsetime)"
    )
    send_new = send.index("sendHeartbeatSingle(heartbeat, pulsetime: pulsetime ?? 0)")
    assert guard < extend_old < send_new
    assert send.count("sendHeartbeatSingle(") == 2
    # The next gap is measured from this heartbeat, so normal merging resumes.
    assert send_new < send.index("lastSent = heartbeat", send_new)


def test_a_starting_app_is_recorded_from_when_it_came_to_the_front():
    """An app that is busy while it starts blocks the accessibility calls for
    seconds. The time has to be taken before them, or the wait is recorded as
    time in the previous app (ActivityWatch/activitywatch#825)."""
    reconcile = SOURCE.split("  func reconcileForegroundApp(", 1)[1].split("\n  }\n", 1)[0]
    # Only for a new app: one that hangs later keeps its title until it answers.
    taken = reconcile.index("let cameToFront = trackedPID == pid ? nil : Date.now")
    assert taken < reconcile.index("rebuildObserver(for: application)")
    assert taken < reconcile.index("foregroundApplication = application")
    # Handed on at every step down to the heartbeat.
    assert "refreshFocusedWindow(for: application, cameToFront: cameToFront)" in reconcile
    assert "updateFocusedWindow(focusedWindow, for: application, cameToFront: cameToFront)" in SOURCE
    assert "emitHeartbeat(application: application, window: window, cameToFront: cameToFront)" in SOURCE
    assert "let nowTime = cameToFront ?? Date.now" in _emit_heartbeat_source()
    assert "Heartbeat(timestamp: nowTime, data: data)" in _emit_heartbeat_source()


def test_only_a_known_normal_mode_records_a_chrome_page():
    """Browsers are detected, not listed, so a private window may have a mode
    the watcher has never seen. Without a mode, the title must go as well."""
    chrome = _emit_heartbeat_source().split("if isChromeScriptable(application) {", 1)[1]
    chrome = chrome.split('} else if applicationName == "Safari"', 1)[0]
    lookup, failure = chrome.split("} else {\n        // ScriptingBridge", 1)
    assert "let mode = frontWindow.mode, !mode.isEmpty" in lookup
    private = lookup.index('if mode != "normal" {')
    assert private < lookup.index('NetworkMessage(app: "", title: "")') < lookup.index("activeTab.URL")
    assert "browserHeartbeatAfterContextFailure(app: applicationName)" in failure


def test_chrome_detection_runs_after_app_exclusion():
    # a detected browser is sent Apple Events, which ask the user for permission
    emit = _emit_heartbeat_source()
    early_return = emit.index("return", emit.index("heartbeatSender.dropForExclusion()"))
    assert early_return < emit.index("isChromeScriptable(application)")
