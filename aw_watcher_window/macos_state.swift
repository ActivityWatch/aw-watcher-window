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

/// Heartbeats waiting to be delivered: the pending ones, oldest first, and the
/// one in flight, which is retried until the server accepts it. The mark that
/// an excluded app preceded a heartbeat is kept on that heartbeat, so neither
/// an older one nor a failed attempt can use it up.
struct HeartbeatQueue<Item> {
  struct Entry {
    let item: Item
    /// Send with pulsetime 0, leaving the excluded interval as a gap.
    var breakBefore: Bool
  }

  private let limit: Int
  private var pending: [Entry] = []
  /// Kept apart from `pending` so dropping the oldest pending entry never
  /// touches the one being sent.
  private var inFlight: Entry?
  private var breakBeforeNext = false

  init(limit: Int) {
    self.limit = limit
  }

  var count: Int {
    return pending.count + (inFlight == nil ? 0 : 1)
  }

  /// Marks the next appended heartbeat.
  mutating func breakMerge() {
    breakBeforeNext = true
  }

  /// Returns true if the oldest pending entry was dropped to make room.
  @discardableResult
  mutating func append(_ item: Item) -> Bool {
    let full = pending.count >= limit
    if full && pending.removeFirst().breakBefore {
      // The gap passes to the oldest heartbeat that is left.
      if pending.isEmpty {
        breakBeforeNext = true
      } else {
        pending[0].breakBefore = true
      }
    }
    pending.append(Entry(item: item, breakBefore: breakBeforeNext))
    breakBeforeNext = false
    return full
  }

  /// The entry to send next: the one still in flight, else the oldest pending.
  mutating func next() -> Entry? {
    if inFlight == nil && !pending.isEmpty {
      inFlight = pending.removeFirst()
    }
    return inFlight
  }

  mutating func accepted() {
    inFlight = nil
  }
}
