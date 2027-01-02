"""Hold back titles that keep changing, so one window can't flood the database.

A program that shows a live counter in its title (CEMU's FPS, a timer, a progress
percentage, an animated prefix) makes every poll a different title, so every poll
became an event of its own.

The rule only acts on sustained churn. While the same app has changed its title
more than MAX_CHANGES times in the last WINDOW seconds, a title-only change is
recorded at most once per INTERVAL. In between, the last recorded title keeps
running, so no time is lost. When the churn stops, the next title change is no
longer held, and the title that is current by then is recorded at the latest
INTERVAL after the previous change.

What is never held back:
- a change of app, or of URL (a different page is a real switch, even when its
  title is one that keeps changing). A change of URL also clears the app's history
  of title changes, so the new page is judged on its own titles,
- a title that an exclusion, redaction or research rule has replaced, and the first
  title after one (the rules have already seen every raw title: this runs after
  them, and a held title can't hide a switch to an excluded one or back). A rule
  that only rewrites part of a title doesn't count: the churn is judged on the
  title it leaves.

The Swift helper has the same rule in macos_state.swift (`TitleChurnLimiter`);
keep the two in step.
"""

from collections import deque

# More than this many title changes of one app in WINDOW seconds is churn. A person
# going through files or tabs stays well below it (one change every two seconds is
# 30); an FPS counter (60), a timer shown every second (60) or a spinner (600) is
# far above.
MAX_CHANGES = 30
WINDOW = 60.0
# While churning, one title change is recorded this often. 10 s is also the Swift
# helper's poll period, which is what records the current title there.
INTERVAL = 10.0


class TitleChurnLimiter:
    def __init__(self, max_changes=MAX_CHANGES, window=WINDOW, interval=INTERVAL):
        self.max_changes = max_changes
        self.window = window
        self.interval = interval
        # The last window sent on, whether its title was untouched by any rule, and
        # when its title last changed.
        self._last = None
        self._last_plain = False
        self._last_change_at = None
        # Per app: when its title changed (pruned to `window`), and the title last seen.
        self._changes = {}
        self._seen = {}
        # Per app: the URL it was last seen with.
        self._urls = {}

    def filter(self, window, plain, now):
        """Return the window to record for this poll.

        `plain` says that no rule excluded, redacted or replaced the title (a
        rewrite of part of it is still plain). `now` is a monotonic time in seconds.
        """
        app = window.get("app")
        title = window.get("title")

        if not plain:
            # Forget the title seen, so the first plain title afterwards is sent, not counted.
            self._seen.pop(app, None)
            return self._send(window, plain, now, changed=True)

        changed_app = (
            self._last is None
            or self._last.get("app") != app
            or self._last.get("url") != window.get("url")
            or not self._last_plain
        )
        url = window.get("url")
        if app in self._urls and self._urls[app] != url:
            # Another page in the same app, whatever was in front in between: the old
            # page's churn says nothing about the new one, and browsers often show the
            # new URL with the old title for a moment, which must not leave the new
            # page's title held.
            self._changes.pop(app, None)
        self._urls[app] = url
        # Only the newest max_changes + 1 matter for "more than max_changes in the
        # window", so the history and the pruning below have an upper limit.
        changes = self._changes.setdefault(app, deque(maxlen=self.max_changes + 1))
        if self._seen.get(app) != title:
            if app in self._seen:
                changes.append(now)
            self._seen[app] = title
        while changes and now - changes[0] > self.window:
            changes.popleft()
        if not changes:
            del self._changes[app]

        if changed_app:
            return self._send(window, plain, now, changed=True)
        if title == self._last.get("title"):
            return self._send(window, plain, now, changed=False)
        churning = len(changes) > self.max_changes
        if churning and now - self._last_change_at < self.interval:
            return dict(self._last)
        return self._send(window, plain, now, changed=True)

    def _send(self, window, plain, now, changed):
        if changed:
            self._last_change_at = now
        self._last = dict(window)
        self._last_plain = plain
        return window

    def reset(self):
        """Forget the last window, for example after an excluded app was in front."""
        self._last = None
        self._last_plain = False
