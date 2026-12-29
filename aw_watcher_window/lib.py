import sys
from typing import Optional

from .exceptions import FatalError


def get_current_window_linux() -> Optional[dict]:
    from . import xlib

    window = xlib.get_current_window()

    if window is None:
        cls = "unknown"
        name = "unknown"
    else:
        cls = xlib.get_window_class(window)
        name = xlib.get_window_name(window)

    return {"app": cls, "title": name}


def get_current_window_macos(strategy: str) -> Optional[dict]:
    # TODO should we use unknown when the title is blank like the other platforms?

    # `jxa` is the default & preferred strategy. It includes the url + incognito status
    if strategy == "jxa":
        from . import macos_jxa

        return macos_jxa.getInfo()
    elif strategy == "applescript":
        from . import macos_applescript

        return macos_applescript.getInfo()
    else:
        raise FatalError(f"invalid strategy '{strategy}'")


def get_current_window_windows() -> Optional[dict]:
    from . import windows

    window_handle = windows.get_active_window_handle()

    # hwnd 0 means no foreground window (e.g. during UAC prompt, lock screen,
    # or secure desktop). Return None so heartbeat_loop skips this poll cycle.
    if not window_handle:
        return None

    try:
        app = windows.get_app_name(window_handle)
    except Exception:
        # Fall back to WMI where OpenProcess is refused, as for programs run as a different user
        try:
            app = windows.get_app_name_wmi(window_handle)
        except Exception:
            app = None

    # UWP apps are hosted in a frame window owned by ApplicationFrameHost.exe;
    # report the hosted app instead, keeping the host name if that fails.
    if app and app.lower() == windows.FRAME_HOST_APP:
        try:
            uwp_window = windows.get_uwp_app_window(window_handle)
            if uwp_window:
                app = windows.get_app_name(uwp_window) or app
        except Exception:
            # Keep the frame-host name if the UWP child lookup fails.
            pass

    title = windows.get_window_title(window_handle)

    if app is None:
        app = "unknown"
    if title is None:
        title = "unknown"

    return {"app": app, "title": title}


def get_current_window(strategy: Optional[str] = None) -> Optional[dict]:
    """
    :raises FatalError: if a fatal error occurs (e.g. unsupported platform, X server closed)
    """

    if sys.platform.startswith("linux"):
        return get_current_window_linux()
    elif sys.platform == "darwin":
        if strategy is None:
            raise FatalError("macOS strategy not specified")
        return get_current_window_macos(strategy)
    elif sys.platform in ["win32", "cygwin"]:
        return get_current_window_windows()
    else:
        raise FatalError(f"Unknown platform: {sys.platform}")
