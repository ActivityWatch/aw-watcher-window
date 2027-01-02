import logging
import multiprocessing
import os
import re
import signal
import subprocess
import sys
from datetime import datetime, timezone
from time import sleep

from aw_client import ActivityWatchClient
from aw_core.log import setup_logging
from aw_core.models import Event

from .config import parse_args
from .exceptions import FatalError
from .lib import get_current_window
from .privacy_filter import apply_privacy_filters, compile_privacy_rules
from .research_filter import transform as research_transform
from .macos_cli import build_swift_command, build_swift_environment
from .macos_permissions import background_ensure_permissions
from .unicode_forms import found_in
from .workspace import DesktopTimeline, read_x11_root_property, unsupported_reason

logger = logging.getLogger(__name__)

# run with LOG_LEVEL=DEBUG
log_level = os.environ.get("LOG_LEVEL")
if log_level:
    logger.setLevel(logging.__getattribute__(log_level.upper()))


def compute_pulsetime(poll_time: float) -> float:
    """Scale pulsetime with poll_time so OS scheduling jitter doesn't break heartbeat chains.

    At poll_time=1s, jitter ~0.15s is well within 1s margin (poll_time+1).
    At poll_time=5s, jitter ~0.75s exceeds the 1s margin ~10% of the time,
    causing missing time in the timeline. max(poll_time*1.5, poll_time+1) keeps
    backward compatibility at poll_time≤2s while fixing the problem at higher
    polling intervals. See: https://github.com/ActivityWatch/activitywatch/issues/1177
    """
    return max(poll_time * 1.5, poll_time + 1.0)


# Python's multiprocessing re-executes the running binary for its helper
# processes (the resource tracker and spawned children). In a frozen
# PyInstaller build those helper argv shapes are passed straight to this
# watcher's argparse and rejected, which kills the child — and eventually the
# parent, which stops sending heartbeats
# (ActivityWatch/aw-watcher-window#133).
#
# Match the *structure* of those invocations rather than a substring of an
# arbitrary argument value: a user's `--exclude-titles multiprocessing.spawn`
# regex is a legitimate argument and must not be mistaken for a helper.
_MULTIPROCESSING_FORK_FLAG = "--multiprocessing-fork"
_MULTIPROCESSING_C_PREFIXES = (
    "from multiprocessing.resource_tracker import",
    "from multiprocessing.spawn import",
)


def is_multiprocessing_child(argv):
    """Return True if *argv* is a multiprocessing helper re-running this binary."""
    # `spawn` re-executes as `binary --multiprocessing-fork tracker_fd=..`.
    # CPython keys on the flag being argv[1]; only a real helper places it there.
    if len(argv) >= 2 and argv[1] == _MULTIPROCESSING_FORK_FLAG:
        return True
    # The resource tracker (and Windows spawn) re-execute as
    # `binary -c "from multiprocessing.<module> import ..."`.
    return any(
        arg == "-c" and argv[i + 1].lstrip().startswith(_MULTIPROCESSING_C_PREFIXES)
        for i, arg in enumerate(argv[1:], start=1)
        if i + 1 < len(argv)
    )


def kill_process(pid):
    logger.info("Killing process {}".format(pid))
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        logger.info("Process {} already dead".format(pid))


# A Swift helper that can't work, for example because of a broken entry in
# exclude_titles, ends well within this many seconds.
SWIFT_HELPER_SETTLED = 3


def wait_for_swift_helper(process):
    """Wait for the Swift helper, and ask for the accessibility permission once it runs.

    The app starts a watcher that ended with an error again and again. Asking before
    the helper has settled would bring the dialog back with each of these tries.
    """
    try:
        return process.wait(timeout=SWIFT_HELPER_SETTLED)
    except subprocess.TimeoutExpired:
        background_ensure_permissions()
        return process.wait()


def swift_helper_exit_status(returncode):
    """Translate Popen.wait() into a process exit status for the module manager.

    A crashed Swift helper is killed by a signal (SIGABRT for uncaught
    NSExceptions). Popen reports that as a negative returncode, but falling
    off main() exits 0, so aw-tauri treats the crash as a clean shutdown and
    does not restart window tracking (ActivityWatch/aw-watcher-window#144,
    #101, #139).
    """
    if not returncode:
        return 0
    if returncode < 0:
        return 128 + (-returncode)
    return returncode


def _is_xconn_error(exc: BaseException) -> bool:
    """Return True if *exc* is an Xlib display-connection or authorisation error."""
    try:
        import Xlib.error

        return isinstance(exc, Xlib.error.DisplayConnectionError)
    except ImportError:
        return False


