"""Exclusions must cover every field that identifies what they exclude."""

import re
import unicodedata

import pytest

from aw_watcher_window.main import transform_window, try_compile_regex
from aw_watcher_window.privacy_filter import compile_privacy_rules


def chrome_window():
    # Shape returned by printAppStatus.jxa for a browser window.
    return {
        "app": "Google Chrome",
        "title": "MyBank - Account 1234",
        "url": "https://mybank.example/accounts/1234",
        "incognito": False,
    }


def test_exclude_titles_also_drops_url():
    result = transform_window(
        chrome_window(), exclude_titles=[re.compile("mybank", re.IGNORECASE)]
    )
    assert result["title"] == "excluded"
    # The URL names the page at least as precisely as the title, and the
    # macOS swift helper already clears it for an excluded title.
    assert "url" not in result


def test_exclude_title_flag_also_drops_url():
    result = transform_window(chrome_window(), exclude_title=True)
    assert result["title"] == "excluded"
    assert "url" not in result


def test_non_matching_exclude_titles_keeps_url():
    result = transform_window(
        chrome_window(), exclude_titles=[re.compile("unrelated", re.IGNORECASE)]
    )
    assert result["url"] == "https://mybank.example/accounts/1234"


def test_exclude_apps_matches_app_before_privacy_redaction():
    rules = compile_privacy_rules(
        [
            {
                "pattern": "1Password",
                "field": "app",
                "action": "redact",
                "replacement": "secret",
            }
        ]
    )
    window = {"app": "1Password", "title": "Vault: bank login"}
    result = transform_window(
        window,
        exclude_apps=[re.compile("1Password", re.IGNORECASE)],
        privacy_filter_rules=rules,
    )
    # exclude_apps means "never logged"; redacting the app name first must
    # not let the vault title through.
    assert result is None


@pytest.mark.parametrize(
    "pattern, expected_title, keep_url",
    [
        ("MyBank", "REDACTED", False),
        ("REDACTED", "excluded", False),
        ("unrelated", "REDACTED", True),
    ],
)
def test_title_exclusions_with_privacy_redaction(pattern, expected_title, keep_url):
    rules = compile_privacy_rules(
        [{"pattern": "MyBank", "action": "redact", "replacement": "REDACTED"}]
    )
    result = transform_window(
        chrome_window(),
        exclude_titles=[re.compile(pattern)],
        privacy_filter_rules=rules,
    )
    assert result["title"] == expected_title
    assert ("url" in result) == keep_url


def test_exclude_apps_still_matches_privacy_replacement():
    rules = compile_privacy_rules(
        [
            {
                "pattern": "1Password",
                "field": "app",
                "action": "redact",
                "replacement": "Password Manager",
            }
        ]
    )
    result = transform_window(
        {"app": "1Password", "title": "Vault: bank login"},
        exclude_apps=[re.compile("^Password Manager$")],
        privacy_filter_rules=rules,
    )
    assert result is None


def test_title_exclusion_does_not_preempt_privacy_drop_without_title():
    rules = compile_privacy_rules(
        [{"pattern": "Chrome", "field": "app", "action": "drop"}]
    )
    assert transform_window(
        {"app": "Google Chrome"},
        exclude_titles=[re.compile("MyBank")],
        privacy_filter_rules=rules,
    ) is None


def rewrite_rule(pattern, replacement=""):
    return {"pattern": pattern, "action": "rewrite", "replacement": replacement}


def test_rewrite_rule_cannot_uncover_an_excluded_title():
    # A rewrite keeps the rest of the title, unlike a redaction.
    window = {
        "app": "firefox",
        "title": "My diagnosis - Mozilla Firefox Private Browsing",
        "url": "https://clinic.example/diagnosis",
    }
    result = transform_window(
        window,
        exclude_titles=[re.compile("private browsing", re.IGNORECASE)],
        privacy_filter_rules=compile_privacy_rules(
            [rewrite_rule(r"\s*- Mozilla Firefox.*$")]
        ),
    )
    assert result == {"app": "firefox", "title": "excluded"}


