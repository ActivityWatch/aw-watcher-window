"""A spinner in the title must not make every frame an event of its own."""

import re

import pytest

from aw_watcher_window.main import transform_window, try_compile_regex
from aw_watcher_window.title_spinner import without_spinner

# Frames Codex turns in the terminal title, ten a second
FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def window(title):
    return {"app": "Terminal", "title": title}


def test_every_frame_is_the_same_window():
    seen = {
        tuple(transform_window(window(f"{frame} codex - bob")).items())
        for frame in FRAMES
    }
    assert seen == {(("app", "Terminal"), ("title", "codex - bob"))}


@pytest.mark.parametrize(
    "title, expected",
    [
        ("⠋ codex", "codex"),
        ("codex ⠋", "codex"),
        ("codex ⠋ working", "codex working"),
        ("⠋codex", "codex"),
        ("⣾ ⣽ codex", "codex"),
        ("⠋", ""),
    ],
)
def test_spinner_is_removed(title, expected):
    assert without_spinner(title) == expected


@pytest.mark.parametrize(
    "title", ["", "codex", "a  b", " padded ", "✳ Claude Code", "日本語 ⟨x⟩"]
)
def test_other_titles_are_left_alone(title):
    assert without_spinner(title) == title


def test_no_title_is_left_alone():
    assert without_spinner(None) is None
    assert transform_window({"app": "Terminal"}) == {"app": "Terminal"}


def test_exclusion_still_sees_the_title_as_it_was():
    result = transform_window(
        window("⠋ bank - codex"), exclude_titles=[try_compile_regex("bank")]
    )
    assert result["title"] == "excluded"


def test_exclusion_of_the_spinner_itself_still_matches():
    result = transform_window(window("⠋ codex"), exclude_titles=[re.compile("⠋")])
    assert result["title"] == "excluded"