def _warn_wayland_once() -> None:
    """Log a one-time warning when a Wayland session is detected.

    X11 tracking (via Xlib) only sees XWayland apps; native Wayland windows
    appear as 'unknown'. Users running a pure Wayland compositor should switch
    to aw-watcher-window-wayland instead.
    """
    xdg_session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    wayland_display = os.environ.get("WAYLAND_DISPLAY", "")
    if xdg_session == "wayland" or wayland_display:
        logger.warning(
            "Wayland session detected (XDG_SESSION_TYPE=%r, WAYLAND_DISPLAY=%r). "
            "aw-watcher-window uses X11/Xlib and will only track XWayland apps — "
            "native Wayland windows will show as 'unknown'. "
            "For full Wayland support see aw-watcher-window-wayland: "
            "https://github.com/ActivityWatch/aw-watcher-window-wayland",
            xdg_session or "unset",
            wayland_display or "unset",
        )


# How many identical consecutive poll errors between one-line summaries.
REPEATED_ERROR_SUMMARY_EVERY = 100
# Maximum distinct error signatures to retain per streak; prevents unbounded
# memory/log growth when the error message varies every poll (e.g. X window IDs
# embedded in exception text).  Errors beyond this cap are treated as recurring.
_MAX_SEEN_ERRORS = 50


# Signs that an exclude entry is a regular expression, or that its meaning as plain
# text isn't clear: "*banks?*" or "*bank*, *paypal*".
_NOT_PLAIN_TEXT = re.compile(r"[\\|^$()\[\]{}?,;]|\.[*+]")
# `++` and `*+` are an error before Python 3.11 and "possessive" since then: there and
# in the Swift helper, "notepad++.exe" is valid and never matches Notepad++.
_POSSESSIVE = re.compile(r"[*+]\+")


def exclude_entry_to_regex(entry):
    """
    Return the regular expression for an entry of exclude_titles or exclude_apps.

    Many people write names there. "notepad++.exe" and "*bank*" are no usable regular
    expressions, but it is clear what they mean. Only such entries are read as plain
    text, in which * stands for anything. All others are returned as they are, also
    broken ones, and those still stop the watcher: guessing wrong would record what
    somebody wanted to keep out.
    """
    if _NOT_PLAIN_TEXT.search(entry):
        return entry
    if not _POSSESSIVE.search(entry):
        try:
            re.compile(entry)
            return entry
        except re.error:
            pass
    # Without the entry: logs get shared, and it may name what must stay private.
    logger.info("Reading an exclude entry as plain text, not as a regular expression")
    return ".*".join(re.escape(part) for part in re.split(r"\*+", entry))


def try_compile_regex(pattern):
    # Case-insensitive to match the Swift helper's .caseInsensitive patterns,
    # so the same config yields the same exclusion behavior on every platform.
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        logger.error(f"Invalid regex pattern: {pattern}")
        # explicit raise (rather than exit()) keeps this a terminating path so
        # the function has no implicit `return None` branch (CodeQL mixed-returns)
        raise SystemExit(1)