def test_rewrite_of_a_redacted_title_stays_covered():
    rules = [
        {"pattern": "MyBank", "action": "redact", "replacement": "REDACTED"},
        rewrite_rule("^RED", "X"),
    ]
    result = transform_window(
        chrome_window(),
        exclude_titles=[re.compile("mybank", re.IGNORECASE)],
        privacy_filter_rules=compile_privacy_rules(rules),
    )
    assert result["title"] == "REDACTED"
    assert "url" not in result


def test_replacement_matching_an_exclusion_is_excluded_after_a_rewrite():
    # The rewrite turns the redaction's "REDACTED" into "XACTED" on the first
    # pass, so only the original title matches; the rewrite-free pass then
    # yields "REDACTED", which the second exclusion pattern matches.
    rules = [
        {"pattern": "MyBank", "action": "redact", "replacement": "REDACTED"},
        rewrite_rule("^RED", "X"),
    ]
    result = transform_window(
        chrome_window(),
        exclude_titles=[re.compile("mybank", re.IGNORECASE), re.compile("REDACTED")],
        privacy_filter_rules=compile_privacy_rules(rules),
    )
    assert result["title"] == "excluded"
    assert "url" not in result


def test_redaction_for_another_app_does_not_uncover_an_excluded_title():
    rules = [
        {"pattern": ".", "action": "redact", "replacement": "Banking", "app": "vault"},
        rewrite_rule(r"\s*- Mozilla Firefox.*$"),
    ]
    result = transform_window(
        {"app": "firefox", "title": "Banking - Mozilla Firefox Private Browsing"},
        exclude_titles=[re.compile("private browsing", re.IGNORECASE)],
        privacy_filter_rules=compile_privacy_rules(rules),
    )
    assert result["title"] == "excluded"


# ---------------------------------------------------------------------------
# A keyboard types "ä" as one character, a file name on a Mac has two


def _forms(word):
    forms = [unicodedata.normalize(form, word) for form in ("NFC", "NFD")]
    assert forms[0] != forms[1]
    return forms


@pytest.fixture(params=["Geh\u00e4lter", "\u7d66\u4e0e\u30c7\u30fc\u30bf", "\ubcf4\uace0\uc11c"])
def forms(request):
    return _forms(request.param)


def _rules(pattern, **rule):
    rules = compile_privacy_rules([{"pattern": pattern, **rule}])
    assert len(rules) == 1
    return rules


def test_exclusions_see_accents_however_they_are_stored(forms):
    for entry in forms:
        pattern = try_compile_regex(entry)
        for word in forms:
            window = {"app": "Numbers", "title": f"{word} 2026.xlsx"}
            result = transform_window(dict(window), exclude_titles=[pattern])
            assert result["title"] == "excluded"
            window = {"app": word, "title": "2026"}
            assert transform_window(window, exclude_apps=[pattern]) is None


def test_privacy_rules_see_accents_however_they_are_stored(forms):
    for pattern in forms:
        for word in forms:
            window = {"app": "Numbers", "title": f"{word} 2026.xlsx"}

            def title(**rule):
                result = transform_window(
                    dict(window), privacy_filter_rules=_rules(pattern, **rule)
                )
                return result and result["title"]

            assert title(action="drop") is None
            assert title(action="redact") == "excluded"
            assert title(action="rewrite", replacement="X") == "X 2026.xlsx"


def test_accents_that_no_rule_is_about_stay_as_stored():
    title = "re\u0301sume\u0301 - Excel"
    for rule, expected in [
        ({"pattern": "bank", "action": "drop"}, title),
        ({"pattern": " - Excel$", "action": "rewrite", "replacement": ""}, title[:-8]),
    ]:
        window = {"app": "Excel", "title": title}
        result = transform_window(window, privacy_filter_rules=_rules(**rule))
        assert result["title"] == expected


