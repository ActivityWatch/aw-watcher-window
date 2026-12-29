"""Exclusions and privacy rules have to match a title however its accents are stored."""

import unicodedata
from typing import Callable, Iterator, List, Pattern, Tuple


def composed(text: str) -> str:
    """The text with each accented letter as one character (Unicode NFC)."""
    return unicodedata.normalize("NFC", text)


def _decomposed(text: str) -> str:
    """The text with each accent as a separate mark (Unicode NFD)."""
    return unicodedata.normalize("NFD", text)


def _other_forms(pattern: Pattern[str]) -> List[Callable[[str], str]]:
    """How to change a text before it is tried again, after the text as it came.

    The pattern itself is never rewritten: composing "e\u0301?" would make the "?" apply
    to the letter, and the ends of a range like [x-y] can move. So a pattern with
    separate marks, such as one pasted from a file name, needs the text that way too.
    """
    if composed(pattern.pattern) == pattern.pattern:
        return [composed]
    return [composed, _decomposed]


def found_in(pattern: Pattern[str], text: str) -> bool:
    """Whether the pattern matches the text, however the accents of either are stored.

    macOS stores "\u00e9" in file names, and so in window titles, as a letter and a
    separate mark, while a keyboard types one character. The text is also compared as it
    came: what an existing rule keeps out must stay out.
    """
    return bool(pattern.search(text)) or any(
        pattern.search(form(text)) for form in _other_forms(pattern)
    )


def _letters(text: str) -> Iterator[str]:
    """The text in pieces that can be composed one by one."""
    letter = ""
    for char in text:
        if letter and (
            unicodedata.combining(char)
            or composed(letter + char) != composed(letter) + composed(char)
        ):
            letter += char
            continue
        if letter:
            yield letter
        letter = char
    if letter:
        yield letter


def _replacements(
    pattern: Pattern[str], replacement: str, text: str, form: Callable[[str], str]
) -> Iterator[Tuple[int, int, str]]:
    """What to put where in `text`, for the matches in one of its forms."""
    changed, starts, ends, position = "", [], [], 0
    for letter in _letters(text):
        in_form = form(letter)
        changed += in_form
        starts += [position] * len(in_form)
        position += len(letter)
        ends += [position] * len(in_form)
    starts.append(position)
    for match in pattern.finditer(changed):
        start, end = match.span()
        yield (
            starts[start],
            ends[end - 1] if end > start else starts[start],
            match.expand(replacement),
        )


def replace_in(pattern: Pattern[str], replacement: str, text: str) -> str:
    """Like ``pattern.sub``, however the accents are stored.

    Everything is searched in the original text, so nothing is replaced twice, and what
    is not replaced stays as it came.
    """
    as_it_came = pattern.sub(replacement, text)
    forms = _other_forms(pattern)
    if all(
        composed(pattern.sub(replacement, form(text))) == composed(as_it_came)
        for form in forms
    ):
        return as_it_came

    found = [r for form in forms for r in _replacements(pattern, replacement, text, form)]
    found += [
        (m.start(), m.end(), m.expand(replacement)) for m in pattern.finditer(text)
    ]
    # Matches that overlap are replaced together, by what the longest one says
    groups: List[List[Tuple[int, int, str]]] = []
    group_end = 0
    for match in sorted(found, key=lambda r: r[:2]):
        if groups and (match[0] < group_end or match[:2] == groups[-1][0][:2]):
            groups[-1].append(match)
            group_end = max(group_end, match[1])
        else:
            groups.append([match])
            group_end = match[1]
    result, position = "", 0
    for group in groups:
        result += text[position : group[0][0]]
        result += max(group, key=lambda r: r[1] - r[0])[2]
        position = max(end for _, end, _ in group)
    return result + text[position:]