def main():
    # Must run before parse_args(): in a frozen build multiprocessing re-executes
    # this binary for helper processes and their argv would be rejected below.
    # In a frozen child freeze_support() runs the bootstrap and does not return.
    multiprocessing.freeze_support()
    if is_multiprocessing_child(sys.argv):
        # Belt and braces: a multiprocessing helper whose bootstrap
        # freeze_support() did not claim must not fall through to argparse.
        return

    args = parse_args()

    setup_logging(
        name="aw-watcher-window",
        testing=args.testing,
        verbose=args.verbose,
        log_stderr=True,
        log_file=True,
    )

    # Here and not where the patterns are compiled: the Swift helper gets them too.
    args.exclude_titles = [
        exclude_entry_to_regex(title)
        for title in args.exclude_titles
        if title is not None
    ]
    args.exclude_apps = [
        exclude_entry_to_regex(app)
        for app in (args.exclude_apps or [])
        if app is not None
    ]

    if sys.platform.startswith("linux"):
        # Warn about Wayland *before* the DISPLAY check so pure-Wayland users
        # (no DISPLAY set) still see the actionable message and the link to
        # aw-watcher-window-wayland instead of a bare exception.
        _warn_wayland_once()

    if sys.platform.startswith("linux") and (
        "DISPLAY" not in os.environ or not os.environ["DISPLAY"]
    ):
        raise Exception("DISPLAY environment variable not set")

    client = ActivityWatchClient(
        "aw-watcher-window", host=args.host, port=args.port, testing=args.testing
    )

    bucket_id = f"{client.client_name}_{client.client_hostname}"
    event_type = "currentwindow"

    # Register before connecting: the queue creates the bucket and retries
    # delivery even if the server is still starting (e.g. during a slow boot).
    client.create_bucket(bucket_id, event_type, queued=True)

    logger.info("aw-watcher-window started")

    with client:
        research_category_map = (
            args.research_category_map if args.research_enabled else None
        )
        research_app_category_map = (
            args.research_app_category_map if args.research_enabled else None
        )
        raw_privacy_filter_rules = getattr(args, "privacy_filter_rules", [])
        privacy_filter_rules = compile_privacy_rules(raw_privacy_filter_rules)
        desktop_timeline = None
        if getattr(args, "track_workspaces", False):
            reason = unsupported_reason(
                sys.platform, args.research_enabled, os.environ
            )
            if reason:
                logger.warning("Not tracking workspaces: %s", reason)
            else:
                desktop_timeline = DesktopTimeline(
                    client,
                    read_x11_root_property,
                    compute_pulsetime(args.poll_time),
                )
                logger.info(
                    "Tracking workspaces by name in bucket %s", desktop_timeline.bucket
                )
        if sys.platform == "darwin" and args.strategy == "swift":
            # Gate on the *configured* rules, not the compiled subset: if every
            # rule was invalid there are no compiled rules, but the user still
            # intends privacy filtering and must not silently leak under swift.
            if raw_privacy_filter_rules:
                logger.error(
                    "privacy_filter is configured, but the macOS swift strategy "
                    "sends heartbeats from a separate binary and cannot apply "
                    "those rules. Refusing to start so window titles are not "
                    "leaked. Use --strategy jxa or --strategy applescript."
                )
                sys.exit(1)
            logger.info("Using swift strategy, calling out to swift binary")
            binpath = os.path.join(
                os.path.dirname(os.path.realpath(__file__)), "aw-watcher-window-macos"
            )

            try:
                p = subprocess.Popen(
                    build_swift_command(
                        binpath,
                        client.server_address,
                        bucket_id,
                        client.client_hostname,
                        client.client_name,
                        exclude_title=args.exclude_title,
                        exclude_titles=args.exclude_titles,
                        exclude_apps=args.exclude_apps,
                        research_category_map=research_category_map,
                        research_app_category_map=research_app_category_map,
                    ),
                    env=build_swift_environment(client),
                )
                # terminate swift process when this process dies
                signal.signal(signal.SIGTERM, lambda *_: kill_process(p.pid))
                status = swift_helper_exit_status(wait_for_swift_helper(p))
                if status:
                    logger.error("Swift helper exited with status %s", status)
                    sys.exit(status)
            except KeyboardInterrupt:
                print("KeyboardInterrupt")
                kill_process(p.pid)
        else:
            # Compiled first: a broken one ends the watcher, and then no dialog should
            # come up (see wait_for_swift_helper).
            exclude_titles = [try_compile_regex(t) for t in args.exclude_titles]
            exclude_apps = [try_compile_regex(app) for app in args.exclude_apps]
            if sys.platform == "darwin":
                background_ensure_permissions()
            status = heartbeat_loop(
                client,
                bucket_id,
                poll_time=args.poll_time,
                strategy=args.strategy,
                exclude_title=args.exclude_title,
                exclude_titles=exclude_titles,
                exclude_apps=exclude_apps,
                research_category_map=research_category_map,
                research_app_category_map=research_app_category_map,
                privacy_filter_rules=privacy_filter_rules,
                desktop_timeline=desktop_timeline,
            )
            if status:
                sys.exit(status)


