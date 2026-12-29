import os
import time
from functools import lru_cache
from typing import Optional

import win32api
import win32gui
import win32process

# Enough to read a program's path, and unlike PROCESS_QUERY_INFORMATION also
# granted for the user's own programs that run as administrator.
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def get_app_path(hwnd) -> Optional[str]:
    """Get application path given hwnd."""
    path = None

    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    process = win32api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)

    try:
        path = win32process.GetModuleFileNameEx(process, 0)
    finally:
        win32api.CloseHandle(process)

    return path


def get_app_name(hwnd) -> Optional[str]:
    """Get application filename given hwnd."""
    path = get_app_path(hwnd)

    if path is None:
        return None

    return os.path.basename(path)


FRAME_HOST_APP = "applicationframehost.exe"


def get_uwp_app_window(hwnd):
    """Return the window of the UWP app hosted in a frame window, or None.

    UWP apps (Settings, Calculator, ...) are drawn inside a frame window owned
    by ApplicationFrameHost.exe. While the app is in the foreground, its real
    window is a child of that frame, owned by the app's own process. For a
    second or so after the app is activated the child may not be attached yet,
    in which case None is returned.
    """
    _, host_pid = win32process.GetWindowThreadProcessId(hwnd)
    children = []

    def collect(child, _):
        _, pid = win32process.GetWindowThreadProcessId(child)
        if pid != host_pid:
            children.append(child)
        return True

    win32gui.EnumChildWindows(hwnd, collect, None)
    return children[0] if children else None


def get_window_title(hwnd):
    return win32gui.GetWindowText(hwnd)


def get_active_window_handle():
    hwnd = win32gui.GetForegroundWindow()
    return hwnd


# WMI-version, used as fallback if win32gui/win32process/win32api fails (such as for
# programs run as a different user). Connects on first use: the watcher must also
# start and record where WMI is disabled or broken.

"""
Much of this derived from: http://stackoverflow.com/a/14973422/965332
"""


@lru_cache(maxsize=None)
def _wmi():
    import wmi

    return wmi.WMI()


def get_app_name_wmi(hwnd) -> Optional[str]:
    """Get application filename given hwnd."""
    name = None
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    for p in _wmi().query(
        "SELECT Name FROM Win32_Process WHERE ProcessId = %s" % str(pid)
    ):
        name = p.Name
        break
    return name


def get_app_path_wmi(hwnd) -> Optional[str]:
    """Get application path given hwnd."""
    path = None

    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    for p in _wmi().query(
        "SELECT ExecutablePath FROM Win32_Process WHERE ProcessId = %s" % str(pid)
    ):
        path = p.ExecutablePath
        break

    return path


if __name__ == "__main__":
    while True:
        hwnd = get_active_window_handle()
        print("Title:", get_window_title(hwnd))
        print("App:        ", get_app_name(hwnd))
        print("App (wmi):  ", get_app_name_wmi(hwnd))
        print("Path:       ", get_app_path(hwnd))
        print("Path (wmi): ", get_app_path_wmi(hwnd))

        time.sleep(1.0)
