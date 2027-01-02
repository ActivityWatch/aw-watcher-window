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
/// incognito detector. Safari's has no private-browsing state, see safariIsPrivate.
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

/// AXIdentifier of Zoom's meeting window. Its AX title is always "Zoom Meeting".
let ZOOM_MEETING_WINDOW_IDENTIFIER = "zm.meeting.window.main"

/// AXIdentifier of the meeting window's direct child whose AXDescription is the meeting topic.
let ZOOM_MEETING_TOPIC_IDENTIFIER = "MeetingTopBarInfoButton"

/// Only the meeting window carries a topic; Zoom's main, chat and settings windows keep their own titles.
func isZoomMeetingWindow(identifier: String?) -> Bool {
  return identifier == ZOOM_MEETING_WINDOW_IDENTIFIER
}

/// A usable topic replaces the window title; otherwise keep whatever title the window actually had.
func zoomMeetingTitle(topic: String?, windowTitle: String) -> String {
  let trimmed = topic?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
  return trimmed.isEmpty ? windowTitle : trimmed
}

/// Exclusion rules must also see the title that was replaced, so a pattern
/// written for the original window title keeps redacting the heartbeat.
func titlesForExclusionCheck(finalTitle: String, originalTitle: String?) -> [String] {
  guard let originalTitle = originalTitle, originalTitle != finalTitle else {
    return [finalTitle]
  }
  return [finalTitle, originalTitle]
}

/// Seconds after an activation or focused-window notification at which the
/// foreground window is read again. AppKit makes a window key, and AX starts
/// reporting it as focused (with its title), slightly after the notification
/// fires. A single read can return the previous window, or fail with
/// kAXErrorCannotComplete right after an app activates, and the 10 s poll was
/// the only correction, so a whole interval was recorded under the wrong
/// title (ActivityWatch/aw-watcher-window#183). Re-reads are cheap and
/// idempotent: identical heartbeats merge, and every re-read stays well
/// inside the poll interval.
let focusSettleDelays: [TimeInterval] = [0.25, 1.0, 3.0]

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

