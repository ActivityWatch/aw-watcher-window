"""Tests for the watcher-side privacy filter."""

from pathlib import Path
from textwrap import dedent

import pytest
import tomlkit

from aw_watcher_window import privacy_filter
from aw_watcher_window.privacy_filter import apply_privacy_filters, compile_privacy_rules


# ---------------------------------------------------------------------------
# compile_privacy_rules
# ---------------------------------------------------------------------------


def test_compile_empty_rules():
    assert compile_privacy_rules([]) == []


def test_compile_valid_drop_rule():
    rules = compile_privacy_rules(
        [{"pattern": "(?i)incognito", "action": "drop"}]
    )
    assert len(rules) == 1
    assert rules[0]["action"] == "drop"
    assert rules[0]["field"] == "title"
    assert rules[0]["replacement"] == "excluded"


def test_compile_valid_redact_rule():
    rules = compile_privacy_rules(
        [{"pattern": "bank", "action": "redact", "replacement": "REDACTED", "field": "title"}]
    )
    assert len(rules) == 1
    assert rules[0]["replacement"] == "REDACTED"


def test_compile_defaults_to_redact():
    rules = compile_privacy_rules([{"pattern": "secret"}])
    assert rules[0]["action"] == "redact"


def test_compile_invalid_regex_skipped():
    rules = compile_privacy_rules([{"pattern": "[invalid(", "action": "drop"}])
    assert rules == []


def test_compile_non_string_pattern_skipped():
    rules = compile_privacy_rules([{"pattern": 123, "action": "drop"}])
    assert rules == []


def test_compile_unknown_action_skipped():
    rules = compile_privacy_rules([{"pattern": "foo", "action": "transform"}])
    assert rules == []


@pytest.mark.parametrize("action", [["drop"], {"type": "drop"}, 123, None])
def test_compile_non_string_action_skipped(action, caplog):
    with caplog.at_level("ERROR", logger="aw_watcher_window.privacy_filter"):
        rules = compile_privacy_rules(
            [{"pattern": "foo", "action": action}, {"pattern": "bar", "action": "drop"}]
        )
    assert len(rules) == 1
    assert rules[0]["pattern"].pattern == "bar"
    assert "unknown action" in caplog.text


def test_compile_missing_pattern_skipped():
    rules = compile_privacy_rules([{"action": "drop"}])
    assert rules == []


def test_compile_non_dict_skipped():
    rules = compile_privacy_rules(["not a dict"])
    assert rules == []


def test_compile_non_string_field_skipped():
    rules = compile_privacy_rules(
        [{"pattern": "bank", "action": "redact", "field": 123}]
    )
    assert rules == []


def test_compile_non_string_replacement_skipped():
    rules = compile_privacy_rules(
        [{"pattern": "bank", "action": "redact", "replacement": 123}]
    )
    assert rules == []


def test_compile_multiple_rules():
    raw = [
        {"pattern": "incognito", "action": "drop"},
        {"pattern": "bank", "action": "redact"},
    ]
    compiled = compile_privacy_rules(raw)
    assert len(compiled) == 2


# ---------------------------------------------------------------------------
# apply_privacy_filters
# ---------------------------------------------------------------------------


@pytest.fixture
def drop_rule():
    return compile_privacy_rules(
        [{"pattern": "(?i)private browsing|incognito", "action": "drop"}]
    )


@pytest.fixture
def redact_rule():
    return compile_privacy_rules(
        [{"pattern": "(?i)bank", "action": "redact", "replacement": "REDACTED"}]
    )


def test_no_rules_passes_through():
    window = {"app": "Firefox", "title": "Incognito Window"}
    assert apply_privacy_filters(window, []) == window


def test_drop_matching_event(drop_rule):
    window = {"app": "Firefox", "title": "Private Browsing - Mozilla Firefox"}
    result = apply_privacy_filters(window, drop_rule)
    assert result is None


def test_drop_case_insensitive(drop_rule):
    window = {"app": "Chrome", "title": "incognito"}
    result = apply_privacy_filters(window, drop_rule)
    assert result is None


def test_drop_non_matching_passes_through(drop_rule):
    window = {"app": "Firefox", "title": "Hacker News"}
    result = apply_privacy_filters(window, drop_rule)
    assert result == window


