import Cocoa
import ScriptingBridge

@objc protocol ChromeTab {
  @objc optional var URL: String { get }
  @objc optional var title: String { get }
}

@objc protocol ChromeWindow {
  @objc optional var activeTab: ChromeTab { get }
  @objc optional var mode: String { get }
}

extension SBObject: ChromeWindow, ChromeTab {}

@objc protocol ChromeProtocol {
  @objc optional func windows() -> [ChromeWindow]
}

extension SBApplication: ChromeProtocol {}

// https://github.com/tingraldi/SwiftScripting/blob/4346eba0f47e806943601f5fb2fe978e2066b310/Frameworks/SafariScripting/SafariScripting/Safari.swift#L37

@objc public protocol SafariDocument {
    @objc optional var name: String { get } // Its name.
    @objc optional var modified: Bool { get } // Has it been modified since the last save?
    @objc optional var file: URL { get } // Its location on disk, if it has one.
    @objc optional var source: String { get } // The HTML source of the web page currently loaded in the document.
    @objc optional var URL: String { get } // The current URL of the document.
    @objc optional var text: String { get } // The text of the web page currently loaded in the document. Modifications to text aren't reflected on the web page.
    @objc optional func setURL(_ URL: String!) // The current URL of the document.
}

@objc public protocol SafariTab {
    @objc optional var source: String { get } // The HTML source of the web page currently loaded in the tab.
    @objc optional var URL: String { get } // The current URL of the tab.
    @objc optional var index: NSNumber { get } // The index of the tab, ordered left to right.
    @objc optional var text: String { get } // The text of the web page currently loaded in the tab. Modifications to text aren't reflected on the web page.
    @objc optional var visible: Bool { get } // Whether the tab is currently visible.
    @objc optional var name: String { get } // The name of the tab.
    @objc optional func setURL(_ URL: String!) // The current URL of the tab.
}

@objc public protocol SafariWindow {
    @objc optional var name: String { get } // The title of the window.
    @objc optional func id() -> Int // The unique identifier of the window.
    @objc optional var index: Int { get } // The index of the window, ordered front to back.
    @objc optional var document: SafariDocument { get } // The document whose contents are displayed in the window.
    @objc optional func tabs() -> SBElementArray
    @objc optional var currentTab: SafariTab { get } // The current tab.
}
extension SBObject: SafariWindow {}

@objc public protocol SafariApplication {
    @objc optional func documents() -> SBElementArray
    @objc optional func windows() -> [SafariWindow]
    @objc optional var name: String { get } // The name of the application.
    @objc optional var frontmost: Bool { get } // Is this the active application?
}
extension SBApplication: SafariApplication {}

// AW-specific structs

struct NetworkMessage: Codable, Equatable {
  var app: String
  var title: String?
  var url: String?
}

struct Heartbeat: Codable {
  var timestamp: Date
  var data: NetworkMessage
}

enum HeartbeatError: Error {
  case error(msg: String)
}

struct Bucket: Codable {
  var client: String
  var type: String
  var hostname: String
}

// there's no builtin logging library on macos which has levels & hits stdout, so we build our own simple one
// there a complex open source one, but it makes it harder to compile this simple one-file swift application
let dateFormatter =  DateFormatter();

func logTimestamp() -> String {
  let now = Date()
  dateFormatter.timeZone = TimeZone.current
  dateFormatter.dateFormat = "yyyy-MM-dd HH:mm:ss"
  return dateFormatter.string(from: now)
}

// generate log prefix based on level
func logPrefix(_ level: String) -> String {
  return "\(logTimestamp()) [aw-watcher-window-macos] [\(level)]"
}

let logLevel = ProcessInfo.processInfo.environment["LOG_LEVEL"]?.uppercased() ?? "INFO"

func debug(_ msg: String) {
  if (logLevel == "DEBUG") {
    print("\(logPrefix("DEBUG")) \(msg)")
    fflush(stdout)
  }
}

func log(_ msg: String) {
  print("\(logPrefix("INFO")) \(msg)")
  fflush(stdout)
}

func error(_ msg: String) {
  print("\(logPrefix("ERROR")) \(msg)")
  fflush(stdout)
}

// AX attributes are CF types. `as? String` uses String's ObjC bridge, which
// calls `-[obj length]` without a class check. A non-NSString then aborts the
// helper — the #144 crash was `-[NSHTTPURLResponse length]`. Check CF type first.
func axString(_ value: AnyObject?) -> String? {
  guard let value = value else { return nil }
  let cfValue = value as CFTypeRef
  let typeID = CFGetTypeID(cfValue)
  if typeID == CFStringGetTypeID() {
    return (cfValue as! CFString) as String
  }
  if typeID == CFAttributedStringGetTypeID() {
    return (value as! NSAttributedString).string
  }
  debug("Ignoring non-string AX value of type \(type(of: value))")
  return nil
}

func axElement(_ value: AnyObject?) -> AXUIElement? {
  guard let value = value else { return nil }
  if CFGetTypeID(value as CFTypeRef) == AXUIElementGetTypeID() {
    return (value as! AXUIElement)
  }
  debug("Ignoring non-AXUIElement value of type \(type(of: value))")
  return nil
}

// Placeholder values, set in start() from CLI arguments
var baseurl = "http://localhost:5600"
// NOTE: this differs from the hostname we get from Python, here we get `.local`, but in Python we get `.localdomain`
var clientHostname = ProcessInfo.processInfo.hostName
var clientName = "aw-watcher-window"
var bucketName = "\(clientName)_\(clientHostname)"
var excludeTitle = false
var excludeTitlePatterns: [NSRegularExpression] = []
var excludeAppPatterns: [NSRegularExpression] = []
var researchEnabled = false
var researchCategoryMap: [(pattern: String, category: String)] = []
var researchAppCategoryMap: [(app: String, category: String)] = []

