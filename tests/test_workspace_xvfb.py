"""The workspace reader against a real X server, with no window manager.

Without a window manager nothing repairs or rewrites the root properties, so
this is where malformed and missing values can be made to happen for real.
"""

import os
import shutil
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or not shutil.which("Xvfb"),
    reason="requires Linux and Xvfb",
)

# Runs in its own process: aw_watcher_window.xlib connects to DISPLAY on import.
SCRIPT = textwrap.dedent(
    """
    import json, sys
    from Xlib import X, Xatom, display

    conn = display.Display()
    root = conn.screen().root
    atom = conn.intern_atom

    def card(name, value):
        root.change_property(atom(name), Xatom.CARDINAL, 32, [value])

    def names(raw):
        root.change_property(atom("_NET_DESKTOP_NAMES"), atom("UTF8_STRING"), 8, raw)

    from aw_watcher_window import xlib
    from aw_watcher_window.workspace import read_workspace

    out = {}

    def case(label, setup):
        setup()
        conn.sync()
        data, why = read_workspace(xlib.read_root_property)
        out[label] = [data, why]

    def nothing_set():
        pass

    def good():
        card("_NET_NUMBER_OF_DESKTOPS", 3)
        card("_NET_CURRENT_DESKTOP", 1)
        names("Client A\\0".encode() + "私用\\0".encode() + b"\\0")

    def bad_utf8():
        names(b"\\xff\\xfe\\0\\0\\0")

    def unnamed_third():
        names(b"Client A\\0x\\0")
        card("_NET_CURRENT_DESKTOP", 2)

    def out_of_range():
        card("_NET_CURRENT_DESKTOP", 7)

    def names_missing():
        card("_NET_CURRENT_DESKTOP", 0)
        root.delete_property(atom("_NET_DESKTOP_NAMES"))

    def string_typed_index():
        names(b"Client A\\0x\\0")
        card("_NET_NUMBER_OF_DESKTOPS", 2)
        root.change_property(atom("_NET_CURRENT_DESKTOP"), Xatom.STRING, 8, b"\\x01")

    def eight_bit_cardinal():
        root.change_property(atom("_NET_CURRENT_DESKTOP"), Xatom.CARDINAL, 8, b"\\x01")

    case("nothing set", nothing_set)
    case("valid UTF-8", good)
    case("invalid UTF-8", bad_utf8)
    case("desktop without a name", unnamed_third)
    case("index out of range", out_of_range)
    case("names missing", names_missing)
    case("index typed as a string", string_typed_index)
    case("index as 8-bit cardinal", eight_bit_cardinal)
    print(json.dumps(out, ensure_ascii=False))
    """
)


@pytest.fixture
def display():
    read_fd, write_fd = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write_fd), "-screen", "0", "320x240x24", "-nolisten", "tcp"],
        pass_fds=(write_fd,),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(write_fd)
    try:
        with os.fdopen(read_fd) as pipe:
            number = pipe.readline().strip()
        assert number.isdecimal(), "Xvfb did not allocate a display"
        yield f":{number}"
    finally:
        server.terminate()
        server.wait(timeout=10)


def test_reader_on_a_real_x_server(display):
    import json

    env = dict(os.environ, DISPLAY=display)
    env.pop("XAUTHORITY", None)
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = package_root
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT], env=env, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout.splitlines()[-1])

    assert out["nothing set"][0] is None and "_NET_CURRENT_DESKTOP" in out["nothing set"][1]
    data, why = out["valid UTF-8"]
    assert why is None
    assert (data["desktop_name"], data["desktop_index"]) == ("私用", 1)
    assert out["invalid UTF-8"][0] is None and "UTF-8" in out["invalid UTF-8"][1]
    data, why = out["desktop without a name"]
    assert why is None and data["desktop_name"] == ""
    assert out["index out of range"][0] is None and "outside" in out["index out of range"][1]
    assert out["names missing"][0] is None and "_NET_DESKTOP_NAMES" in out["names missing"][1]
    assert out["index as 8-bit cardinal"][0] is None
    # an 8-bit string holding byte 1 is not desktop 1
    assert out["index typed as a string"][0] is None
    assert "_NET_CURRENT_DESKTOP" in out["index typed as a string"][1]