def heartbeat_loop(
    client,
    bucket_id,
    poll_time,
    strategy,
    exclude_title=False,
    exclude_titles=[],
    exclude_apps=[],
    research_category_map=None,
    research_app_category_map=None,
    privacy_filter_rules=None,
    desktop_timeline=None,
) -> int:
    """
    Poll the active window until something ends the loop.

    Returns the exit status for the process: 0 when the parent process is gone,
    1 after an error. aw-qt restarts a module that exits with an error, but takes
    status 0 for an intentional stop and leaves it off.
    """
    # State for X display-connection error backoff (Linux only).
    _xconn_error_logged = False
    _xconn_backoff = poll_time  # grows exponentially up to 60s on repeated failures
    # State for dedup/backoff of any other repeating poll exception, so a
    # persistent error can't write an unbounded log (aw-watcher-window#78).
    _seen_errors: set = set()  # error signatures seen in the current failure streak
    _error_repeats = 0
    # Set when a poll was suppressed by exclude_apps; the next sent heartbeat
    # then uses pulsetime=0 so the server cannot merge it into the event that
    # preceded the excluded interval. Without this, a visit to an excluded app
    # shorter than compute_pulsetime(poll_time) is attributed to the preceding
    # app — a privacy leak (aw-watcher-window#156 review).
    _chain_broken_by_exclusion = False

    while True:
        if os.getppid() == 1:
            logger.info("window-watcher stopped because parent process died")
            break

        if desktop_timeline is not None:
            # Before the window poll, which can skip ahead on an error: the
            # workspace in view is known whether or not a window has focus.
            try:
                desktop_timeline.poll()
            except (FatalError, OSError):
                try:
                    logger.exception("Fatal error, stopping")
                except OSError:
                    # stdout may be closed; the return below is what matters
                    pass
                return 1

        current_window = None
        try:
            current_window = get_current_window(strategy)
            logger.debug(current_window)
            # Reset backoff and the one-shot log flag on a successful poll so
            # a new X connection failure episode logs once again.
            _xconn_backoff = poll_time
            _xconn_error_logged = False
            _seen_errors = set()
            _error_repeats = 0
        except (FatalError, OSError):
            # Fatal exceptions should quit the program
            try:
                logger.exception("Fatal error, stopping")
            except OSError:
                # Logging itself can raise OSError when stdout is closed
                # (e.g. [Errno 5] Input/output error on a closed pipe).
                # Swallow it so we still reach the return below.
                pass
            return 1
        except Exception as exc:
            # Check for X display connection / authorisation failures before
            # falling through to the generic "log full traceback" path.
            if sys.platform.startswith("linux") and _is_xconn_error(exc):
                if not _xconn_error_logged:
                    _xconn_error_logged = True
                    _xauth = os.environ.get("XAUTHORITY", "")
                    logger.error(
                        "Cannot connect to X display: %s. "
                        "Most likely cause: aw-watcher-window is running as a different user "
                        "or with sudo. Fix: run it as the display owner, or point XAUTHORITY "
                        "to the correct .Xauthority file (currently %r). "
                        "See: https://docs.activitywatch.net/en/latest/faq.html",
                        exc,
                        _xauth if _xauth else "unset",
                    )
                # Sleep in 1-second chunks so parent death is noticed within
                # ~1 s even when the backoff is at its 60 s cap.
                _remaining = _xconn_backoff
                while _remaining > 0:
                    sleep(min(1.0, _remaining))
                    _remaining -= 1.0
                    if os.getppid() == 1:
                        logger.info("window-watcher stopped because parent process died")
                        break
                else:
                    _xconn_backoff = min(_xconn_backoff * 2, 60.0)
                    continue
                break
            # Non-fatal exceptions should be logged
            try:
                # If stdout has been closed, this exception-print can cause (I think)
                #   OSError: [Errno 5] Input/output error
                # See: https://github.com/ActivityWatch/activitywatch/issues/756#issue-1296352264
                #
                # However, I'm unable to reproduce the OSError in a test (where I close stdout before logging),
                # so I'm in uncharted waters here... but this solution should work.
                signature = (type(exc).__name__, str(exc))
                if (
                    signature not in _seen_errors
                    and len(_seen_errors) < _MAX_SEEN_ERRORS
                ):
                    # First time we see this error in the current streak (and
                    # the signature cap has not been reached): log a full
                    # traceback, but do not reset the repeat counter so
                    # alternating distinct errors still accumulate backoff.
                    _seen_errors.add(signature)
                    logger.exception(
                        "Exception thrown while trying to get active window"
                    )
                else:
                    # Recurring error (or signature cap reached): suppress the
                    # traceback; periodically emit a one-line summary so the
                    # log stays bounded.
                    if _error_repeats % REPEATED_ERROR_SUMMARY_EVERY == 0:
                        logger.error(
                            "Still failing to get active window (%d repeats): %s: %s",
                            _error_repeats,
                            *signature,
                        )
                _error_repeats += 1
            except OSError:
                return 1
            # Back off on *sustained* failures (2+ consecutive errors) up to
            # 60s between polls.  Skipping backoff on the very first error
            # avoids adding extra delay for transient glitches, which could
            # otherwise create a gap in recorded activity.
            # The *total* interval between polls is bounded: poll_time * 2^n,
            # capped at 60s.  The extra delay here is the part on top of the
            # normal poll_time sleep, so it is always non-negative and is zero
            # once poll_time already meets the cap (a user-chosen long poll
            # interval is never stretched further).
            if _error_repeats > 1:
                extra = min(poll_time * 2 ** min(_error_repeats, 10), 60.0) - poll_time
                # Sleep in 1-second chunks (matching the X-connection backoff
                # above) so parent death is noticed within ~1 s even at the
                # 60 s cap, instead of leaving an orphaned watcher idle for
                # up to a minute.
                while extra > 0 and os.getppid() != 1:
                    chunk = min(1.0, extra)
                    sleep(chunk)
                    extra -= chunk
                if os.getppid() == 1:
                    logger.info("window-watcher stopped because parent process died")
                    break

        if current_window is None:
            logger.debug("Unable to fetch window, trying again on next poll")
        else:
            current_window = transform_window(
                current_window,
                exclude_title=exclude_title,
                exclude_titles=exclude_titles,
                exclude_apps=exclude_apps,
                research_category_map=research_category_map,
                research_app_category_map=research_app_category_map,
                privacy_filter_rules=privacy_filter_rules,
            )

            if current_window is None:
                # Skip without emitting a sentinel/empty heartbeat (which would
                # itself be logged). Instead, mark the chain broken: the next
                # sent heartbeat uses pulsetime=0 so the server cannot extend
                # the preceding event across the excluded interval (a visit
                # shorter than compute_pulsetime(poll_time) would otherwise be
                # attributed to the preceding app).
                logger.debug("Window excluded (privacy filter or exclude_apps), skipping heartbeat")
                _chain_broken_by_exclusion = True
            else:
                now = datetime.now(timezone.utc)
                current_window_event = Event(timestamp=now, data=current_window)

                if _chain_broken_by_exclusion:
                    # First heartbeat after an exclusion: never merge it into
                    # the pre-exclusion event, even if the data matches.
                    pulsetime = 0.0
                    _chain_broken_by_exclusion = False
                else:
                    pulsetime = compute_pulsetime(poll_time)

                client.heartbeat(
                    bucket_id,
                    current_window_event,
                    pulsetime=pulsetime,
                    queued=True,
                )

        sleep(poll_time)

    return 0