// Set on the first checkAccess() call so the helper prompts for
// accessibility access at most once per launch. Later checks poll silently
// so a grant made in Settings still takes effect without a restart, instead
// of re-prompting every 10s via start()'s retry loop.
var hasPromptedForAccess = false

let researchBrowserApps = Set([
  "chrome",
  "google chrome",
  "google chrome canary",
  "google-chrome",
  "google-chrome-beta",
  "google-chrome-unstable",
  "chromium",
  "chromium-browser",
  "chromium.exe",
  "brave browser",
  "brave",
  "brave-browser",
  "arc",
  "arc browser",
  "firefox",
  "firefox developer edition",
  "firefox-esr",
  "firefox nightly",
  "zen",
  "zen browser",
  "librewolf",
  "waterfox",
  "floorp",
  "safari",
  "edge",
  "microsoft edge",
  "microsoft-edge",
  "microsoft-edge-beta",
  "microsoft-edge-dev",
  "opera",
  "vivaldi",
  "vivaldi.exe",
  "chrome.exe",
  "brave.exe",
  "firefox.exe",
  "msedge.exe",
  "opera.exe",
])

let main = MainThing()

let formatter: ISO8601DateFormatter = {
  let formatter = ISO8601DateFormatter()
  formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
  return formatter
}()

let encoder: JSONEncoder = {
  let encoder = JSONEncoder()
  encoder.dateEncodingStrategy = .custom({ date, encoder in
    var container = encoder.singleValueContainer()
    let dateString = formatter.string(from: date)
    try container.encode(dateString)
  })
  return encoder
}()

func compileExcludePattern(_ pattern: String) -> NSRegularExpression {
  do {
    return try NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
  } catch let regexError {
    error("Invalid regex pattern: \(pattern) — \(regexError.localizedDescription)")
    exit(1)
  }
}

func parseOptionalArguments(_ arguments: ArraySlice<String>) {
  var index = arguments.startIndex
  while index < arguments.endIndex {
    let argument = arguments[index]

    if argument == "--exclude-title" {
      excludeTitle = true
      index = arguments.index(after: index)
      continue
    }

    if argument == "--exclude-titles" {
      let nextIndex = arguments.index(after: index)
      guard nextIndex < arguments.endIndex else {
        error("Missing value for --exclude-titles")
        exit(1)
      }
      excludeTitlePatterns.append(compileExcludePattern(arguments[nextIndex]))
      index = arguments.index(after: nextIndex)
      continue
    }

    if argument == "--exclude-apps" {
      let nextIndex = arguments.index(after: index)
      guard nextIndex < arguments.endIndex else {
        error("Missing value for --exclude-apps")
        exit(1)
      }
      excludeAppPatterns.append(compileExcludePattern(arguments[nextIndex]))
      index = arguments.index(after: nextIndex)
      continue
    }

    if argument == "--research" {
      researchEnabled = true
      index = arguments.index(after: index)
      continue
    }

    if argument == "--research-category" {
      let patternIndex = arguments.index(after: index)
      let categoryIndex = patternIndex < arguments.endIndex ? arguments.index(after: patternIndex) : arguments.endIndex
      guard patternIndex < arguments.endIndex, categoryIndex < arguments.endIndex else {
        error("Missing pattern/category values for --research-category")
        exit(1)
      }
      researchCategoryMap.append((pattern: arguments[patternIndex], category: arguments[categoryIndex]))
      index = arguments.index(after: categoryIndex)
      continue
    }

    if argument == "--research-app-category" {
      let appIndex = arguments.index(after: index)
      let categoryIndex = appIndex < arguments.endIndex ? arguments.index(after: appIndex) : arguments.endIndex
      guard appIndex < arguments.endIndex, categoryIndex < arguments.endIndex else {
        error("Missing app/category values for --research-app-category")
        exit(1)
      }
      researchAppCategoryMap.append((app: arguments[appIndex], category: arguments[categoryIndex]))
      index = arguments.index(after: categoryIndex)
      continue
    }

    error("Unknown argument: \(argument)")
    exit(1)
  }
}

func titleShouldBeExcluded(_ title: String) -> Bool {
  return anyPattern(excludeTitlePatterns, matches: title)
}

func appShouldBeExcluded(_ app: String) -> Bool {
  return anyPattern(excludeAppPatterns, matches: app)
}

