"""Run the helpers' Safari code against stand-in windows, without Safari itself."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest


SWIFTC = shutil.which("swiftc")
PACKAGE = Path(__file__).parents[1] / "aw_watcher_window"
SOURCE = (PACKAGE / "macos.swift").read_text(encoding="utf-8")
JXA = (PACKAGE / "printAppStatus.jxa").read_text(encoding="utf-8")

# What the helper's Safari code calls, with windows the test sets
STAND_INS = """
import Foundation

let kAXFocusedWindowAttribute = "AXFocusedWindow"
let kAXMainWindowAttribute = "AXMainWindow"
let kAXTitleAttribute = "AXTitle"

final class AXUIElement {
  let title: String
  init(_ title: String) { self.title = title }
}
var focusedTitle = ""
var mainTitle = ""
func AXUIElementCreateApplication(_ pid: Int32) -> AXUIElement { AXUIElement("") }
@discardableResult
func AXUIElementCopyAttributeValue(_ element: AXUIElement, _ attribute: CFString, _ value: inout AnyObject?) -> Int {
  switch attribute as String {
  case kAXFocusedWindowAttribute: value = AXUIElement(focusedTitle)
  case kAXMainWindowAttribute: value = AXUIElement(mainTitle)
  default: value = element.title as NSString
  }
  return 0
}
func axElement(_ value: AnyObject?) -> AXUIElement? { value as? AXUIElement }
func axString(_ value: AnyObject?) -> String? { value as? String }

var windowName = ""
var pageReads = 0
var whileReading = {}
struct SafariTab {
  let URL: String? = "https://example.com/"
  let name: String? = "Example"
}
struct SafariWindow {
  var name: String? { windowName }
  var currentTab: SafariTab? {
    pageReads += 1
    whileReading()
    return SafariTab()
  }
}
protocol SafariApplication { var windows: (() -> [SafariWindow])? { get } }
struct SBApplication: SafariApplication {
  init?(processIdentifier: Int32) {}
  var windows: (() -> [SafariWindow])? { { [SafariWindow()] } }
}
struct NSRunningApplication {
  let processIdentifier: Int32 = 1
  let isTerminated = false
}
func log(_ message: String) {}
func error(_ message: String) {}
"""

SCENARIOS = """
let helper = Helper()
var failures = 0
func visit(_ what: String, focused: String, main: String? = nil, name: String,
           expected: NetworkMessage, reads: Int, during: @escaping () -> Void = {}) {
  (focusedTitle, mainTitle, windowName) = (focused, main ?? focused, name)
  pageReads = 0
  whileReading = during
  helper.heartbeat(title: focused)
  if helper.data != expected || pageReads != reads {
    failures += 1
    print("\\(what): \\(helper.data), page read \\(pageReads) times")
  }
}

let page = NetworkMessage(app: "Safari", title: "Example", url: "https://example.com/")
let appOnly = NetworkMessage(app: "Safari", title: "")
let incognito = NetworkMessage(app: "", title: "")

// Safari's real strings: a wrong path leaves nothing to recognise private windows by
if helper.safariPrivateFormats.count < 30 {
  failures += 1
  print("only \\(helper.safariPrivateFormats.count) private title formats read from Safari")
}

visit("normal window", focused: "Example", name: "Example", expected: page, reads: 1)
visit("profile window", focused: "Work — Example", name: "Example", expected: page, reads: 1)
visit("profile window named with it", focused: "Work — Example", name: "Work — Example", expected: page, reads: 1)
visit("panel over a normal window", focused: "Downloads", main: "Example", name: "Example", expected: page, reads: 1)
visit("private window", focused: "Secret, Private Browsing", name: "Secret", expected: incognito, reads: 0)
visit("panel over a private window", focused: "Downloads", main: "Secret, Private Browsing", name: "Secret",
      expected: incognito, reads: 0)
visit("fullscreen video of a private window", focused: "", main: "Secret, Private Browsing", name: "Secret",
      expected: incognito, reads: 0)