def transform_window(
    current_window,
    exclude_title=False,
    exclude_titles=None,
    exclude_apps=None,
    research_category_map=None,
    research_app_category_map=None,
    privacy_filter_rules=None,
):
    # App exclusion is a privacy guarantee and must run before any other
    # transform, including research mode — a matching app must never be logged.
    # It also runs before the privacy filter, so a rule that redacts the app
    # name can't hide the real app from exclude_apps.
    for pattern in exclude_apps or []:
        if found_in(pattern, current_window.get("app", "")):
            return None

    # Remember the title before privacy redaction can hide a match. Do not
    # alter it yet: drop rules must still see the original value.
    original_window = current_window
    original_title = current_window.get("title", "")

    # Privacy filter runs next — sensitive events never reach other transforms
    if privacy_filter_rules:
        current_window = apply_privacy_filters(current_window, privacy_filter_rules)
        if current_window is None:
            return None
        # Keep exclusions on replacement names working too: redaction must
        # never turn an event that was excluded before into a logged event.
        for pattern in exclude_apps or []:
            if found_in(pattern, current_window.get("app", "")):
                return None

    if research_category_map is not None:
        return research_transform(
            current_window,
            research_category_map,
            app_category_map=research_app_category_map,
        )

    if exclude_title or any(
        found_in(pattern, current_window["title"]) for pattern in exclude_titles or []
    ):
        current_window["title"] = "excluded"
        title_excluded = True
    else:
        title_excluded = any(
            found_in(pattern, original_title) for pattern in exclude_titles or []
        )
        if title_excluded:
            # Only the original title matched. A redaction replaced all of it,
            # so keep the user's replacement. A rewrite leaves the rest of the
            # title, which must not be logged: see what the rules do without it.
            redacted = apply_privacy_filters(
                original_window,
                [r for r in privacy_filter_rules or [] if r["action"] != "rewrite"],
            )
            title = redacted["title"] if redacted else original_title
            # A replacement that itself matches an exclusion is excluded too,
            # as in the first branch above.
            current_window["title"] = (
                "excluded"
                if title == original_title
                or any(found_in(pattern, title) for pattern in exclude_titles or [])
                else title
            )

    if title_excluded:
        # The URL identifies the page at least as precisely as the title, so an
        # excluded window must not report it either (matches the swift helper).
        current_window.pop("url", None)

    return current_window
