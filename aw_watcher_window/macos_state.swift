import Foundation

enum ForegroundReconciliationAction: Equatable {
  case rebuildObserver
  case refreshWindow
}

struct BrowserFallbackHeartbeat: Equatable {
  let app: String
  let title: String
  let url: String?
}

func foregroundReconciliationAction(
  trackedPID: pid_t?,
  observerAvailable: Bool,
  candidatePID: pid_t
) -> ForegroundReconciliationAction {
  if trackedPID != candidatePID || !observerAvailable {
    return .rebuildObserver
  }
  return .refreshWindow
}

func axCallbackBelongsToForeground(trackedPID: pid_t?, elementPID: pid_t?) -> Bool {
  guard let trackedPID = trackedPID, let elementPID = elementPID else {
    return false
  }
  return trackedPID == elementPID
}

/// Title-change callbacks are per-window. A queued event from a previous
/// window of the same PID must not overwrite the current focused window.
func axTitleCallbackBelongsToFocusedWindow(
  hasFocusedWindow: Bool,
  elementIsFocusedWindow: Bool
) -> Bool {
  guard hasFocusedWindow else {
    return false
  }
  return elementIsFocusedWindow
}

/// Title-change notifications are registered on the focused window. If that
/// add fails once (window not ready yet), later polls must retry instead of
/// treating the window as already observed.
func shouldAttemptTitleNotificationRegistration(
  hasObserver: Bool,
  windowPresent: Bool,
  windowChanged: Bool,
  titleNotificationRegistered: Bool
) -> Bool {
  guard hasObserver else {
    return false
  }
  if windowChanged {
    return true
  }
  return windowPresent && !titleNotificationRegistered
}

/// Browser ScriptingBridge is URL/title enrichment, and for Chrome the only
/// incognito detector. Safari cannot expose private-browsing state at all.
/// If that lookup fails, keep the app identity so foreground tracking stays
/// coherent, but drop title and URL so a private page cannot leak via AX.
func browserHeartbeatAfterContextFailure(app: String) -> BrowserFallbackHeartbeat {
  return BrowserFallbackHeartbeat(app: app, title: "", url: nil)
}

/// Resizing a window fires a burst of sub-second heartbeats with the same
/// data; those are throttled. A heartbeat whose app, title or URL changed is
/// never throttled: dropping it would credit the new window to the previous
/// one until the next 10 s poll.
func heartbeatIsThrottled(secondsSinceLast: TimeInterval?, dataUnchanged: Bool) -> Bool {
  guard let secondsSinceLast = secondsSinceLast else {
    return false
  }
  return dataUnchanged && secondsSinceLast <= 0.5
}

/// The longest time between two heartbeats that is still merged. The watcher
/// polls every 10 s, so a much longer gap means nothing was observed in it,
/// usually because the computer was asleep or off.
let maxMergeGap: TimeInterval = 60

/// The pulsetime that merges a heartbeat with the time since the last one the
/// server accepted (nil for the first one), or nil if the time between them
/// must stay a gap. The gap is measured between the heartbeats' own
/// timestamps, so a backlog delivered late still merges.
func mergePulsetime(secondsSinceLastSent: TimeInterval?) -> TimeInterval? {
  guard let seconds = secondsSinceLastSent else {
    return 1
  }
  return seconds > maxMergeGap ? nil : seconds + 1
}