visit("Settings over a private window", focused: "Extensions", name: "Secret", expected: appOnly, reads: 0)
visit("Settings over a normal window", focused: "Extensions", name: "Example", expected: appOnly, reads: 0)
visit("window without a title", focused: "", name: "", expected: appOnly, reads: 0)
visit("title still changing", focused: "Example", name: "Loading", expected: appOnly, reads: 0)
visit("private window comes to the front while the page is read", focused: "Example", name: "Example",
      expected: incognito, reads: 1) {
  (focusedTitle, mainTitle) = ("Secret, Private Browsing", "Secret, Private Browsing")
}
exit(failures == 0 ? 0 : 1)
"""


# Linux runners have swiftc too, but no Safari
@pytest.mark.skipif(
    sys.platform != "darwin" or SWIFTC is None, reason="needs macOS and its Swift compiler"
)
def test_swift_records_only_the_safari_window_in_front(tmp_path):
    message = SOURCE.split("struct NetworkMessage:", 1)[1].split("struct Heartbeat", 1)[0]
    members = SOURCE.split("  lazy var safariPrivateFormats", 1)[1].split("  func elementPID", 1)[0]
    branch = SOURCE.split('debug("Safari browser detected, extracting URL and title")', 1)[1]
    branch = branch.split("    } else if FIREFOX_BROWSERS", 1)[0]
    program = tmp_path / "main.swift"
    program.write_text(
        STAND_INS
        + "struct NetworkMessage:" + message
        + "class Helper {\n  var data = NetworkMessage(app: \"\")\n"
        + "  lazy var safariPrivateFormats" + members
        + "  func heartbeat(title: String?) {\n"
        + "    let application = NSRunningApplication()\n"
        + "    let applicationName = \"Safari\"\n"
        + "    data = NetworkMessage(app: applicationName, title: title)\n"
        + branch
        + "  }\n}\n"
        + SCENARIOS,
        encoding="utf-8",
    )
    executable = tmp_path / "safari-tests"
    subprocess.run(
        [SWIFTC, str(program), str(PACKAGE / "macos_state.swift"), "-o", str(executable)],
        check=True,
    )
    result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
def test_jxa_reads_the_private_title_formats_of_safari(tmp_path):
    function = JXA.split("function readSafariFormats() {", 1)[1].split("\n}\n", 1)[0]
    script = tmp_path / "formats.js"
    # Foundation only: no application is scripted
    script.write_text(
        "function readSafariFormats() {" + function + "\n}\nreadSafariFormats().length;\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert int(result.stdout) >= 30

from aw_watcher_window import macos_applescript


def _formats():
    # Like Safari's real Localizable.strings: %@ is the page title.
    return [("", ", Private Browsing"), ("ส่วนตัว", "")]


class _Script:
    """Stands in for the compiled AppleScript and what System Events tells it."""

    def __init__(self, app, title):
        self.output = app + "\n" + title

    def executeAndReturnError_(self, _):
        return self, None

    def stringValue(self):
        return self.output


@pytest.fixture
def get_info(monkeypatch):
    monkeypatch.setattr(macos_applescript, "_safari_private_formats", _formats())
    monkeypatch.setattr(
        macos_applescript,
        "_inspector_prefixes",
        ("Web Inspector — ", "Inspector web: "),
    )

    def get(app, title):
        monkeypatch.setattr(macos_applescript, "script", _Script(app, title))
        return macos_applescript.getInfo()

    return get


@pytest.mark.parametrize(
    "title",
    # Thai format puts the marker before the title.
    ["Secret, Private Browsing", "ส่วนตัวSecret"],
)
def test_applescript_private_safari_title_is_hidden(get_info, title):
    assert get_info("Safari", title) == {
        "app": "Safari",
        "title": "",
        "incognito": True,
    }


@pytest.mark.parametrize(
    "title",
    [
        "Web Inspector — https://secret.example",
        "Inspector web: secret.example — Secret",
    ],
)
def test_applescript_web_inspector_title_is_hidden(get_info, title):
    assert get_info("Safari", title) == {"app": "Safari", "title": ""}


@pytest.mark.parametrize(
    "app,title",
    [
        ("Safari", "Example"),
        ("Safari", "How to use Private Browsing in Safari"),
        ("Safari", "Extensions"),
        ("NotSafari", "Secret, Private Browsing"),
        ("NotSafari", "Web Inspector — https://example.com"),
    ],
)
def test_applescript_other_titles_are_unchanged(get_info, app, title):
    assert get_info(app, title) == {"app": app, "title": title}


def test_applescript_unreadable_formats_hide_safari_title(get_info, monkeypatch):
    monkeypatch.setattr(macos_applescript, "_safari_private_formats", [])
    assert get_info("Safari", "Example") == {"app": "Safari", "title": ""}


def test_applescript_unreadable_inspector_formats_keep_other_titles(
    get_info, monkeypatch
):
    monkeypatch.setattr(macos_applescript, "_inspector_prefixes", None)
    monkeypatch.setattr(macos_applescript, "_INSPECTOR_RESOURCES", ("/nonexistent/",))
    assert get_info("Safari", "Example") == {"app": "Safari", "title": "Example"}


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
def test_applescript_reads_the_private_title_formats_of_safari(monkeypatch):
    monkeypatch.setattr(macos_applescript, "_safari_private_formats", None)
    formats = macos_applescript._load_safari_private_formats()
    assert len(formats) >= 30
    assert any(
        prefix == "" and suffix == ", Private Browsing"
        for prefix, suffix in formats
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
def test_applescript_reads_the_title_formats_of_web_inspector(monkeypatch):
    monkeypatch.setattr(macos_applescript, "_inspector_prefixes", None)
    prefixes = macos_applescript._load_inspector_prefixes()
    assert len(prefixes) >= 30
    assert "Web Inspector — " in prefixes
    assert "Inspector web: " in prefixes
    # Slovak: a local page's inspector and a remote one's
    assert "Webový inšpektor — " in prefixes
    assert "Webový inšpektor – " in prefixes