/// The address of a bucket, or nil if the server's own address is broken.
///
/// The bucket's name ends in the computer's name, which may be "Anna's Mac #2". Before
/// macOS 14, URL(string:) answers nil for a space; later ones escape it, but still cut the
/// name off at a "#" or "?".
func bucketURL(server: String, bucket: String, suffix: String = "") -> URL? {
  let plain = CharacterSet(
    charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
  guard let name = bucket.addingPercentEncoding(withAllowedCharacters: plain) else {
    return nil
  }
  return URL(string: "\(server)/api/0/buckets/\(name)\(suffix)")
}

/// The composed text with only ordinary spaces and without invisible characters: how somebody
/// would type it. Many web pages have U+00A0 for a space, and Edge puts U+200B into its own name.
/// The same characters as in unicode_forms.py. The joiners U+200C and U+200D are not among
/// them, they change how the letters around them look.
func asTyped(_ text: String) -> String {
  var typed = String.UnicodeScalarView()
  for scalar in text.unicodeScalars {
    switch scalar.value {
    case 0xa0, 0x1680, 0x2000...0x200a, 0x202f, 0x205f, 0x3000: typed.append(" ")
    case 0xad, 0x61c, 0x200b, 0x200e, 0x200f, 0x202a...0x202e, 0x2060, 0x2066...0x2069, 0xfeff:
      continue
    default: typed.append(scalar)
    }
  }
  // What is left out can have kept a letter and its mark apart
  return String(typed).precomposedStringWithCanonicalMapping
}

/// Whether an entry has to see a text with each accent as a separate mark.
///
/// That is when the entry itself changes if it is composed, and when it has a mark that is
/// hidden in a letter of the text. In "[ae]\u{301}" the mark follows a "]", which has no form
/// with an accent. A range like "[\u{300}-\u{36f}]" has every mark between its ends.
/// The marks of emoji and of Japanese variants are in no letter.
func needsSeparateMarks(_ entry: String, composed: String, decomposed: String) -> Bool {
  // Not ==, for which both forms of a letter are equal
  if !entry.utf16.elementsEqual(entry.precomposedStringWithCanonicalMapping.utf16) {
    return true
  }
  func count(_ scalar: Unicode.Scalar, in text: String) -> Int {
    return text.unicodeScalars.filter { $0 == scalar }.count
  }
  func isPartOfALetter(_ scalar: Unicode.Scalar) -> Bool {
    switch scalar.properties.generalCategory {
    case .nonspacingMark, .spacingMark, .enclosingMark: return true
    default: return (0x1100...0x11ff).contains(scalar.value)
    }
  }
  let scalars = Array(entry.unicodeScalars)
  var ranges: [ClosedRange<UInt32>] = []
  for (index, first) in scalars.enumerated() where isPartOfALetter(first) {
    ranges.append(first.value...first.value)
    if index + 2 < scalars.count, scalars[index + 1] == "-" {
      let last = scalars[index + 2]
      if isPartOfALetter(last), first.value <= last.value {
        ranges.append(first.value...last.value)
      }
    }
  }
  return Set(decomposed.unicodeScalars).contains { scalar in
    ranges.contains { $0.contains(scalar.value) }
      && count(scalar, in: decomposed) > count(scalar, in: composed)
  }
}

/// Whether an entry of exclude_titles or exclude_apps matches a text, or another one that
/// looks the same: with its accents stored in the other way, or as somebody would type it.
///
/// macOS stores "é" in file names, and so in window titles, as a letter and a separate
/// mark, while a keyboard types one character. The text is also compared as it came: what
/// an existing entry keeps out must stay out.
///
/// The entry itself is never rewritten: composing "e\u{301}?" would make the "?" apply to
/// the letter, and the ends of a range like [x-y] can move. So an entry with separate
/// marks, such as one pasted from a file name, needs the text that way too.
func anyPattern(_ patterns: [NSRegularExpression], matches text: String) -> Bool {
  func matches(_ pattern: NSRegularExpression, _ form: String) -> Bool {
    let range = NSRange(form.startIndex..<form.endIndex, in: form)
    return pattern.firstMatch(in: form, options: [], range: range) != nil
  }
  let typed = asTyped(text)
  // Not ==, for which both forms of a letter are equal
  let texts = typed.utf16.elementsEqual(text.utf16) ? [text] : [text, typed]
  return texts.contains { text in
    let composed = text.precomposedStringWithCanonicalMapping
    let decomposed = text.decomposedStringWithCanonicalMapping
    return patterns.contains { pattern in
      return matches(pattern, text) || matches(pattern, composed)
        || (needsSeparateMarks(pattern.pattern, composed: composed, decomposed: decomposed)
          && matches(pattern, decomposed))
    }
  }
}

/// The accessibility title of a private Safari window, around the title of its page
struct PrivateTitleFormat: Equatable {
  let prefix: String
  let suffix: String
}

/// Safari's translations of "%@, Private Browsing". All of them, because the language of
/// Safari's interface need not be ours.
func safariPrivateTitleFormats(resources: String) -> [PrivateTitleFormat] {
  let folders = (try? FileManager.default.contentsOfDirectory(atPath: resources)) ?? []
  return folders.filter { $0.hasSuffix(".lproj") }.compactMap { folder in
    let table = NSDictionary(contentsOfFile: "\(resources)/\(folder)/Localizable.strings")
    // Thai has "%[tt]@" for "%@"
    guard let format = table?["%@, Private Browsing"] as? String,
          let page = format.range(of: #"%(\[[a-z]+\])?@"#, options: .regularExpression),
          // without any text of its own it would match every title
          page != format.startIndex..<format.endIndex else {
      return nil
    }
    return PrivateTitleFormat(
      prefix: String(format[..<page.lowerBound]), suffix: String(format[page.upperBound...]))
  }
}

/// Whether Safari's window in front is private, by the accessibility titles of its focused
/// window and of any other that may be the one in front. Nil if there's no telling: without
/// a format, or without the title of the focused window.
func safariIsPrivate(
  focusedTitle: String?, otherTitles: [String?], formats: [PrivateTitleFormat]
) -> Bool? {
  let isPrivate = ([focusedTitle] + otherTitles).compactMap { $0 }.contains { title in
    formats.contains { title.hasPrefix($0.prefix) && title.hasSuffix($0.suffix) }
  }
  if isPrivate { return true }
  return focusedTitle == nil || formats.isEmpty ? nil : false
}

// Safari scripts its front browser window even with another one, such as Settings or
// the Web Inspector, in front of it. A profile's name can precede the window's title.
func safariShows(windowName: String?, titles: [String?]) -> Bool {
  guard let name = windowName, !name.isEmpty else { return false }
  return titles.contains { $0 == name || $0?.hasSuffix(" — \(name)") == true }
}

/// Holds back titles that keep changing, so one window can't flood the database.
///
/// A program that shows a live counter in its title (CEMU's FPS, a timer, a progress
/// percentage) changes it on every kAXTitleChanged. While the same app has changed its
/// title more than `maxChanges` times in the last `window` seconds, a title-only change is
/// let through at most once per `interval`; the heartbeats in between are dropped, which
/// leaves the time with the title that was recorded last. A held title is read again
/// when the interval is over (`holdRemaining`), so the current title is recorded when the
/// churn stops too, within one interval, not at the first 10 s poll after it.
///
/// Never held: a change of app or of URL, a title that an exclusion or research rule
/// replaced (`plain` is false), and the first title after one. The rules have seen every
/// title before this runs. The same rule, and the same numbers, as title_churn.py.
struct TitleChurnLimiter {
  let maxChanges = 30
  let window: TimeInterval = 60
  let interval: TimeInterval = 10

  private var lastApp: String?
  private var lastTitle: String?
  private var lastURL: String?
  private var lastPlain = false
  private var lastChangeAt: TimeInterval = 0
  private var changes: [String: [TimeInterval]] = [:]
  private var seen: [String: String] = [:]

  /// Whether to send this heartbeat. `now` is a monotonic time in seconds.
  mutating func admits(app: String, title: String, url: String? = nil, plain: Bool, now: TimeInterval) -> Bool {
    if !plain {
      seen[app] = nil
      return send(app: app, title: title, url: url, plain: plain, now: now, changed: true)
    }

    let changedApp = lastApp == nil || lastApp != app || lastURL != url || !lastPlain
    var times = changes[app] ?? []
    if seen[app] != title {
      if seen[app] != nil {
        times.append(now)
        // Only the newest maxChanges + 1 matter for "more than maxChanges in the window".
        if times.count > maxChanges + 1 {
          times.removeFirst(times.count - (maxChanges + 1))
        }
      }
      seen[app] = title
    }
    times.removeAll { now - $0 > window }
    changes[app] = times.isEmpty ? nil : times

    if changedApp {
      return send(app: app, title: title, url: url, plain: plain, now: now, changed: true)
    }
    if title == lastTitle {
      return send(app: app, title: title, url: url, plain: plain, now: now, changed: false)
    }
    if times.count > maxChanges && now - lastChangeAt < interval {
      return false
    }
    return send(app: app, title: title, url: url, plain: plain, now: now, changed: true)
  }

  private mutating func send(app: String, title: String, url: String?, plain: Bool, now: TimeInterval, changed: Bool) -> Bool {
    if changed {
      lastChangeAt = now
    }
    lastApp = app
    lastTitle = title
    lastURL = url
    lastPlain = plain
    return true
  }

  /// How long until a title that was just held may be recorded.
  func holdRemaining(now: TimeInterval) -> TimeInterval {
    return max(0, lastChangeAt + interval - now)
  }

  /// Forget the last window, for example after an excluded app was in front.
  mutating func reset() {
    lastApp = nil
    lastTitle = nil
    lastURL = nil
    lastPlain = false
  }
}
