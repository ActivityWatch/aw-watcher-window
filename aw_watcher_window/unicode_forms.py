"""Exclusions and privacy rules have to match a title however its accents are stored."""

import re
import unicodedata
from functools import lru_cache
from typing import Pattern


def composed(text: str) -> str:
    """The text with each accented letter as one character (Unicode NFC)."""
    return unicodedata.normalize("NFC", text)


@lru_cache(maxsize=None)
def _composed_pattern(pattern: Pattern[str]) -> Pattern[str]:
    if composed(pattern.pattern) == pattern.pattern:
        return pattern
    try:
        return re.compile(composed(pattern.pattern), pattern.flags)
    except re.error:  # composing moved the end of a range like [x-y] before its start
        return pattern


def found_in(pattern: Pattern[str], text: str) -> bool:
    """Whether the pattern matches the text, however the accents of either are stored.

    macOS stores "\u00e9" in file names, and so in window titles, as a letter and a
    separate mark, while a keyboard types one character. Pattern and text are also
    compared as they came: what an existing rule keeps out must stay out.
    """
    return any(
        p.search(t)
        for p in {pattern, _composed_pattern(pattern)}
        for t in {text, composed(text)}
    )


def replace_in(pattern: Pattern[str], replacement: str, text: str) -> str:
    """Like ``pattern.sub``, however the accents are stored.

    Leaves the rest of the text as it came if the pattern finds the same either way.
    """
    as_it_came = pattern.sub(replacement, text)
    pattern, replacement = _composed_pattern(pattern), composed(replacement)
    if composed(as_it_came) == composed(pattern.sub(replacement, composed(text))):
        return as_it_came
    return pattern.sub(replacement, composed(as_it_came))