@pytest.mark.parametrize(
    "pattern, title",
    [
        # Nothing to compose with: the character before the mark is a "]", "." or ")"
        (pattern, title)
        for pattern in ("[ae]\u0301", "caf.\u0301", "(e)\u0301", "caf.[\u0300-\u036f]")
        for title in ("caf\u00e9", "cafe\u0301")
    ]
    # Korean, a consonant in brackets and the vowel after it
    + [("[\u1112]\u1161", "\ud55c")],
)
def test_a_mark_after_a_group_or_a_dot_finds_the_typed_letter(pattern, title):
    window = {"app": "Numbers", "title": title}
    result = transform_window(dict(window), exclude_titles=[try_compile_regex(pattern)])
    assert result["title"] == "excluded"
    rules = _rules(pattern, action="drop")
    assert transform_window(dict(window), privacy_filter_rules=rules) is None


def test_rewrite_with_a_mark_after_a_group():
    for title in ("caf\u00e9 26", "cafe\u0301 26"):
        rules = _rules("caf[ae]\u0301", action="rewrite", replacement="X")
        window = {"app": "Numbers", "title": title}
        assert transform_window(window, privacy_filter_rules=rules)["title"] == "X 26"


@pytest.mark.parametrize(
    "pattern, title, expected",
    [
        ("\u0301", "caf\u00e9 26", "cafe 26"),
        ("\u0301", "cafe\u0301 26", "cafe 26"),
        # Two marks on one letter, both or one of them taken away
        ("[\u0301\u0302]", "\u1ebf", "e"),
        ("[\u0301\u0302]", "e\u0302\u0301", "e"),
        ("\u0302", "e\u0302\u0301", "e\u0301"),
        # Only the composed form has the match, and "x" has no form with an accent
        ("(?<=caf\u00e9 x)\u0301", "cafe\u0301 x\u0301", "cafe\u0301 x"),
        # The accent of "e" is in no match, so it stays, also after a match that began before
        ("e|\u0308", "cafe\u0301 a\u0308", "caf\u0301 a"),
        ("\u0308e", "a\u0308e\u0301", "a\u0301"),
    ],
)
def test_a_rule_that_takes_only_a_mark_away_leaves_the_letter(pattern, title, expected):
    rules = _rules(pattern, action="rewrite", replacement="")
    window = {"app": "Numbers", "title": title}
    assert transform_window(window, privacy_filter_rules=rules)["title"] == expected


KEPT_OUT_TODAY = [
    ("cafe", "cafe\u0301"),
    ("\\u0301", "cafe\u0301"),
    # Rules with separate marks, such as one pasted from a file name
    ("cafe\u0301?$", "cafe"),
    ("\u1112\u1161", "\u1112\u1161\u11ab\u1100\u116e\u11a8"),
    # The composed form of this is no valid range
    ("[\uf900-\ufa6d]", "\uf900"),
    # Composing changes the first letter, so the title was tried with separate marks
    ("\u212b|cafe", "caf\u00e9"),
]


@pytest.mark.parametrize("pattern, title", KEPT_OUT_TODAY)
def test_what_a_rule_keeps_out_today_stays_out(pattern, title):
    window = {"app": "Numbers", "title": title}
    result = transform_window(dict(window), exclude_titles=[try_compile_regex(pattern)])
    assert result["title"] == "excluded"
    rules = _rules(pattern, action="drop")
    assert transform_window(dict(window), privacy_filter_rules=rules) is None