def test_redact_matching_title(redact_rule):
    window = {"app": "Chrome", "title": "My Bank - Dashboard"}
    result = apply_privacy_filters(window, redact_rule)
    assert result is not None
    assert result["title"] == "REDACTED"
    assert result["app"] == "Chrome"


def test_redact_default_replacement():
    rules = compile_privacy_rules([{"pattern": "secret", "action": "redact"}])
    window = {"app": "Terminal", "title": "secret notes"}
    result = apply_privacy_filters(window, rules)
    assert result["title"] == "excluded"


def test_redact_does_not_mutate_input(redact_rule):
    window = {"app": "Chrome", "title": "bankofamerica.com"}
    original_title = window["title"]
    apply_privacy_filters(window, redact_rule)
    assert window["title"] == original_title


def test_drop_does_not_mutate_input(drop_rule):
    window = {"app": "Firefox", "title": "Private Browsing"}
    original = dict(window)
    apply_privacy_filters(window, drop_rule)
    assert window == original


def test_field_not_present_skips_rule(redact_rule):
    window = {"app": "Terminal"}  # no 'title' field
    result = apply_privacy_filters(window, redact_rule)
    assert result == window


def test_non_string_field_skipped():
    rules = compile_privacy_rules([{"pattern": "123", "action": "drop", "field": "count"}])
    window = {"app": "Foo", "title": "bar", "count": 123}
    result = apply_privacy_filters(window, rules)
    assert result is not None  # non-string field value: rule skipped


def test_multiple_rules_first_drop_wins():
    rules = compile_privacy_rules(
        [
            {"pattern": "drop_me", "action": "drop"},
            {"pattern": "drop_me", "action": "redact"},
        ]
    )
    window = {"app": "App", "title": "drop_me now"}
    assert apply_privacy_filters(window, rules) is None


def test_multiple_rules_redact_then_drop():
    rules = compile_privacy_rules(
        [
            {"pattern": "bank", "action": "redact", "replacement": "REDACTED"},
            {"pattern": "REDACTED", "action": "drop"},
        ]
    )
    window = {"app": "Chrome", "title": "my bank account"}
    # First rule redacts "bank" → "REDACTED"; second drops "REDACTED"
    assert apply_privacy_filters(window, rules) is None


def test_custom_field():
    rules = compile_privacy_rules(
        [{"pattern": "(?i)messenger", "action": "drop", "field": "app"}]
    )
    window = {"app": "Facebook Messenger", "title": "Chat"}
    assert apply_privacy_filters(window, rules) is None


def test_custom_field_does_not_affect_title():
    rules = compile_privacy_rules(
        [{"pattern": "(?i)messenger", "action": "drop", "field": "app"}]
    )
    window = {"app": "Terminal", "title": "messenger in title"}
    # app doesn't match; rule scoped to 'app' field
    assert apply_privacy_filters(window, rules) == window


# ---------------------------------------------------------------------------
# rewrite action (alternative to redact, for partial title cleanup)
# ---------------------------------------------------------------------------


@pytest.fixture
def rewrite_rule():
    return compile_privacy_rules(
        [
            {
                "pattern": r" - Mozilla Firefox$",
                "action": "rewrite",
                "replacement": "",
                "app": "Firefox",
            }
        ]
    )


def test_compile_rewrite_rule():
    rules = compile_privacy_rules(
        [{"pattern": r"\(\d+\)\s*", "action": "rewrite", "replacement": ""}]
    )
    assert len(rules) == 1
    assert rules[0]["action"] == "rewrite"
    assert rules[0]["replacement"] == ""
    assert rules[0]["app"] is None


def _documented_example(source):
    # Load the actual examples so regex copies in tests cannot mask doc drift.
    if source == "readme":
        text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        return text.split("```toml\n", 1)[1].split("```", 1)[0]
    text = privacy_filter.__doc__.split(".. code-block:: toml\n", 1)[1]
    return dedent(text.split("Rule fields:", 1)[0])


def _documented_rules(source, start=""):
    example = _documented_example(source)
    example = example[example.index(start) :]
    return tomlkit.parse(example)["aw-watcher-window"]["privacy_filter"]