func isResearchBrowser(_ app: String) -> Bool {
  return researchBrowserApps.contains(app.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
}

// Return the category of the *longest* pattern contained in `haystack`.
// Longest-match beats map order because study maps routinely contain both a
// generic and a specific form of the same host ("google.com" vs
// "docs.google.com"); first-match-wins would file every Google Docs/Drive/
// Calendar/Meet URL under the generic entry. Ties resolve to map order.
// Twin of `_longest_match` in research_filter.py — keep the two in sync.
func longestResearchMatch(_ haystack: String) -> String? {
  var bestCategory: String?
  var bestLength = -1
  for item in researchCategoryMap {
    if item.pattern.isEmpty { continue }
    // Compare by Unicode scalar count, not Character count: Swift's `count`
    // measures grapheme clusters while Python's `len()` measures code points,
    // which would let the two twins pick different winners for non-ASCII
    // patterns of equal visual length.
    let patternLength = item.pattern.unicodeScalars.count
    if haystack.range(of: item.pattern, options: [.caseInsensitive]) != nil,
      patternLength > bestLength
    {
      bestCategory = item.category
      bestLength = patternLength
    }
  }
  return bestCategory
}

func classifyResearch(_ title: String, url: String?) -> String {
  // Try URL first — more reliable than page title, which can change mid-load
  if let url = url, !url.isEmpty {
    if let category = longestResearchMatch(url) {
      return category
    }
  }
  if let category = longestResearchMatch(title) {
    return category
  }
  return "excluded"
}

func classifyApp(_ app: String) -> String {
  // Case-insensitive exact lookup of app name in the app category map.
  // Returns the mapped category, or "Excluded" when the app is not in the map.
  // Both sides are trimmed and lowercased so a configured key carrying stray
  // whitespace matches identically here and in the Python path
  // (research_filter.classify_app). Without trimming the configured key, a map
  // entry like " Microsoft Outlook" would classify on Linux/Windows but fall
  // through to "Excluded" on the macOS Swift path for the same config.
  let appLower = app.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
  for item in researchAppCategoryMap {
    if item.app.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == appLower {
      return item.category
    }
  }
  return "Excluded"
}

func applyResearchFilter(_ data: NetworkMessage) -> NetworkMessage {
  if !researchEnabled {
    return data
  }

  if isResearchBrowser(data.app) {
    return NetworkMessage(app: data.app, title: classifyResearch(data.title ?? "", url: data.url), url: nil)
  }

  // Non-browser: map app to study category when a map is provided;
  // otherwise keep app name and drop title (legacy behaviour).
  if researchAppCategoryMap.isEmpty {
    return NetworkMessage(app: data.app, title: nil, url: nil)
  }
  // Replace the raw app identity with its category — the app name is the
  // sensitive identifier for non-browser apps, so it must not be retained.
  return NetworkMessage(app: classifyApp(data.app), title: nil, url: nil)
}

func start() {
  // Arguments should be:
  //  - url + port
  //  - bucket_id
  //  - hostname
  //  - client_id
  let arguments = CommandLine.arguments

  // Check that we get the 4 required arguments plus any optional flags
  if arguments.count < 5 {
    print("Usage: aw-watcher-window <url> <bucket> <hostname> <client> [--exclude-title] [--exclude-titles <pattern> ...] [--exclude-apps <pattern> ...] [--research] [--research-category <pattern> <category> ...] [--research-app-category <app_name> <category> ...]")
    exit(1)
  }

  baseurl = arguments[1]
  bucketName = arguments[2]
  clientHostname = arguments[3]
  clientName = arguments[4]
  parseOptionalArguments(arguments.dropFirst(5))

  guard checkAccess() else {
    DispatchQueue.main.asyncAfter(deadline: .now() + 10) {
      start()
    }
    return
  }

  // The bucket is created by the heartbeat sender before its first send, and
  // retried with the heartbeats if the server is not up yet.

  // listen for changes in focused application
  NSWorkspace.shared.notificationCenter.addObserver(
    main,
    selector: #selector(main.focusedAppChanged(_:)),
    name: NSWorkspace.didActivateApplicationNotification,
    object: nil
  )

  main.reconcileCurrentForegroundApp(source: "startup")

  // Start the polling timer
  main.pollingTimer = Timer.scheduledTimer(timeInterval: 10.0, target: main, selector: #selector(main.pollActiveWindow), userInfo: nil, repeats: true)
}

func jsonPostRequest(_ url: URL) -> URLRequest {
  var urlRequest = URLRequest(url: url)
  urlRequest.httpMethod = "POST"
  urlRequest.addValue("application/json", forHTTPHeaderField: "Content-Type")
  // Set by the launcher. Not an argument, because `ps` shows those.
  if let authorization = ProcessInfo.processInfo.environment["AW_AUTHORIZATION"] {
    urlRequest.addValue(authorization, forHTTPHeaderField: "Authorization")
  }
  return urlRequest
}

// TODO might be better to have the python wrapper create this before launching the swift application
func createBucket() async throws {
  let payload = try! encoder.encode(
    Bucket(client: clientName, type: "currentwindow", hostname: clientHostname))

  let url = bucketURL(server: baseurl, bucket: bucketName)!
  let (_, response) = try await URLSession.shared.upload(for: jsonPostRequest(url), from: payload)
  let status = (response as! HTTPURLResponse).statusCode
  // 304: the bucket already exists
  guard (200...299).contains(status) || status == 304 else {
    throw HeartbeatError.error(msg: "Failed to create bucket: \(response)")
  }
}

/// Delivers heartbeats one at a time, in order, and keeps them when the
/// server is slow or not up yet (ActivityWatch/aw-watcher-window#160).
///
/// Before this, every poll and focus change spawned its own Task: when the
/// server stalled they piled up in parallel (six in flight were observed) and
/// a failed heartbeat was dropped, so the time until the next successful
/// send was credited to whatever window happened to be sent next. Now a
/// failed heartbeat is retried with backoff before anything newer is sent;
/// pulsetimes are computed at send time, relative to the last heartbeat the
/// server accepted, so the server-side merge still covers the gap.
/// Heartbeats collected while the server is unreachable (e.g. the watcher
/// starting before the server at login) are delivered when it comes back,
/// in order.
///
/// `enqueue` is synchronous and takes a lock, so the order of calls (all on
/// the main thread: poll timer and focus notifications) is the order of
/// delivery; an actor reached through detached Tasks would not guarantee
/// that. A single drain Task consumes the queue.
final class HeartbeatSender: @unchecked Sendable {
  /// Oldest pending heartbeats are dropped past this; ~28 h at one per 10 s.
  static let maxQueued = 10_000
  static let maxRetryDelay: TimeInterval = 60

  private let lock = NSLock()
  // Guarded by `lock`:
  private var queue: [Heartbeat] = []
  /// Taken from the queue and retried until the server accepts it. Kept
  /// apart from `queue` so dropping the oldest pending entry never touches
  /// the one being sent.
  private var inFlight: Heartbeat?
  private var draining = false
  private var lastEnqueued: Heartbeat?
  private var dropped = 0
  /// Set when an excluded app becomes frontmost; the next accepted heartbeat
  /// is sent with pulsetime 0 so the excluded interval stays a gap and is
  /// never merged into the preceding app's event. Guarded by `lock`.
  private var breakMerge = false
  // Only touched by the single drain task:
  private var lastSent: Heartbeat?
  private var bucketReady = false
  private var retryDelay: TimeInterval = 1

  func enqueue(_ heartbeat: Heartbeat) {
    lock.lock()
    defer { lock.unlock() }

    // Resizing a window fires a burst of sub-second events with unchanged
    // data; skip those. A changed window or title always goes through.
    if heartbeatIsThrottled(
      secondsSinceLast: lastEnqueued.map { heartbeat.timestamp.timeIntervalSince($0.timestamp) },
      dataUnchanged: lastEnqueued?.data == heartbeat.data
    ) {
      debug("skipping heartbeat, unchanged and within 0.5s of the last one")
      return
    }
    lastEnqueued = heartbeat

    if queue.count >= Self.maxQueued {
      queue.removeFirst()
      dropped += 1
    }
    queue.append(heartbeat)

    if !draining {
      draining = true
      Task { await self.drain() }
    }
  }

  /// Privacy: called when an excluded app becomes frontmost. Drops any pending
  /// heartbeats (they predate the exclusion) and forces the next accepted
  /// heartbeat to be sent with pulsetime 0, so the excluded interval stays a
  /// gap instead of being merged into the preceding app's event.
  func dropForExclusion() {
    lock.lock()
    defer { lock.unlock() }
    queue.removeAll()
    lastEnqueued = nil
    breakMerge = true
  }

  /// Reads and clears the break-merge flag under the lock.
  private func consumeBreakMerge() -> Bool {
    lock.lock()
    defer { lock.unlock() }
    let flag = breakMerge
    breakMerge = false
    return flag
  }

  /// The heartbeat to send next: the one still in flight, else the oldest
  /// pending one. Ends the drain (under the lock, so no enqueue is missed)
  /// when there is nothing left.
  private func next() -> Heartbeat? {
    lock.lock()
    defer { lock.unlock() }
    if inFlight == nil && !queue.isEmpty {
      inFlight = queue.removeFirst()
    }
    if inFlight == nil {
      draining = false
    }
    return inFlight
  }

  private func accepted() {
    lock.lock()
    inFlight = nil
    lock.unlock()
  }

  private func pendingCount() -> (queued: Int, dropped: Int) {
    lock.lock()
    defer { lock.unlock() }
    let d = dropped
    dropped = 0
    return (queue.count + (inFlight == nil ? 0 : 1), d)
  }

  private func drain() async {
    while let heartbeat = next() {
      do {
        if !bucketReady {
          try await createBucket()
          bucketReady = true
        }
        try await send(heartbeat)
        accepted()
        retryDelay = 1
      } catch {
        let (queued, dropped) = pendingCount()
        if dropped > 0 {
          log("Dropped \(dropped) oldest queued heartbeats (queue limit \(Self.maxQueued))")
        }
        log("Failed to send heartbeat (\(queued) queued), retrying in \(Int(retryDelay))s: \(error.localizedDescription)")
        try? await Task.sleep(nanoseconds: UInt64(retryDelay * 1_000_000_000))
        retryDelay = min(retryDelay * 2, Self.maxRetryDelay)
      }
    }
  }

  private func send(_ heartbeat: Heartbeat) async throws {
    if consumeBreakMerge() {
      // An excluded app was just frontmost: leave the excluded interval as a
      // gap. Send with pulsetime 0 so the server starts a fresh event instead
      // of merging this heartbeat into the preceding app across the gap.
      try await sendHeartbeatSingle(heartbeat, pulsetime: 0)
      lastSent = heartbeat
      return
    }

    // nil after sleep or any other long silence: the old event is not extended
    // and the new one starts fresh.
    let pulsetime = mergePulsetime(
      secondsSinceLastSent: lastSent.map { heartbeat.timestamp.timeIntervalSince($0.timestamp) })

    if let pulsetime = pulsetime, let last = lastSent, last.data != heartbeat.data {
      debug("sending old heartbeat for merging")
      // unlike the python aw-client library, we do not enforce a `commit_interval` and instead send the old event (which is not invalid)
      // at the current time with a pulse value equal to the time since this event was originally sent. The aw-server will then merge
      // this new event with the original event, extending the recorded time spent on this particular window/application.
      let refreshedOldHeartbeat = Heartbeat(
        // it is important to refresh the hearbeat using the timestamp where the user stopped working on the previous application
        // more info: https://github.com/ActivityWatch/aw-watcher-window/pull/69
        // we don't *think* this millisecond subtraction is necessary, but it may be:
        // https://github.com/ActivityWatch/aw-watcher-window/pull/69#discussion_r987064282
        timestamp: heartbeat.timestamp - 0.001,
        data: last.data
      )
      try await sendHeartbeatSingle(refreshedOldHeartbeat, pulsetime: pulsetime)
    }

    try await sendHeartbeatSingle(heartbeat, pulsetime: pulsetime ?? 0)
    lastSent = heartbeat
  }
}

let heartbeatSender = HeartbeatSender()

func sendHeartbeat(_ heartbeat: Heartbeat) {
  heartbeatSender.enqueue(heartbeat)
}

func sendHeartbeatSingle(_ heartbeat: Heartbeat, pulsetime: Double) async throws {
  let url = bucketURL(
    server: baseurl, bucket: bucketName, suffix: "/heartbeat?pulsetime=\(pulsetime)")!

  let payload = try! encoder.encode(heartbeat)
  let (_, response) = try await URLSession.shared.upload(for: jsonPostRequest(url), from: payload)

  guard (200...299).contains((response as! HTTPURLResponse).statusCode) else {
    throw HeartbeatError.error(msg: "Failed to send heartbeat: \(response)")
  }

  debug("[heartbeat] bucket: \(bucketName), timestamp: \(heartbeat.timestamp), pulsetime: \(round(pulsetime * 10) / 10), app: \(heartbeat.data.app), title: \(heartbeat.data.title ?? ""), url: \(heartbeat.data.url ?? "")")
}

class MainThing {
  var observer: AXObserver?
  var observedApp: AXUIElement?
  var foregroundApplication: NSRunningApplication?
  var oldWindow: AXUIElement?
  var titleNotificationRegistered = false
  var pollingTimer: Timer?
  var titleChurn = TitleChurnLimiter()
  var churnReadPending = false
  // Bumped on every focus event; settle re-reads from an older event are dropped.
  var settleGeneration = 0

  var trackedPID: pid_t? {
    return foregroundApplication?.processIdentifier
  }

  // list of chrome equivalent browsers
  let CHROME_BROWSERS = [
    "Google Chrome",
    "Google Chrome Canary",
    "Chromium",
    "Brave Browser",
  ]

  // Gecko-based browsers have no scripting interface for tabs, but expose the
  // current page URL on their accessibility tree's AXWebArea node
  let FIREFOX_BROWSERS = [
    "Firefox",
    "Firefox Developer Edition",
    "Firefox Nightly",
    "Zen",
    "Zen Browser",
    "LibreWolf",
    "Waterfox",
    "Floorp",
  ]

  // upper bound on accessibility elements examined per lookup, so a
  // pathological tree can't stall the watcher (the web area is typically
  // found within a few dozen elements)
  let AX_TRAVERSAL_LIMIT = 384

  // Search the window's accessibility tree breadth-first for an AXWebArea node
  // and return its AXURL, the URL of the loaded page. The top-level document's
  // web area sits shallow in Gecko's tree and is reached before any web areas
  // of nested iframes, so the first hit is the current page.
  // (there is no kAXWebAreaRole constant in HIServices; the role string is
  // defined by the browsers themselves)
  func geckoURL(window: AXUIElement) -> String? {
    var queue: [AXUIElement] = [window]
    var index = 0
    while index < queue.count && index < AX_TRAVERSAL_LIMIT {
      let element = queue[index]
      index += 1

      var roleRef: AnyObject?
      AXUIElementCopyAttributeValue(element, kAXRoleAttribute as CFString, &roleRef)
      if axString(roleRef) == "AXWebArea" {
        var urlRef: AnyObject?
        AXUIElementCopyAttributeValue(element, kAXURLAttribute as CFString, &urlRef)
        if let url = urlRef as? NSURL {
          return url.absoluteString
        }
        // no URL on the web area (e.g. page still loading); stop rather than
        // keep searching, since a deeper hit would be an iframe's web area
        return axString(urlRef)
      }

      var childrenRef: AnyObject?
      AXUIElementCopyAttributeValue(element, kAXChildrenAttribute as CFString, &childrenRef)
      if let children = childrenRef as? [AXUIElement] {
        queue.append(contentsOf: children)
      }
    }
    return nil
  }

  // Zoom's bundle identifier; its meeting window is always titled "Zoom
  // Meeting". (localizedName is "Zoom" although the bundle is named zoom.us,
  // so the identifier is the stable way to recognise it.)
  let ZOOM_BUNDLE_IDS = ["us.zoom.xos"]

  // Return the meeting topic shown in this Zoom window, or nil. Only direct
  // children are read (the full tree is too slow), searched from the end
  // because participant tiles come first. Don't log the topic here: it hasn't
  // been through the title exclusion rules yet.
  func zoomMeetingTopic(window: AXUIElement) -> String? {
    var identifierRef: AnyObject?
    AXUIElementCopyAttributeValue(window, kAXIdentifierAttribute as CFString, &identifierRef)
    guard isZoomMeetingWindow(identifier: axString(identifierRef)) else { return nil }

    let started = Date()
    var childrenRef: AnyObject?
    AXUIElementCopyAttributeValue(window, kAXChildrenAttribute as CFString, &childrenRef)
    let children = (childrenRef as? [AXUIElement]) ?? []

    var examined = 0
    var topic: String? = nil
    for child in children.reversed() {
      examined += 1
      var childIdentifierRef: AnyObject?
      AXUIElementCopyAttributeValue(child, kAXIdentifierAttribute as CFString, &childIdentifierRef)
      if axString(childIdentifierRef) == ZOOM_MEETING_TOPIC_IDENTIFIER {
        var descriptionRef: AnyObject?
        AXUIElementCopyAttributeValue(child, kAXDescriptionAttribute as CFString, &descriptionRef)
        topic = axString(descriptionRef)
        break
      }
    }

    let elapsedMs = Int(Date().timeIntervalSince(started) * 1000)
    debug("Zoom meeting window: examined \(examined) of \(children.count) children in \(elapsedMs) ms, topic found: \(topic != nil)")
    return topic
  }

  lazy var safariPrivateFormats: [PrivateTitleFormat] = {
    let formats = safariPrivateTitleFormats(
      resources: "/System/Library/PrivateFrameworks/Safari.framework/Resources")
    if formats.isEmpty {
      error("Can't tell private Safari windows apart, so no Safari title or URL is recorded")
    }
    return formats
  }()

  // The titles of the focused and the main window. Asked anew on every call, as the
  // window in front can change at any time. The main window stays the browser window
  // while a panel or dialog has the focus.
  func safariTitles(_ application: NSRunningApplication) -> [String?] {
    let safari = AXUIElementCreateApplication(application.processIdentifier)
    return [kAXFocusedWindowAttribute, kAXMainWindowAttribute].map { (attribute: String) -> String? in
      var window: AnyObject?
      AXUIElementCopyAttributeValue(safari, attribute as CFString, &window)
      guard let element = axElement(window) else { return nil }
      var title: AnyObject?
      AXUIElementCopyAttributeValue(element, kAXTitleAttribute as CFString, &title)
      return axString(title)
    }
  }

  func isSafariPrivate(_ application: NSRunningApplication, readTitle: String?) -> Bool? {
    let titles = safariTitles(application)
    return safariIsPrivate(
      focusedTitle: titles[0], otherTitles: [readTitle, titles[1]], formats: safariPrivateFormats)
  }

  func elementPID(_ element: AXUIElement) -> pid_t? {
    var pid: pid_t = 0
    return AXUIElementGetPid(element, &pid) == .success ? pid : nil
  }

  @objc func pollActiveWindow() {
    reconcileCurrentForegroundApp(source: "poll")
  }

  @objc func focusedAppChanged(_ notification: Notification) {
    let notificationApplication = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
    if let application = notificationApplication, !application.isTerminated {
      reconcileForegroundApp(application: application, source: "activation")
    } else {
      log("Activation notification lacked a live application; falling back to current foreground app")
      reconcileCurrentForegroundApp(source: "activation-fallback")
    }
    scheduleSettleReads()
  }

  // Re-read the foreground window shortly after a focus event, because the
  // first read can still see the previous window or fail to read AX at all
  // (ActivityWatch/aw-watcher-window#183). A newer focus event supersedes the
  // pending re-reads of an older one.
  func scheduleSettleReads() {
    settleGeneration += 1
    let generation = settleGeneration
    for delay in focusSettleDelays {
      DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
        guard let self = self, self.settleGeneration == generation else { return }
        self.reconcileCurrentForegroundApp(source: "settle")
      }
    }
  }

  // Read the window again once a held title may be recorded. Without it a title that
  // has stopped changing waits for the 10 s poll, which can come just before the
  // interval is over and then misses it by a whole period.
  func scheduleChurnRead(after delay: TimeInterval) {
    if churnReadPending { return }
    churnReadPending = true
    DispatchQueue.main.asyncAfter(deadline: .now() + delay + 0.1) { [weak self] in
      guard let self = self else { return }
      self.churnReadPending = false
      self.reconcileCurrentForegroundApp(source: "churn")
    }
  }

  func reconcileCurrentForegroundApp(source: String) {
    guard let application = NSWorkspace.shared.frontmostApplication, !application.isTerminated else {
      log("Failed to get a live foreground application from \(source)")
      return
    }
    reconcileForegroundApp(application: application, source: source)
  }

  func reconcileForegroundApp(application: NSRunningApplication, source: String) {
    let pid = application.processIdentifier
    // An app that is still starting answers the accessibility calls below only
    // seconds later. That wait is time in this app, not in the previous one.
    let cameToFront = trackedPID == pid ? nil : Date.now
    let action = foregroundReconciliationAction(
      trackedPID: trackedPID,
      observerAvailable: observer != nil,
      candidatePID: pid
    )

    if action == .rebuildObserver {
      debug("Rebuilding AX observer for pid \(pid) from \(source)")
      rebuildObserver(for: application)
    }
    // Always bind identity here, including when observer install failed:
    // heartbeats must still track the live foreground app.
    foregroundApplication = application
    refreshFocusedWindow(for: application, cameToFront: cameToFront)
  }

  func tearDownObserver() {
    // Unregister notifications before dropping the observer. Removing only the
    // run-loop source leaves the Mach receive port alive; AX events then queue
    // up to qlimit (1024) and leak wired memory (#139). AXObserverCreate also
    // overwrites the out-pointer without CFRelease, so the previous observer
    // must be niled first.
    if let previous = observer {
      if let window = oldWindow {
        AXObserverRemoveNotification(previous, window, kAXTitleChangedNotification as CFString)
      }
      if let app = observedApp {
        AXObserverRemoveNotification(previous, app, kAXFocusedWindowChangedNotification as CFString)
      }
      CFRunLoopRemoveSource(
        RunLoop.current.getCFRunLoop(),
        AXObserverGetRunLoopSource(previous),
        CFRunLoopMode.defaultMode
      )
    }
    oldWindow = nil
    observedApp = nil
    observer = nil
    titleNotificationRegistered = false
  }

  func rebuildObserver(for application: NSRunningApplication) {
    tearDownObserver()

    let pid = application.processIdentifier
    let focusedApp = AXUIElementCreateApplication(pid)
    var newObserver: AXObserver?
    let createResult = AXObserverCreate(
      pid,
      {
        (
          axObserver: AXObserver,
          axElement: AXUIElement,
          notification: CFString,
          userData: UnsafeMutableRawPointer?
        ) -> Void in
        guard let userData = userData else {
          log("Missing AX observer userData")
          return
        }
        let watcher = Unmanaged<MainThing>.fromOpaque(userData).takeUnretainedValue()
        watcher.handleAXNotification(
          observer: axObserver,
          element: axElement,
          notification: notification
        )
      },
      &newObserver
    )

    guard createResult == .success, let newObserver = newObserver else {
      log("Failed to create AX observer for pid \(pid): \(createResult.rawValue)")
      return
    }

    let selfPtr = UnsafeMutableRawPointer(Unmanaged.passUnretained(self).toOpaque())
    let addResult = AXObserverAddNotification(
      newObserver,
      focusedApp,
      kAXFocusedWindowChangedNotification as CFString,
      selfPtr
    )
    guard addResult == .success || addResult == .notificationAlreadyRegistered else {
      log("Failed to observe focused-window changes for pid \(pid): \(addResult.rawValue)")
      // Never installed into the run loop, so do not CFRunLoopRemoveSource.
      // AXObserver is Swift-ARC-managed (see the Create-overwrite warning
      // on tearDownObserver). Parking it on `observer` and nilling is the
      // release; CFRelease would double-free.
      observer = newObserver
      observer = nil
      return
    }

    observer = newObserver
    observedApp = focusedApp
    CFRunLoopAddSource(
      RunLoop.current.getCFRunLoop(),
      AXObserverGetRunLoopSource(newObserver),
      CFRunLoopMode.defaultMode
    )
  }

  func refreshFocusedWindow(for application: NSRunningApplication, cameToFront: Date? = nil) {
    guard trackedPID == application.processIdentifier else {
      debug("Ignoring focused-window refresh for stale pid \(application.processIdentifier)")
      return
    }

    let focusedApp = AXUIElementCreateApplication(application.processIdentifier)
    var focusedWindowValue: AnyObject?
    let result = AXUIElementCopyAttributeValue(
      focusedApp,
      kAXFocusedWindowAttribute as CFString,
      &focusedWindowValue
    )
    let focusedWindow: AXUIElement? = (result == .success) ? axElement(focusedWindowValue) : nil
    updateFocusedWindow(focusedWindow, for: application, cameToFront: cameToFront)
  }

  func updateFocusedWindow(_ window: AXUIElement?, for application: NSRunningApplication, cameToFront: Date?) {
    guard trackedPID == application.processIdentifier else {
      debug("Ignoring focused-window update for stale pid \(application.processIdentifier)")
      return
    }

    var windowChanged = oldWindow == nil || window == nil
    if let oldWindow = oldWindow, let window = window {
      windowChanged = !CFEqual(oldWindow, window)
    } else if oldWindow == nil && window == nil {
      windowChanged = false
    }

    let attemptTitleRegistration = shouldAttemptTitleNotificationRegistration(
      hasObserver: observer != nil,
      windowPresent: window != nil,
      windowChanged: windowChanged,
      titleNotificationRegistered: titleNotificationRegistered
    )

    if attemptTitleRegistration, let observer = observer {
      if windowChanged, let previous = oldWindow {
        AXObserverRemoveNotification(observer, previous, kAXTitleChangedNotification as CFString)
      }
      if let window = window {
        let selfPtr = UnsafeMutableRawPointer(Unmanaged.passUnretained(self).toOpaque())
        let addResult = AXObserverAddNotification(
          observer,
          window,
          kAXTitleChangedNotification as CFString,
          selfPtr
        )
        if addResult == .success || addResult == .notificationAlreadyRegistered {
          titleNotificationRegistered = true
        } else {
          log("Failed to observe title changes for pid \(application.processIdentifier): \(addResult.rawValue)")
          titleNotificationRegistered = false
        }
      } else {
        titleNotificationRegistered = false
      }
    }

    oldWindow = window
    emitHeartbeat(application: application, window: window, cameToFront: cameToFront)
  }

  func handleAXNotification(
    observer callbackObserver: AXObserver,
    element: AXUIElement,
    notification: CFString
  ) {
    guard let application = foregroundApplication,
          let currentObserver = observer,
          CFEqual(callbackObserver, currentObserver),
          axCallbackBelongsToForeground(trackedPID: trackedPID, elementPID: elementPID(element)) else {
      debug("Ignoring stale AX callback")
      return
    }

    if notification == kAXFocusedWindowChangedNotification as CFString {
      refreshFocusedWindow(for: application)
      scheduleSettleReads()
    } else if notification == kAXTitleChangedNotification as CFString {
      // Title notifications are registered on one window at a time. A queued
      // callback from the previous window of this PID still matches the
      // observer+PID guard above; reject it unless it is the focused window.
      let elementIsFocusedWindow = oldWindow.map { CFEqual($0, element) } ?? false
      guard axTitleCallbackBelongsToFocusedWindow(
        hasFocusedWindow: oldWindow != nil,
        elementIsFocusedWindow: elementIsFocusedWindow
      ) else {
        debug("Ignoring stale title-change callback from a previous window")
        return
      }
      emitHeartbeat(application: application, window: element)
    }
  }

  func emitHeartbeat(application: NSRunningApplication, window: AXUIElement?, cameToFront: Date? = nil) {
    guard trackedPID == application.processIdentifier else {
      debug("Ignoring heartbeat for stale pid \(application.processIdentifier)")
      return
    }

    let applicationName = application.localizedName ?? application.bundleIdentifier ?? ""
    // App exclusion is a privacy guarantee and must run before reading titles
    // or browser context. Match the real app identity, before incognito or
    // research filtering can replace it, and break the heartbeat merge chain
    // so the excluded interval stays a gap (ActivityWatch/aw-watcher-window#156).
    if appShouldBeExcluded(applicationName) {
      heartbeatSender.dropForExclusion()
      titleChurn.reset()
      return
    }

    // Calculate now before optional browser scripting, which may take time.
    let nowTime = cameToFront ?? Date.now
    var windowTitle: AnyObject?
    if let window = window {
      AXUIElementCopyAttributeValue(window, kAXTitleAttribute as CFString, &windowTitle)
    }

    var data = NetworkMessage(app: applicationName, title: axString(windowTitle) ?? "")
    // Set only when a branch below may have replaced the AX title, so title
    // exclusion rules can still be matched against the original.
    var originalTitle: String? = nil

    if CHROME_BROWSERS.contains(applicationName) {
      debug("Chrome browser detected, extracting URL and title")
      // Address the running process by PID and bail if it already quit: a
      // bundle-identifier target makes ScriptingBridge relaunch a browser that just quit.
      guard !application.isTerminated else {
        log("Chrome is no longer running, skipping scripting request")
        return
      }
      if let chromeObject = SBApplication.init(processIdentifier: application.processIdentifier) as? ChromeProtocol,
         let windows = chromeObject.windows,
         let frontWindow = windows().first,
         let activeTab = frontWindow.activeTab {
        if frontWindow.mode == "incognito" {
          data = NetworkMessage(app: "", title: "")
        } else {
          data.url = activeTab.URL
          if let tabTitle = activeTab.title, tabTitle != "", data.title != tabTitle {
            data.title = tabTitle
          }
        }
      } else {
        // ScriptingBridge is the only incognito detector. Keep app identity so
        // foreground tracking stays coherent, but drop AX title/URL.
        let fallback = browserHeartbeatAfterContextFailure(app: applicationName)
        log("Failed to read Chrome context; emitting foreground heartbeat without title or URL")
        data = NetworkMessage(app: fallback.app, title: fallback.title, url: fallback.url)
      }
    } else if applicationName == "Safari" {
      debug("Safari browser detected, extracting URL and title")
      // Address the running process by PID and bail if it already quit: a
      // bundle-identifier target makes ScriptingBridge relaunch a browser that just quit.
      guard !application.isTerminated else {
        log("Safari is no longer running, skipping scripting request")
        return
      }
      // Only the accessibility title tells a private window, so it is checked first:
      // a private page is not even asked for.
      var isPrivate = isSafariPrivate(application, readTitle: data.title)
      var page: (url: String?, title: String?)?
      if isPrivate == false,
         let safariObject = SBApplication.init(processIdentifier: application.processIdentifier) as? SafariApplication,
         let windows = safariObject.windows,
         let frontWindow = windows().first,
         safariShows(windowName: frontWindow.name, titles: safariTitles(application)),
         let activeTab = frontWindow.currentTab {
        page = (activeTab.URL, activeTab.name)
        // Safari answered for its front window, which may be another one by now
        isPrivate = isSafariPrivate(application, readTitle: data.title)
      }
      if isPrivate == true {
        // Stored like Chrome incognito
        data = NetworkMessage(app: "", title: "")
      } else if isPrivate == false, let page = page {
        data.url = page.url
        if let tabTitle = page.title, tabTitle != "", data.title != tabTitle {
          data.title = tabTitle
        }
      } else {
        // Same fallback as Chrome: keep app identity, drop AX title/URL.
        let fallback = browserHeartbeatAfterContextFailure(app: applicationName)
        log("Failed to read Safari context; emitting foreground heartbeat without title or URL")
        data = NetworkMessage(app: fallback.app, title: fallback.title, url: fallback.url)
      }
    } else if FIREFOX_BROWSERS.contains(applicationName), let window = window {
      debug("Firefox-based browser detected, extracting URL from accessibility tree")

      // Private windows are intentionally not blanked here (unlike Chrome
      // incognito). Gecko does not mark them in the accessibility tree; the
      // window title's "Private Browsing" suffix is the signal exclude-title
      // rules match. geckoURL == nil means the AX tree is not ready yet, not
      // that the window is private — dropping the title would hide that suffix.
      data.url = geckoURL(window: window)

      if data.url == nil {
        // Newer Gecko builds instantiate their accessibility engine lazily and
        // no longer treat plain tree walks as an assistive client, leaving the
        // window's AX tree without any web content. Requesting
        // AXEnhancedUserInterface (as VoiceOver does) turns the engine on; the
        // call may report an error while the engine spins up, but the tree is
        // populated for subsequent polls and stays on for the browser session.
        let axApp = AXUIElementCreateApplication(application.processIdentifier)
        AXUIElementSetAttributeValue(axApp, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
      }
    } else if ZOOM_BUNDLE_IDS.contains(application.bundleIdentifier ?? ""), !researchEnabled, !excludeTitle, let window = window {
      // Zoom titles every meeting window "Zoom Meeting"; record the meeting's
      // topic instead when the focused window exposes one. Skipped when the
      // title is going to be discarded anyway (research mode, exclude-title).
      let windowTitle = data.title ?? ""
      originalTitle = windowTitle
      data.title = zoomMeetingTitle(topic: zoomMeetingTopic(window: window), windowTitle: windowTitle)
    }

    let unfiltered = data
    if researchEnabled {
      data = applyResearchFilter(data)
    } else if excludeTitle || titlesForExclusionCheck(finalTitle: data.title ?? "", originalTitle: originalTitle).contains(where: titleShouldBeExcluded) {
      data.title = "excluded"
      // the URL identifies the page at least as precisely as the title does,
      // so an excluded window must not report it either
      data.url = nil
    }

    // After the exclusion and research rules, which saw every title.
    let churnNow = ProcessInfo.processInfo.systemUptime
    guard titleChurn.admits(
      app: data.app, title: data.title ?? "", url: data.url, plain: data == unfiltered,
      now: churnNow
    ) else {
      debug("holding back a title that keeps changing: \(data.title ?? "")")
      scheduleChurnRead(after: titleChurn.holdRemaining(now: churnNow))
      return
    }
    sendHeartbeat(Heartbeat(timestamp: nowTime, data: data))
  }

  deinit {
    pollingTimer?.invalidate()
    tearDownObserver()
  }
}

// TODO I believe this is handled by the python wrapper so it isn't needed here
func checkAccess() -> Bool {
  if hasPromptedForAccess {
    return AXIsProcessTrusted()
  }
  hasPromptedForAccess = true
  let checkOptPrompt = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as NSString
  let options = [checkOptPrompt: true]
  let accessEnabled = AXIsProcessTrustedWithOptions(options as CFDictionary?)
  return accessEnabled
}

// Use an explicit entry point for the two-file build. Globals such as
// heartbeatSender are lazily initialized before use, rather than depending on
// reaching their declarations before entering a non-returning top-level loop.
@main
struct ActivityWatchMacOSWatcher {
  static func main() {
    start()
    RunLoop.main.run()
  }
}
