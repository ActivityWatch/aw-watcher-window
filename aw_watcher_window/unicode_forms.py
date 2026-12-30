"""Exclusions and privacy rules have to match a title however its accents are stored."""

import re
import unicodedata
from typing import Callable, Iterator, List, Match, Pattern, Tuple


def composed(text: str) -> str:
    """The text with each accented letter as one character (Unicode NFC)."""
    return unicodedata.normalize("NFC", text)


def _decomposed(text: str) -> str:
    """The text with each accent as a separate mark (Unicode NFD)."""
    return unicodedata.normalize("NFD", text)


def _is_part_of_a_letter(char: str) -> bool:
    """Whether it is a mark, such as an accent, or a part of a Korean letter."""
    return unicodedata.category(char)[0] == "M" or "\u1100" <= char <= "\u11ff"


def _needs_separate_marks(pattern: str, text: str) -> bool:
    """Whether a pattern has to see the text with each accent as a separate mark.

    That is when the pattern itself changes if it is composed, and when it has a mark that
    is hidden in a letter of the text. In "[ae]\u0301" the mark follows a "]", which has no
    form with an accent. A range like "[\u0300-\u036f]" has every mark between its ends.
    The marks of emoji and of Japanese variants are in no letter.
    """
    if pattern.isascii():
        return False
    if composed(pattern) != pattern:
        return True
    in_letters, separate = composed(text), _decomposed(text)
    ranges = [(char, char) for char in set(pattern)]
    ranges += re.findall("(?s)(?=(.)-(.))", pattern)
    ranges = [r for r in ranges if all(map(_is_part_of_a_letter, r))]
    return any(
        separate.count(char) > in_letters.count(char)
        for char in set(separate)
        if any(first <= char <= last for first, last in ranges)
    )


def _other_forms(pattern: Pattern[str], text: str) -> List[Callable[[str], str]]:
    """How to change a text before it is tried again, after the text as it came.

    The pattern itself is never rewritten: composing "e\u0301?" would make the "?" apply
    to the letter, and the ends of a range like [x-y] can move. So a pattern with
    separate marks, such as one pasted from a file name, needs the text that way too.
    """
    if _needs_separate_marks(pattern.pattern, text):
        return [composed, _decomposed]
    return [composed]


def found_in(pattern: Pattern[str], text: str) -> bool:
    """Whether the pattern matches the text, however the accents of either are stored.

    macOS stores "\u00e9" in file names, and so in window titles, as a letter and a
    separate mark, while a keyboard types one character. The text is also compared as it
    came: what an existing rule keeps out must stay out.
    """
    return bool(pattern.search(text)) or any(
        pattern.search(form(text)) for form in _other_forms(pattern, text)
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
    # Matches in the same letter, such as two of its marks, are one replacement
    runs: List[List[Match[str]]] = []
    for match in pattern.finditer(changed):
        if match.end() == match.start():
            yield starts[match.start()], starts[match.start()], match.expand(replacement)
        elif runs and starts[match.start()] == starts[runs[-1][-1].end() - 1]:
            runs[-1].append(match)
        else:
            runs.append([match])
    for run in runs:
        start, end = run[0].start(), run[-1].end()
        # A match that starts with a mark leaves the letter before it, and other marks
        new = changed[starts.index(starts[start]) : start]
        position = start
        for match in run:
            new += changed[position : match.start()] + match.expand(replacement)
            position = match.end()
        last = run[-1].start()
        if last > 0 and starts[last - 1] == starts[end - 1]:
            while starts[position] == starts[end - 1]:
                new += changed[position]
                position += 1
        yield starts[start], ends[end - 1], new


def replace_in(pattern: Pattern[str], replacement: str, text: str) -> str:
    """Like ``pattern.sub``, however the accents are stored.

    Everything is searched in the original text, so nothing is replaced twice, and what
    is not replaced stays as it came.
    """
    as_it_came = pattern.sub(replacement, text)
    forms = _other_forms(pattern, text)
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
