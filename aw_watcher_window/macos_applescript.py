import logging
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from Foundation import NSAppleScript, NSDictionary, NSFileManager
except ImportError:  # not macOS / no PyObjC
    NSAppleScript = NSDictionary = NSFileManager = None

logger = logging.getLogger(__name__)

# the applescript version of the macos strategy is kept here until the jxa
# approach is proven out in production environments
# https://github.com/ActivityWatch/aw-watcher-window/pull/52

source = """
global frontApp, frontAppName, windowTitle

set windowTitle to ""
tell application "System Events"
    set frontApp to first application process whose frontmost is true
    set frontAppName to name of frontApp
    tell process frontAppName
        try
            tell (1st window whose value of attribute "AXMain" is true)
                set windowTitle to value of attribute "AXTitle"
            end tell
        end try
    end tell
end tell

return frontAppName & "
" & windowTitle
"""

script = None

_SAFARI_RESOURCES = "/System/Library/PrivateFrameworks/Safari.framework/Resources/"
# The inspector of a local page has its title in WebCore, that of a remote one in
# WebInspector. Some translations differ, e.g. in the dash.
_INSPECTOR_RESOURCES = (
    "/System/Library/Frameworks/WebKit.framework/Frameworks/WebCore.framework/Resources/",
    "/System/Library/PrivateFrameworks/WebInspector.framework/Resources/",
)
_INSPECTOR_KEYS = (
    "Web Inspector — %@",
    "Web Inspector — %@ — %@",
    "Web Inspector — %@ — %@ — %@",
)
_PLACEHOLDER = re.compile(r"%(?:\[[a-z]+\])?@")

_safari_private_formats: Optional[List[Tuple[str, str]]] = None
_inspector_prefixes: Optional[Tuple[str, ...]] = None


def _read_tables(resources: str) -> List[Any]:
    """Read a framework's Localizable.strings in every localization."""
    if NSFileManager is None:
        return []
    try:
        folders = (
            NSFileManager.defaultManager().contentsOfDirectoryAtPath_error_(
                resources, None
            )[0]
            or []
        )
    except Exception:
        folders = []

    tables = (
        NSDictionary.dictionaryWithContentsOfFile_(
            resources + str(folder) + "/Localizable.strings"
        )
        for folder in folders
        if str(folder).endswith(".lproj")
    )
    return [table for table in tables if table is not None]


def _load_safari_private_formats() -> List[Tuple[str, str]]:
    """Read Safari's private-browsing title formats from all localizations."""
    global _safari_private_formats
    if _safari_private_formats is not None:
        return _safari_private_formats

    formats: List[Tuple[str, str]] = []
    for table in _read_tables(_SAFARI_RESOURCES):
        fmt = table.objectForKey_("%@, Private Browsing")
        if not fmt:
            continue
        parts = _PLACEHOLDER.split(str(fmt))
        if len(parts) == 2 and "".join(parts):
            formats.append((parts[0], parts[1]))

    _safari_private_formats = formats
    if not formats and NSFileManager is not None:
        logger.warning(
            "Can't tell private Safari windows apart, so no Safari title is recorded"
        )
    return formats


def _load_inspector_prefixes() -> Tuple[str, ...]:
    """Read how Web Inspector's window titles begin in all localizations."""
    global _inspector_prefixes
    if _inspector_prefixes is not None:
        return _inspector_prefixes

    prefixes = set()
    for resources in _INSPECTOR_RESOURCES:
        for table in _read_tables(resources):
            for key in _INSPECTOR_KEYS:
                parts = _PLACEHOLDER.split(str(table.objectForKey_(key) or ""))
                if len(parts) > 1 and parts[0]:
                    prefixes.add(parts[0])

    _inspector_prefixes = tuple(sorted(prefixes))
    if not prefixes and NSFileManager is not None:
        logger.warning(
            "Can't recognise Web Inspector windows, so their titles are recorded"
        )
    return _inspector_prefixes


def _safari_private(
    title: Optional[str], formats: List[Tuple[str, str]]
) -> Optional[bool]:
    """Whether a Safari window title is private. None if there's no telling."""
    if title is None or not formats:
        return None
    return any(
        title.startswith(prefix) and title.endswith(suffix)
        for prefix, suffix in formats
    )


def _apply_safari_privacy(info: Dict[str, str]) -> Dict[str, Any]:
    if info.get("app") != "Safari":
        return info

    title = info.get("title")
    formats = _load_safari_private_formats()
    is_private = _safari_private(title, formats)

    if is_private:
        return {"app": info["app"], "title": "", "incognito": True}
    if is_private is None:
        # No formats or no title: can't tell, so don't record the title.
        return {"app": info["app"], "title": ""}
    # A separate Web Inspector window has the page address in its title
    if info["title"].startswith(_load_inspector_prefixes()):
        return {"app": info["app"], "title": ""}
    return info


def getInfo() -> Dict[str, Any]:
    # Cache compiled script
    global script
    if script is None:
        script = NSAppleScript.alloc().initWithSource_(source)

    # Call script
    result, errorinfo = script.executeAndReturnError_(None)
    if errorinfo:
        raise Exception(errorinfo)
    output = result.stringValue()

    # Ensure there's no extra newlines in the output
    assert len(output.split("\n")) == 2

    app = getApp(output)
    title = getTitle(output)

    return _apply_safari_privacy({"app": app, "title": title})


def getApp(info: str) -> str:
    return info.split('\n')[0]


def getTitle(info: str) -> str:
    return info.split('\n')[1]


if __name__ == "__main__":
    info = getInfo()
    print(info)
