"""Exclusions must cover every field that identifies what they exclude."""

import re

import pytest

from aw_watcher_window.main import transform_window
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
