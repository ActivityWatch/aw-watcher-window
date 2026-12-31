"""
Opt-in timeline of the visible X11 workspace (ActivityWatch/activitywatch#1024).

The window watcher cannot tell workspaces apart: the same app and title come out
whichever workspace a window is on, and a sticky window has no workspace of its
own (`_NET_WM_DESKTOP` is 0xffffffff). What identifies the workspace the user is
looking at is the root window's `_NET_CURRENT_DESKTOP`, with its name in
`_NET_DESKTOP_NAMES`.

Events go to a separate `current-desktop` bucket, the shape that
masawik/aw-workspace-watcher-win writes on Windows, so that the same kind of query
works. Window events are not touched.

Identity is the *name*. X11 gives an index and a list of names, but no persistent
desktop id. So `desktop_id` is derived from the name: equal names are one project,
renaming a workspace starts a new one, and reusing a name joins its old time. The
index is recorded as it was when sampled and is not an identity.

Workspace names can name clients or private projects, which is why this is off
unless asked for, and why research mode refuses it.
"""

import hashlib
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from aw_core.models import Event

from .exceptions import FatalError

logger = logging.getLogger(__name__)

BUCKET_PREFIX = "aw-watcher-desktop"
EVENT_TYPE = "current-desktop"
ID_PREFIX = "x11-name:"

# Reads one property of the root window: the integers of a CARDINAL, the bytes of a
# UTF8_STRING, or None when it is not set.
PropertyReader = Callable[[str], Any]

# The window poll can back off to 60 s on a persistent error and takes the workspace
# poll with it. A gap up to this long is still one span of the same workspace; a
# longer one (suspend, a stopped process) is not bridged.
_MAX_BRIDGED_GAP = 65.0

# Sampling reads three properties one after the other, which is not atomic.
_ATTEMPTS = 3


def bucket_id(hostname: str) -> str:
    return f"{BUCKET_PREFIX}_{hostname}"


def desktop_id(name: str) -> str:
    """Name-derived and safe to put in a query literal; names may hold any character."""
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
    return f"{ID_PREFIX}{digest}"


def _first_int(value: Any) -> Optional[int]:
    try:
        return int(value[0])
    except (TypeError, IndexError, ValueError):
        return None


def decode_names(raw: Union[bytes, str]) -> List[str]:
    """Split `_NET_DESKTOP_NAMES`: UTF-8 strings, each ended by a NUL."""
    if isinstance(raw, str):
        raw = raw.encode("latin1")
    names = bytes(raw).decode("utf-8").split("\0")
    if names and names[-1] == "":
        names.pop()
    return names


def read_workspace(read: PropertyReader) -> Tuple[Optional[Dict], Optional[str]]:
    """
    Return (event data, None) for the workspace in view, or (None, why not).

    A sample that cannot be trusted is skipped, never guessed: time on a project
    that was not shown would be worse than a gap.
    """
    for _ in range(_ATTEMPTS):
        index = _first_int(read("_NET_CURRENT_DESKTOP"))
        if index is None:
            return None, "the window manager sets no _NET_CURRENT_DESKTOP"
        raw_names = read("_NET_DESKTOP_NAMES")
        if raw_names is None:
            return None, "the window manager sets no _NET_DESKTOP_NAMES"
        count = _first_int(read("_NET_NUMBER_OF_DESKTOPS"))
        if _first_int(read("_NET_CURRENT_DESKTOP")) != index:
            continue  # the user switched while we were reading; look again
        try:
            names = decode_names(raw_names)
        except (UnicodeError, ValueError, TypeError):
            return None, "_NET_DESKTOP_NAMES is not valid UTF-8"
        if index < 0 or (count is not None and index >= count):
            return None, "_NET_CURRENT_DESKTOP is outside the desktops that exist"
        if index < len(names):
            name = names[index]
        elif count is not None:
            name = ""  # an existing desktop that has no name
        else:
            return None, "no desktop count to tell a nameless desktop from a bad index"
        return {
            "desktop_id": desktop_id(name),
            "desktop_name": name,
            "desktop_index": index,
        }, None
    return None, "the workspace kept changing while it was read"