@pytest.mark.parametrize("source", ["readme", "module"])
@pytest.mark.parametrize(
    "title, expected",
    [
        ("Inbox (3) - Mozilla Firefox", "Inbox"),
        ("(3) Inbox - Mozilla Firefox", "Inbox"),
        ("(3+) Inbox (12) - Mozilla Firefox", "Inbox"),
        ("Inbox - Mozilla Firefox", "Inbox"),
        ("(3) Inbox — Mozilla Firefox", "Inbox"),  # the long dash of today's Firefox
        ("Chapter (3) notes - Mozilla Firefox", "Chapter (3) notes"),
    ],
)
def test_documented_rewrite_rules(source, title, expected):
    raw = _documented_rules(source, start="# Rewrite only Firefox titles")
    rules = compile_privacy_rules(raw)
    assert rules
    window = {"app": "Firefox", "title": title}
    assert apply_privacy_filters(window, rules) == {"app": "Firefox", "title": expected}
    other_app = {"app": "Terminal", "title": title}
    assert apply_privacy_filters(other_app, rules) == other_app
    assert window["title"] == title


# ---------------------------------------------------------------------------
# the same rule on Windows, where the app is recorded as "firefox.exe"


@pytest.mark.parametrize("rule_app", ["firefox", "firefox.exe", "Firefox.EXE"])
@pytest.mark.parametrize("event_app", ["firefox", "Firefox", "firefox.exe"])
def test_app_scope_ignores_exe(rule_app, event_app):
    rules = compile_privacy_rules([{"pattern": "Inbox", "action": "drop", "app": rule_app}])
    assert apply_privacy_filters({"app": event_app, "title": "Inbox"}, rules) is None


@pytest.mark.parametrize("event_app", ["firefox2.exe", "myfirefox.exe", "firefox.exe.bak", ".exe"])
def test_app_scope_is_still_exact(event_app):
    rules = compile_privacy_rules([{"pattern": "Inbox", "action": "drop", "app": "firefox"}])
    window = {"app": event_app, "title": "Inbox"}
    assert apply_privacy_filters(window, rules) == window


@pytest.mark.parametrize("event_app", ["Code.exe", "Code", "code"])
@pytest.mark.parametrize("source", ["readme", "module"])
def test_documented_vscode_rule_removes_the_unsaved_dot(source, event_app):
    rules = compile_privacy_rules(_documented_rules(source))
    window = {"app": event_app, "title": "\u25cf main.py - project - Visual Studio Code"}
    result = apply_privacy_filters(window, rules)
    assert result == {"app": event_app, "title": "main.py - project - Visual Studio Code"}


@pytest.mark.parametrize("source", ["readme", "module"])
def test_documented_rules_are_ascii(source):
    # The config file is read in the system's encoding on Windows (aw-core#255),
    # where a pasted dot or dash is misread or stops the watcher.
    assert _documented_example(source).isascii()


def test_compile_rewrite_requires_replacement():
    # "excluded" would delete the matched text instead of substituting it, so a
    # rewrite with no explicit replacement is rejected rather than defaulted.
    assert compile_privacy_rules([{"pattern": "x", "action": "rewrite"}]) == []


def test_compile_rewrite_rejects_invalid_replacement():
    # A dangling group reference raises inside re.sub at match time, which would
    # abort heartbeat collection; it must be rejected at compile time instead.
    assert (
        compile_privacy_rules(
            [{"pattern": "(secret)", "action": "rewrite", "replacement": r"\9"}]
        )
        == []
    )


def test_rewrite_accepts_group_backreference():
    rules = compile_privacy_rules(
        [{"pattern": r"^(.+) - Mozilla Firefox$", "action": "rewrite", "replacement": r"\1"}]
    )
    window = {"app": "Firefox", "title": "GitHub - Mozilla Firefox"}
    result = apply_privacy_filters(window, rules)
    assert result is not None
    assert result["title"] == "GitHub"


def test_rewrite_strips_leading_and_trailing_counters():
    rules = compile_privacy_rules(
        [{"pattern": r"\(\d+\+?\)\s*", "action": "rewrite", "replacement": ""}]
    )
    window = {"app": "Thunderbird", "title": "(3) Inbox - work (12)"}
    result = apply_privacy_filters(window, rules)
    assert result is not None
    # Trailing whitespace is the rule author's choice; the counters are gone.
    assert result["title"].strip() == "Inbox - work"