@pytest.mark.parametrize(
    "pattern, title",
    # Composed, the first would find "caf" and the second every small letter
    [
        ("^cafe\u0301?$", "caf"),
        ("[\u212a-\u212b]", "report"),
        # An emoji is no accent: "^e" doesn't find the "\u00e9" of "\u00e9t\u00e9"
        ("\u2764\ufe0f|^e", "\u00e9t\u00e9"),
        ("1\ufe0f\u20e3|^e", "\u00e9t\u00e9"),
        # Nor are the marks of Japanese variants, or a Thai vowel
        ("\u845b\U000e0100|^e", "\u00e9t\u00e9"),
        ("\u0e17\u0e35|^e", "\u00e9t\u00e9"),
        # Nor a range of marks that has none of the title's
        ("[\u0302-\u036f]|^e", "\u00e9t\u00e9"),
    ],
)
def test_a_rule_with_separate_marks_finds_nothing_else(pattern, title):
    window = {"app": "Numbers", "title": title}
    result = transform_window(dict(window), exclude_titles=[try_compile_regex(pattern)])
    assert result["title"] == title
    rules = _rules(pattern, action="drop")
    assert transform_window(dict(window), privacy_filter_rules=rules) == window


@pytest.mark.parametrize(
    "pattern, replacement, title, expected",
    [
        # The whole match is the same in both forms, the group is not
        (r"^(.*?)( - Geh\u00e4lter.*)?$", r"\1", "Numbers - Geha\u0308lter 26", "Numbers"),
        (r"^(.*?)( - Geh\u00e4lter.*)? - Excel$", r"\1", "N - Geha\u0308lter 26 - Excel", "N"),
        # What only one form finds is replaced as well
        (r"cafe|Geh\u00e4lter", "X", "cafe Geha\u0308lter", "X X"),
        (r"^\(\d+\) ", "", "(1) (2) cafe\u0301", "(2) cafe\u0301"),
        # Nothing is replaced twice
        (r"(foo|caf\u00e9)", r"[\1]", "foo cafe\u0301", "[foo] [cafe\u0301]"),
        (r"^\(\d+\) |e", "", "(1) (2) cafe\u0301", "(2) caf\u0301"),
        # What was rewritten before still is, also where the composed title has a shorter match
        (r"cafe.*|c", "", "cafe\u0301 secret", ""),
        # The rest stays as it came
        (r"Geh\u00e4lter|cafe", "X", "re\u0301sume\u0301 Geha\u0308lter cafe", "re\u0301sume\u0301 X X"),
    ],
)
def test_rewrite_finds_accents_however_they_are_stored(pattern, replacement, title, expected):
    rules = _rules(pattern, action="rewrite", replacement=replacement)
    window = {"app": "Numbers", "title": title}
    assert transform_window(window, privacy_filter_rules=rules)["title"] == expected


def test_app_scope_sees_accents_however_they_are_stored():
    typed, on_mac = _forms("Aper\u00e7u")
    rules = _rules("bank", action="drop", app=typed)
    assert transform_window({"app": on_mac, "title": "bank"}, privacy_filter_rules=rules) is None


# ---------------------------------------------------------------------------
# Spaces and invisible characters that nobody types, but titles have

# (what the title has, an entry that somebody types): the same on the screen
LOOKALIKES = [
    ("Tarjeta (105\u00a0x\u00a0148\u00a0mm)", r"105 x 148 mm"),
    ("Prix : 1\u202f000 \u20ac", "1 000 \u20ac"),
    ("Docs - Work - Microsoft\u200b Edge", "Microsoft Edge"),
    ("\u200eWhatsApp", "^WhatsApp$"),
    ("cafe\u200b\u0301", "^caf\u00e9$"),
    ("cafe\u200b\u0301", "^caf[ae]\u0301$"),
    # The entry itself has such a character, for example copied from the title
    ("105\u00a0x", "105\u00a0x"),
    ("105\u00a0x", r"105\xa0x"),
    ("Microsoft\u200b Edge", "Microsoft. Edge"),
]


@pytest.mark.parametrize("text, entry", LOOKALIKES)
def test_exclusions_see_other_spaces_and_invisible_characters(text, entry):
    pattern = try_compile_regex(entry)
    result = transform_window({"app": "x", "title": text}, exclude_titles=[pattern])
    assert result["title"] == "excluded"
    assert transform_window({"app": text, "title": ""}, exclude_apps=[pattern]) is None
    for action, expected in [
        ("drop", None),
        ("redact", {"app": "x", "title": "excluded"}),
    ]:
        rules = _rules(entry, action=action)
        window = {"app": "x", "title": text}
        assert transform_window(window, privacy_filter_rules=rules) == expected


