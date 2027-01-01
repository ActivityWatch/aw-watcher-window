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
_PLACEHOLDER = re.compile(r"%(?:\[[a-z]+\])?@")

_safari_private_formats: Optional[List[Tuple[str, str]]] = None


def _load_safari_private_formats() -> List[Tuple[str, str]]:
    """Read Safari's private-browsing title formats from all localizations."""
    global _safari_private_formats
    if _safari_private_formats is not None:
        return _safari_private_formats

    formats: List[Tuple[str, str]] = []
    if NSFileManager is None:
        _safari_private_formats = formats
        return formats
    try:
        folders = (
            NSFileManager.defaultManager().contentsOfDirectoryAtPath_error_(
                _SAFARI_RESOURCES, None
            )[0]
            or []
        )
    except Exception:
        folders = []

    for folder in folders:
        name = str(folder)
        if not name.endswith(".lproj"):
            continue
        table = NSDictionary.dictionaryWithContentsOfFile_(
            _SAFARI_RESOURCES + name + "/Localizable.strings"
        )
        if table is None:
            continue
        fmt = table.objectForKey_("%@, Private Browsing")
        if not fmt:
            continue
        parts = _PLACEHOLDER.split(str(fmt))
        if len(parts) == 2 and "".join(parts):
            formats.append((parts[0], parts[1]))

    _safari_private_formats = formats
    if not formats:
        logger.warning(
            "Can't tell private Safari windows apart, so no Safari title is recorded"
        )
    return formats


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