def test_compile_rewrite_rejects_bad_app():
    assert (
        compile_privacy_rules(
            [{"pattern": "x", "action": "rewrite", "replacement": "", "app": 3}]
        )
        == []
    )


def test_rewrite_replaces_only_the_match(rewrite_rule):
    window = {"app": "Firefox", "title": "GitHub - Mozilla Firefox"}
    result = apply_privacy_filters(window, rewrite_rule)
    assert result is not None
    assert result["title"] == "GitHub"
    assert result["app"] == "Firefox"


def test_rewrite_strips_unread_counter():
    rules = compile_privacy_rules(
        [{"pattern": r"^\(\d+\+?\)\s*", "action": "rewrite", "replacement": ""}]
    )
    window = {"app": "Thunderbird", "title": "(3) Inbox - work"}
    result = apply_privacy_filters(window, rules)
    assert result is not None
    assert result["title"] == "Inbox - work"


def test_rewrite_respects_app_scope(rewrite_rule):
    window = {"app": "Chromium", "title": "GitHub - Mozilla Firefox"}
    result = apply_privacy_filters(window, rewrite_rule)
    assert result == window


def test_rewrite_app_scope_is_case_insensitive(rewrite_rule):
    window = {"app": "firefox", "title": "Docs - Mozilla Firefox"}
    result = apply_privacy_filters(window, rewrite_rule)
    assert result is not None
    assert result["title"] == "Docs"


def test_rewrite_without_app_scope_applies_everywhere():
    rules = compile_privacy_rules(
        [{"pattern": r" - Mozilla Firefox$", "action": "rewrite", "replacement": ""}]
    )
    window = {"app": "Chromium", "title": "Docs - Mozilla Firefox"}
    result = apply_privacy_filters(window, rules)
    assert result is not None
    assert result["title"] == "Docs"


def test_rewrite_non_matching_passes_through(rewrite_rule):
    window = {"app": "Firefox", "title": "Hacker News"}
    assert apply_privacy_filters(window, rewrite_rule) == window


def test_rewrite_never_drops_or_redacts():
    rules = compile_privacy_rules(
        [{"pattern": "bank", "action": "rewrite", "replacement": "BANK"}]
    )
    window = {"app": "Chrome", "title": "bank statement"}
    result = apply_privacy_filters(window, rules)
    assert result is not None
    assert result["title"] == "BANK statement"


def test_rewrite_input_not_mutated(rewrite_rule):
    window = {"app": "Firefox", "title": "GitHub - Mozilla Firefox"}
    apply_privacy_filters(window, rewrite_rule)
    assert window["title"] == "GitHub - Mozilla Firefox"


# ---------------------------------------------------------------------------
# a title with a line break


def _apply(rule, title):
    return apply_privacy_filters({"app": "Firefox", "title": title}, compile_privacy_rules([rule]))


def test_rule_for_the_whole_title_sees_a_line_break():
    for title in ("Private a\nb", "Private a\r\nb", "Private a\u2028b", "Private a\n"):
        for pattern in (r"^Private .*$", r"^(\w+) .*$", r"^Private .*"):
            assert _apply({"pattern": pattern, "action": "drop"}, title) is None, (pattern, title)
            redacted = _apply({"pattern": pattern, "action": "redact"}, title)
            assert redacted["title"] == "excluded", (pattern, title)


def test_rewrite_whole_title_with_a_line_break():
    rule = {"pattern": r"^(\w+) .*$", "action": "rewrite", "replacement": r"\1 [rewritten]"}
    assert _apply(rule, "Private a\nb")["title"] == "Private [rewritten]"


def test_line_break_rules_keep_their_anchors():
    kept = lambda pattern, title: _apply({"pattern": pattern, "action": "drop"}, title) is not None  # noqa: E731
    assert not kept(r"^a.*\n.*z$", "a1\nz")
    assert kept(r"^bank", "foo\nbank account")  # ^ is the start of the title
    assert kept(r"^Private .*$", "not Private x\ny")
    assert kept(r"(?-s:^Private .*$)", "Private a\nb")  # (?-s:...) switches it off