@pytest.mark.parametrize(
    "text, entry",
    [
        ("Microsoft\u200bEdge", "Microsoft Edge"),
        # A dot must not see the mark of a letter
        ("cafe\u200b\u0301", "^cafe.$"),
        # Joiners change how the letters around them look
        (
            "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
            "\u0645\u06cc\u062e\u0648\u0627\u0647\u0645",
        ),
    ],
)
def test_a_title_that_looks_different_is_kept(text, entry):
    window = {"app": "x", "title": text}
    result = transform_window(dict(window), exclude_titles=[try_compile_regex(entry)])
    assert result == window


@pytest.mark.parametrize(
    "pattern, replacement, title, expected",
    [
        # Only the match is replaced, the rest stays as it came
        (" - Microsoft Edge$", "", "1\u00a0000 - Microsoft\u200b Edge", "1\u00a0000"),
        (
            "105 x 148",
            "X",
            "a\u00a0b 105\u00a0x\u00a0148\u00a0mm",
            "a\u00a0b X\u00a0mm",
        ),
        ("^WhatsApp", "X", "\u200eWhatsApp", "\u200eX"),
        ("caf\u00e9", "X", "a cafe\u200b\u0301 b", "a X b"),
        (r"(\w+) x (\w+)", r"\2 x \1", "105\u00a0x\u00a0148", "148 x 105"),
        # What a group stands for stays as it came as well, and nothing is there twice
        (
            "^(.*?) - Microsoft Edge$",
            r"\1",
            "1\u00a0000 - Microsoft\u200b Edge",
            "1\u00a0000",
        ),
        (
            "(?P<page>.*) - (Microsoft) Edge$",
            r"[\g<page>]",
            "a\u00a0b\u200f - Microsoft\u200b Edge",
            "[a\u00a0b\u200f]",
        ),
        ("^(.*) x$", r"[\1]", "\u200ea\u00a0x\u200f", "\u200e[a]\u200f"),
        ("(x)? (y)", r"\1\2\n", "a\u00a0y", "ay\n"),
        # Found in the title as it came, too, and not replaced twice
        ("a|b", "ab", "a\u00a0b", "ab\u00a0ab"),
        ("\u00a0", "", "a\u00a0b", "ab"),
        # Two accents around an invisible character: both were replaced before
        (".\u0301", "", "e\u0301\u200b\u0301", ""),
        # The rule changes only a space or an invisible character, next to an accent
        ("(caf\u00e9)\\s", r"\1 ", "cafe\u0301\u00a0x", "cafe\u0301 x"),
        ("(caf\u00e9)\u200b", r"\1", "cafe\u0301\u200bx", "cafe\u0301x"),
        # Something is inserted, once, next to an invisible character
        ("^| x", "#", "\u200ea\u00a0x", "#\u200ea#"),
        (r"\b| x", "#", "\u200ea\u00a0x", "\u200e#a###"),
        # The rule itself finds a place on each side of the invisible character
        (r"\b", "#", "a\u200bb", "#a#\u200b#b#"),
        # Nothing to do with the rule
        ("bank", "X", "a\u00a0b\u200b", "a\u00a0b\u200b"),
    ],
)
def test_rewrite_sees_other_spaces_and_invisible_characters(
    pattern, replacement, title, expected
):
    rules = _rules(pattern, action="rewrite", replacement=replacement)
    window = {"app": "x", "title": title}
    assert transform_window(window, privacy_filter_rules=rules)["title"] == expected


def test_a_rule_for_an_app_sees_invisible_characters_in_its_name():
    rules = _rules("Anna", action="drop", app="WhatsApp")
    window = {"app": "\u200eWhatsApp", "title": "Anna"}
    assert transform_window(window, privacy_filter_rules=rules) is None
