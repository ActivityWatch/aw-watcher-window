import Foundation

@main
struct MacOSStateTests {
  static func expect(_ condition: @autoclosure () -> Bool, _ message: String) {
    if !condition() {
      fputs("FAIL: \(message)\n", stderr)
      exit(1)
    }
  }

  static func main() {
    expect(
      foregroundReconciliationAction(trackedPID: 100, observerAvailable: true, candidatePID: 200) == .rebuildObserver,
      "activation/poll PID change must rebuild the observer"
    )
    expect(
      foregroundReconciliationAction(trackedPID: 200, observerAvailable: true, candidatePID: 200) == .refreshWindow,
      "same PID with a live observer must only refresh the focused window"
    )
    expect(
      foregroundReconciliationAction(trackedPID: 200, observerAvailable: false, candidatePID: 200) == .rebuildObserver,
      "a missing observer must be repaired even when the PID is unchanged"
    )
    expect(
      !axCallbackBelongsToForeground(trackedPID: 200, elementPID: 100),
      "a stale AX callback must not overwrite the current foreground app"
    )
    expect(
      axCallbackBelongsToForeground(trackedPID: 200, elementPID: 200),
      "an AX callback for the tracked PID must be accepted"
    )
    expect(
      !axCallbackBelongsToForeground(trackedPID: nil, elementPID: 200),
      "an AX callback must be rejected when no foreground PID is tracked"
    )
    expect(
      !axTitleCallbackBelongsToFocusedWindow(
        hasFocusedWindow: true,
        elementIsFocusedWindow: false
      ),
      "a queued title-change from a previous window of the same PID must be dropped"
    )
    expect(
      axTitleCallbackBelongsToFocusedWindow(
        hasFocusedWindow: true,
        elementIsFocusedWindow: true
      ),
      "a title-change for the focused window must be accepted"
    )
    expect(
      !axTitleCallbackBelongsToFocusedWindow(
        hasFocusedWindow: false,
        elementIsFocusedWindow: false
      ),
      "a title-change must be rejected when no focused window is tracked"
    )
    expect(
      shouldAttemptTitleNotificationRegistration(
        hasObserver: true,
        windowPresent: true,
        windowChanged: true,
        titleNotificationRegistered: false
      ),
      "a new focused window must attempt title-notification registration"
    )
    expect(
      !shouldAttemptTitleNotificationRegistration(
        hasObserver: true,
        windowPresent: true,
        windowChanged: false,
        titleNotificationRegistered: true
      ),
      "an already-registered unchanged window must not re-register"
    )
    expect(
      shouldAttemptTitleNotificationRegistration(
        hasObserver: true,
        windowPresent: true,
        windowChanged: false,
        titleNotificationRegistered: false
      ),
      "a failed title-notification registration must be retried on the next poll"
    )
    expect(
      shouldAttemptTitleNotificationRegistration(
        hasObserver: true,
        windowPresent: false,
        windowChanged: true,
        titleNotificationRegistered: true
      ),
      "clearing the focused window must still run so the previous title notification can be removed"
    )
    expect(
      !shouldAttemptTitleNotificationRegistration(
        hasObserver: false,
        windowPresent: true,
        windowChanged: true,
        titleNotificationRegistered: false
      ),
      "title registration requires a live AX observer"
    )
    expect(
      browserHeartbeatAfterContextFailure(app: "Google Chrome")
        == BrowserFallbackHeartbeat(app: "Google Chrome", title: "", url: nil),
      "Chrome context failure must keep app identity and drop title/URL"
    )
    expect(
      browserHeartbeatAfterContextFailure(app: "Brave Browser").title.isEmpty
        && browserHeartbeatAfterContextFailure(app: "Brave Browser").url == nil,
      "Chrome-equivalent context failure must never emit AX title or URL"
    )
    expect(
      browserHeartbeatAfterContextFailure(app: "Safari")
        == BrowserFallbackHeartbeat(app: "Safari", title: "", url: nil),
      "Safari context failure must keep app identity and drop AX title/URL"
    )
    expect(
      heartbeatIsThrottled(secondsSinceLast: 0.2, dataUnchanged: true),
      "an unchanged heartbeat within 0.5s (window resize burst) must be throttled"
    )
    expect(
      !heartbeatIsThrottled(secondsSinceLast: 0.2, dataUnchanged: false),
      "a window or title change within 0.5s of the last heartbeat must not be dropped"
    )
    expect(
      !heartbeatIsThrottled(secondsSinceLast: 0.6, dataUnchanged: true),
      "an unchanged heartbeat after 0.5s must be sent"
    )
    expect(
      !heartbeatIsThrottled(secondsSinceLast: nil, dataUnchanged: false),
      "the first heartbeat must be sent"
    )

    expect(isZoomMeetingWindow(identifier: "zm.meeting.window.main"), "the meeting window must be recognised")
    expect(!isZoomMeetingWindow(identifier: nil), "a window without an identifier is not the meeting window")
    expect(!isZoomMeetingWindow(identifier: "zm.main.window"), "other Zoom windows are not the meeting window")
    expect(!isZoomMeetingWindow(identifier: ""), "an empty identifier is not the meeting window")

    expect(zoomMeetingTitle(topic: "Weekly sync", windowTitle: "Zoom Meeting") == "Weekly sync", "a topic replaces the window title")
    expect(zoomMeetingTitle(topic: "  Weekly sync\n", windowTitle: "Zoom Meeting") == "Weekly sync", "the topic is trimmed")
    expect(zoomMeetingTitle(topic: "Réunion – 会議", windowTitle: "Zoom Meeting") == "Réunion – 会議", "non-ASCII topics are kept")
    expect(zoomMeetingTitle(topic: nil, windowTitle: "Zoom Meeting") == "Zoom Meeting", "a missing topic keeps the window title")
    expect(zoomMeetingTitle(topic: "", windowTitle: "Zoom Meeting") == "Zoom Meeting", "an empty topic keeps the window title")
    expect(zoomMeetingTitle(topic: " \n\t", windowTitle: "Zoom Meeting") == "Zoom Meeting", "a whitespace-only topic keeps the window title")
    expect(zoomMeetingTitle(topic: nil, windowTitle: "") == "", "an empty window title is kept as-is, not replaced by a constant")
    expect(zoomMeetingTitle(topic: nil, windowTitle: "Something else") == "Something else", "fallback is the actual window title")

    expect(titlesForExclusionCheck(finalTitle: "Weekly sync", originalTitle: "Zoom Meeting") == ["Weekly sync", "Zoom Meeting"], "exclusion rules see both topic and original title")
    expect(titlesForExclusionCheck(finalTitle: "Zoom Meeting", originalTitle: "Zoom Meeting") == ["Zoom Meeting"], "an unchanged title is checked once")
    expect(titlesForExclusionCheck(finalTitle: "Some page", originalTitle: nil) == ["Some page"], "non-Zoom heartbeats check only the final title")
    expect(
      !focusSettleDelays.isEmpty && focusSettleDelays == focusSettleDelays.sorted()
        && focusSettleDelays.allSatisfy { $0 > 0 && $0 < 10 },
      "settle re-reads must be ascending and land before the 10 s poll"
    )
    expect(
      mergePulsetime(secondsSinceLastSent: nil) == 1,
      "the first heartbeat must be sent with a 1s pulsetime"
    )
    expect(
      mergePulsetime(secondsSinceLastSent: 10) == 11,
      "a heartbeat one poll after the last must cover the whole interval"
    )
    expect(
      mergePulsetime(secondsSinceLastSent: 60) == 61,
      "a gap at the limit must still merge"
    )
    expect(
      mergePulsetime(secondsSinceLastSent: 8 * 3600) == nil,
      "time asleep must stay a gap, not be credited to the last window"
    )
    let accents = [
      ("Geh\u{e4}lter", "Geha\u{308}lter"),
      ("\u{7d66}\u{4e0e}\u{30c7}\u{30fc}\u{30bf}", "\u{7d66}\u{4e0e}\u{30c6}\u{3099}\u{30fc}\u{30bf}"),
      ("\u{bcf4}\u{ace0}\u{c11c}", "\u{1107}\u{1169}\u{1100}\u{1169}\u{1109}\u{1165}"),
    ]
    func excludes(_ entry: String, _ title: String) -> Bool {
      let pattern = try! NSRegularExpression(pattern: entry, options: [.caseInsensitive])
      return anyPattern([pattern], matches: title)
    }
    for (typed, inFileName) in accents {
      for pattern in [typed, inFileName] {
        for word in [typed, inFileName] {
          expect(
            excludes(pattern, "\(word) 2026.xlsx"),
            "an exclusion must match \(typed) however its accents are stored"
          )
        }
      }
      expect(!excludes(typed, "report.xlsx"), "other titles are kept")
    }
    for (entry, title) in [
      ("CAFE", "cafe\u{301}"), ("^cafe\u{301}?$", "cafe"), ("\u{1112}\u{1161}", "\u{1112}\u{1161}\u{11ab}"),
      ("[\u{f900}-\u{fa6d}]", "\u{f900}"),
    ] {
      expect(excludes(entry, title), "\(entry) must go on excluding \(title)")
    }
    // Nothing to compose with: the character before the mark is a "]", "." or ")"
    for entry in ["[ae]\u{301}", "caf.\u{301}", "(e)\u{301}", "caf.[\u{300}-\u{36f}]"] {
      for title in ["caf\u{e9}", "cafe\u{301}"] {
        expect(excludes(entry, title), "\(entry) must match \(title) however it is stored")
      }
    }
    expect(excludes("[\u{1112}]\u{1161}", "\u{d55c}"), "Korean letters in parts must match, too")
    expect(excludes("\u{212b}|cafe", "caf\u{e9}"), "an entry that composing changes must go on matching")
    for (entry, title) in [
      ("^cafe\u{301}?$", "caf"), ("[\u{212a}-\u{212b}]", "report.xlsx"),
      // An emoji is no accent
      ("\u{2764}\u{fe0f}|^e", "\u{e9}t\u{e9}"), ("1\u{fe0f}\u{20e3}|^e", "\u{e9}t\u{e9}"),
      // Nor are the marks of Japanese variants, or a Thai vowel
      ("\u{845b}\u{e0100}|^e", "\u{e9}t\u{e9}"), ("\u{e17}\u{e35}|^e", "\u{e9}t\u{e9}"),
      // Nor a range of marks that has none of the title's
      ("[\u{302}-\u{36f}]|^e", "\u{e9}t\u{e9}"),
    ] {
      expect(!excludes(entry, title), "\(entry) must not start to exclude \(title)")
    }
    // The same on the screen, but with spaces and invisible characters that nobody types
    for (entry, title) in [
      ("105 x 148 mm", "Tarjeta (105\u{a0}x\u{a0}148\u{a0}mm)"), ("1 000 \u{20ac}", "Prix : 1\u{202f}000 \u{20ac}"),
      ("Microsoft Edge", "Docs - Work - Microsoft\u{200b} Edge"), ("^WhatsApp$", "\u{200e}WhatsApp"),
      ("^caf\u{e9}$", "cafe\u{200b}\u{301}"), ("^caf[ae]\u{301}$", "cafe\u{200b}\u{301}"),
      // An entry that has such a character goes on matching
      ("105\u{a0}x", "105\u{a0}x"), ("105\\xa0x", "105\u{a0}x"), ("Microsoft. Edge", "Microsoft\u{200b} Edge"),
    ] {
      expect(excludes(entry, title), "\(entry) must match \(title) whatever spaces it has")
    }
    expect(!excludes("Microsoft Edge", "Microsoft\u{200b}Edge"), "a space in an entry is still needed")
    expect(!excludes("^cafe.$", "cafe\u{200b}\u{301}"), "a dot must not see the mark of a letter")
    expect(
      !excludes("\u{645}\u{6cc}\u{62e}", "\u{645}\u{6cc}\u{200c}\u{62e}"),
      "joiners change how the letters around them look"
    )

    func definition(window: [String], tab: [String], windowClass: String = "window") -> String {
      func properties(_ names: [String]) -> String {
        return names.map { "<property name=\"\($0)\" code=\"xxxx\" type=\"text\"/>" }.joined()
      }
      return """
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE dictionary SYSTEM "file://localhost/System/Library/DTDs/sdef.dtd">
        <dictionary title="Test"><suite name="Test" code="test">
        <class name="\(windowClass)" code="cwin">\(properties(window))</class>
        <class name="tab" code="ttab">\(properties(tab))</class>
        </suite></dictionary>
        """
    }
    let browser = definition(window: ["name", "active tab", "mode"], tab: ["URL", "title"])
    for (text, expected, what) in [
      (browser, true, "a browser with Chrome's definition"),
      (definition(window: ["mode", "active tab"], tab: ["name", "URL"]), true, "a tab whose title is called name"),
      (definition(window: ["name", "active tab"], tab: ["URL", "title"]), false, "a browser that can't tell private windows"),
      (definition(window: ["name", "mode"], tab: ["URL", "title"]), false, "an app without an active tab"),
      (definition(window: ["mode", "active tab"], tab: ["title"]), false, "a terminal whose tabs have no URL"),
      (definition(window: ["mode", "active tab"], tab: ["URL"], windowClass: "panel"), false, "properties of another class"),
      ("<dictionary><class name=\"window\">", false, "a broken definition"),
      ("", false, "an empty definition"),
    ] {
      expect(definesChromeScripting(Data(text.utf8)) == expected, "\(what) must \(expected ? "" : "not ")be read like Chrome")
    }

    let app = FileManager.default.temporaryDirectory.appendingPathComponent("\(UUID().uuidString).app")
    defer { try? FileManager.default.removeItem(at: app) }
    let resources = app.appendingPathComponent("Contents/Resources")
    try! FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
    func writeInfo(_ info: NSDictionary) {
      try! info.write(to: app.appendingPathComponent("Contents/Info.plist"))
    }
    expect(!hasChromeScripting(appURL: app), "an app without an Info.plist must not match")
    // Web apps installed from Chrome say they are scriptable, but have no definition
    writeInfo(["NSAppleScriptEnabled": true])
    expect(!hasChromeScripting(appURL: app), "an app without a definition must not match")
    writeInfo(["NSAppleScriptEnabled": true, "OSAScriptingDefinition": "browser.sdef"])
    expect(!hasChromeScripting(appURL: app), "an app whose definition is missing must not match")
    try! Data(browser.utf8).write(to: resources.appendingPathComponent("browser.sdef"))
    expect(hasChromeScripting(appURL: app), "the definition an update brought must be seen")

    for (computer, escaped) in [
      ("Annas-Mac.local", "Annas-Mac.local"), ("Test Mac", "Test%20Mac"), ("Mac #2", "Mac%20%232"),
      ("Anna\u{2019}s Mac", "Anna%E2%80%99s%20Mac"), ("What? Mac", "What%3F%20Mac"), ("50%25", "50%2525"),
    ] {
      let url = bucketURL(
        server: "http://localhost:5600", bucket: "aw-watcher-window_\(computer)",
        suffix: "/heartbeat?pulsetime=1.5")
      expect(
        url?.absoluteString
          == "http://localhost:5600/api/0/buckets/aw-watcher-window_\(escaped)/heartbeat?pulsetime=1.5",
        "a computer called \(computer) must get its own bucket, not \(url?.absoluteString ?? "a crash")"
      )
    }
    print("macOS foreground state tests passed")
  }
}