class DesktopTimeline:
    """Sends the workspace in view as heartbeats; poll() is called once per poll."""

    def __init__(
        self,
        client,
        read: PropertyReader,
        pulsetime: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.client = client
        self.clock = clock
        self._last_beat: Optional[float] = None
        self.read = read
        self.pulsetime = pulsetime
        self.bucket = bucket_id(client.client_hostname)
        self.disabled = False
        self._ready = False
        self._chain_broken = True
        self._reported: set = set()

    def _report_once(self, level: int, message: str) -> None:
        if message not in self._reported:
            self._reported.add(message)
            logger.log(level, message)

    def _verify_bucket(self) -> bool:
        """
        Never write into a desktop timeline another program keeps for this host:
        two writers' spans would be read as one person's workspaces.
        """
        try:
            buckets = self.client.get_buckets()
        except Exception:
            self._report_once(
                logging.INFO,
                "Cannot reach the server to check the desktop bucket; "
                "workspace tracking starts once it can",
            )
            return False
        for other_id, other in buckets.items():
            if (
                other.get("type") == EVENT_TYPE
                and other.get("hostname") == self.client.client_hostname
                and other.get("client") != self.client.client_name
            ):
                logger.error(
                    "Workspace tracking is off: bucket %s (client %s) already records "
                    "the desktop of this host and its time would mix with ours",
                    other_id,
                    other.get("client"),
                )
                self.disabled = True
                return False
        ours = buckets.get(self.bucket)
        if ours is not None and ours.get("type") != EVENT_TYPE:
            logger.error(
                "Workspace tracking is off: bucket %s exists with type %r, not %r",
                self.bucket,
                ours.get("type"),
                EVENT_TYPE,
            )
            self.disabled = True
            return False
        if ours is None:
            # The request queue only creates the buckets it knows when it
            # connects, which is over by now, so create this one directly.
            try:
                self.client.create_bucket(self.bucket, EVENT_TYPE)
            except Exception:
                self._report_once(
                    logging.INFO,
                    "Could not create the desktop bucket; will try again",
                )
                return False
        # Registered as well, so the queue recreates it if the server is replaced.
        self.client.create_bucket(self.bucket, EVENT_TYPE, queued=True)
        self._ready = True
        return True

    def poll(self) -> None:
        if self.disabled:
            return
        try:
            data, why = self.read_sample()
        except FatalError:
            raise
        except Exception as exc:
            data, why = None, f"{type(exc).__name__}: {exc}"
        if data is None:
            self._report_once(
                logging.WARNING, f"Skipping workspace samples: {why}"
            )
            # A skipped sample must not let the next one extend the span before it.
            self._chain_broken = True
            return
        if not self._ready and not self._verify_bucket():
            return
        now = self.clock()
        if self._chain_broken:
            pulsetime = 0.0  # unused: _start_chain sends it
        else:
            pulsetime = self.pulsetime
            if self._last_beat is not None:
                gap = now - self._last_beat
                # Heartbeats that arrive further apart than the pulsetime (the
                # window poll is backing off) would each be a separate event.
                if self.pulsetime < gap <= _MAX_BRIDGED_GAP:
                    pulsetime = gap + 1.0
        starts_chain = self._chain_broken
        self._chain_broken = False
        self._last_beat = now
        event = Event(timestamp=datetime.now(timezone.utc), data=data)
        if starts_chain:
            self._start_chain(event)
            return
        self.client.heartbeat(self.bucket, event, pulsetime=pulsetime, queued=True)

    def _start_chain(self, event: Event) -> None:
        """
        Send the first event after a gap so the server cannot join it to the one before.

        The client's queue holds each event back to merge the next ones into it, and
        sends it later with the pulsetime of whichever call flushes it. A pulsetime of
        0 on this call would only reach the event held *before*, so the server
        would still join the held-back start to the old span whenever the gap is
        under the normal pulsetime. Instead: send what is held, then this event with
        pulsetime 0 straight to the queue, and hold it as the client would. Later
        heartbeats then extend that already-sent event.
        """
        client = self.client
        held = client.last_heartbeat.pop(self.bucket, None)
        if held is not None:
            client.request_queue.add_request(
                _heartbeat_endpoint(self.bucket, self.pulsetime), held.to_json_dict()
            )
        client.request_queue.add_request(
            _heartbeat_endpoint(self.bucket, 0.0), event.to_json_dict()
        )
        client.last_heartbeat[self.bucket] = event

    def read_sample(self) -> Tuple[Optional[Dict], Optional[str]]:
        return read_workspace(self.read)


def _heartbeat_endpoint(bucket: str, pulsetime: float) -> str:
    # The endpoint ActivityWatchClient.heartbeat builds for its queue.
    return f"buckets/{bucket}/heartbeat?pulsetime={pulsetime}"


def read_x11_root_property(name: str):
    """
    The reader for a real display.

    xlib connects to the display when it is imported. Importing it here, at the
    first sample, keeps a missing display or authorisation an error of the poll,
    skipped and tried again, as for window events, not a failure to start.
    """
    from . import xlib

    return xlib.read_root_property(name)


def unsupported_reason(
    platform: str, research_enabled: bool, env: Dict[str, str]
) -> Optional[str]:
    """Why workspace tracking cannot be switched on here, or None if it can."""
    if not platform.startswith("linux"):
        return "it only works on Linux with X11"
    if research_enabled:
        return (
            "Research Edition does not collect workspace names, "
            "which can name clients or private projects"
        )
    if env.get("XDG_SESSION_TYPE", "").lower() == "wayland" or env.get("WAYLAND_DISPLAY"):
        return "Wayland has no workspace property to read; only X11 is supported"
    return None
