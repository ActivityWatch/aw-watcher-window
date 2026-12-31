"""Exclusions and privacy rules have to match a title that looks the same as they do.

Its accents can be stored in two ways, and it can have special spaces or invisible characters.
"""

import re
import unicodedata
from typing import Callable, Iterator, List, Match, Pattern, Tuple

# Spaces that look like the one on the keyboard: "105\u00a0x\u00a0148\u00a0mm"
_SPACES = "\u00a0\u1680\u202f\u205f\u3000" + "".join(map(chr, range(0x2000, 0x200B)))
# Characters nobody sees: "Microsoft\u200b Edge", "\u200eWhatsApp" on a Mac. The joiners
# U+200C and U+200D are not among them, they change how the letters around them look.
_INVISIBLE = "\u00ad\u061c\u200b\u200e\u200f\u2060\ufeff" + "".join(
    map(chr, [*range(0x202A, 0x202F), *range(0x2066, 0x206A)])
)
_AS_TYPED = str.maketrans(_SPACES, " " * len(_SPACES), _INVISIBLE)


def composed(text: str) -> str:
    """The text with each accented letter as one character (Unicode NFC)."""
    return unicodedata.normalize("NFC", text)


def _decomposed(text: str) -> str:
    """The text with each accent as a separate mark (Unicode NFD)."""
    return unicodedata.normalize("NFD", text)


def as_typed(text: str) -> str:
    """The composed text with only ordinary spaces and without invisible characters.

    That is how somebody would type it: a keyboard has no U+00A0 and no U+200B.
    """
    return text if text.isascii() else composed(text.translate(_AS_TYPED))


def _decomposed_as_typed(text: str) -> str:
    return _decomposed(as_typed(text))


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
    forms: List[Callable[[str], str]] = [composed]
    if _needs_separate_marks(pattern.pattern, text):
        forms.append(_decomposed)
    typed = as_typed(text)
    if typed != composed(text):
        forms.append(as_typed)
        if _needs_separate_marks(pattern.pattern, typed):
            forms.append(_decomposed_as_typed)
    return forms


def found_in(pattern: Pattern[str], text: str) -> bool:
    """Whether the pattern matches the text, or another text that looks the same.

    macOS stores "\u00e9" in file names, and so in window titles, as a letter and a
    separate mark, while a keyboard types one character. Many web pages have U+00A0 for a
    space, and Edge puts U+200B into its own name. The text is also compared as it came:
    what an existing rule keeps out must stay out.
    """
    return bool(pattern.search(text)) or any(
        pattern.search(form(text)) for form in _other_forms(pattern, text)
    )


def _merges(letter: str, char: str) -> bool:
    """Whether a character can't be composed without the letter before it."""
    return composed(letter + char) != composed(letter) + composed(char)


def _letters(text: str, form: Callable[[str], str]) -> Iterator[str]:
    """The text in pieces that can be changed to that form one by one."""
    letter = invisible = ""
    for char in text:
        if letter and not form(char):
            # It is left out, so the letter may go on after it: "e\u200b\u0301"
            invisible += char
        elif letter and (
            _merges(form(letter), char)
            or (not invisible and unicodedata.combining(char))
        ):
            letter += invisible + char
            invisible = ""
        else:
            if letter:
                yield letter
            yield from invisible
            letter, invisible = char, ""
    if letter:
        yield letter
    yield from invisible


def _expand(
    match: Match[str], replacement: str, piece: Callable[[int, int], str]
) -> str:
    """``match.expand``, but `piece` says what a group such as ``\\1`` stands for.

    Only `re` can read a template, so a stand-in with the same groups expands it.
    """
    if "\\" not in replacement:
        return replacement
    names = {number: f"?P<{name}>" for name, number in match.re.groupindex.items()}
    whole, *groups = [
        piece(*match.span(i)) if match.start(i) >= 0 else ""
        for i in range(match.re.groups + 1)
    ]
    captures = "".join(
        f"({names.get(i, '')}.{{{len(group)}}})" for i, group in enumerate(groups, 1)
    )
    stand_in = re.match(f"(?s).{{{len(whole)}}}(?={captures})", whole + "".join(groups))
    assert stand_in
    return stand_in.expand(replacement)


