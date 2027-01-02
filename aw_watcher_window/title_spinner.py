"""Titles that only differ in an animated spinner are one title.

Terminal tools such as Codex show a braille spinner in the window title and turn it
about ten times a second. Each frame is a different title, so each became an event of
its own: 68,737 events in one day from one session, enough to keep aw-server busy for
minutes on every query that covered the day.
"""

# "Braille Patterns", the block the spinner frames are drawn from (⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏)
_BRAILLE_FIRST = 0x2800
_BRAILLE_LAST = 0x28FF


def without_spinner(title):
    """The title without braille spinner frames; any other title unchanged."""
    if not isinstance(title, str) or not any(
        _BRAILLE_FIRST <= ord(char) <= _BRAILLE_LAST for char in title
    ):
        return title
    kept = "".join(
        char for char in title if not _BRAILLE_FIRST <= ord(char) <= _BRAILLE_LAST
    )
    # "⠋ codex" and "codex ⠋" both become "codex"
    return " ".join(kept.split())