def _replacements(
    pattern: Pattern[str], replacement: str, text: str, form: Callable[[str], str]
) -> Iterator[Tuple[int, int, str]]:
    """What to put where in `text`, for the matches in one of its forms."""
    changed, starts, ends, position = "", [], [], 0
    for letter in _letters(text, form):
        in_form = form(letter)
        changed += in_form
        starts += [position] * len(in_form)
        position += len(letter)
        ends += [position] * len(in_form)
    starts.append(position)

    def expand(match: Match[str]) -> str:
        def as_it_came(start: int, end: int) -> str:
            if start == end:
                return ""
            if (start and starts[start - 1] == starts[start]) or (
                starts[end - 1] == starts[end]
            ):
                return changed[start:end]  # It begins or ends inside a letter
            # An invisible character belongs to what is before it. After the match it
            # stays in the title anyway
            stop = starts[end] if end < match.end() else ends[end - 1]
            return text[starts[start] : stop]

        return _expand(match, replacement, as_it_came)

    # Matches in the same letter, such as two of its marks, are one replacement
    runs: List[List[Match[str]]] = []
    for match in pattern.finditer(changed):
        if match.end() == match.start():
            yield starts[match.start()], starts[match.start()], expand(match)
        elif runs and starts[match.start()] == starts[runs[-1][-1].end() - 1]:
            runs[-1].append(match)
        else:
            runs.append([match])
    for run in runs:
        start, end = run[0].start(), run[-1].end()
        # A match can begin or end inside a letter. The rest of that letter stays
        new = changed[starts.index(starts[start]) : start]
        position = start
        for match in run:
            new += changed[position : match.start()] + expand(match)
            position = match.end()
        while starts[position] == starts[end - 1]:
            new += changed[position]
            position += 1
        yield starts[start], ends[end - 1], new


def replace_in(pattern: Pattern[str], replacement: str, text: str) -> str:
    """Like ``pattern.sub``, but for everything that :func:`found_in` finds.

    Everything is searched in the original text, so nothing is replaced twice, and what
    is not replaced stays as it came.
    """
    as_it_came = pattern.sub(replacement, text)
    forms = _other_forms(pattern, text)

    def finds_the_same(form: Callable[[str], str]) -> bool:
        # A rule can be about the spaces themselves, so they count where the form keeps them
        same = composed if form in (composed, _decomposed) else as_typed
        return same(pattern.sub(replacement, form(text))) == same(as_it_came)

    if all(map(finds_the_same, forms)):
        return as_it_came

    found: List[Tuple[int, int, str]] = []
    # What is found with the invisible characters in the text, too
    places = {match.span() for match in pattern.finditer(text)}
    for form in forms:
        replacements = list(_replacements(pattern, replacement, text, form))
        found += replacements
        if form in (composed, _decomposed):
            places.update(r[:2] for r in replacements)
    found += [
        (m.start(), m.end(), m.expand(replacement)) for m in pattern.finditer(text)
    ]
    # Matches that overlap are replaced together, by what the longest one says
    groups: List[List[Tuple[int, int, str]]] = []
    group_end = 0
    for match in sorted(found, key=lambda r: r[:2]):
        if (
            groups
            and groups[-1][0][0] == group_end
            and match[0] == match[1]
            and (
                match[0] == group_end
                or match[:2] not in places
                and not as_typed(text[group_end : match[0]])
            )
        ):
            # Both only insert something, and at the same place, also if an invisible
            # character is in between that only the typed form leaves out
            continue
        if groups and match[0] < group_end:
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
