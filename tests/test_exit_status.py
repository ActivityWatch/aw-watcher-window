"""The exit status tells aw-qt whether to start the watcher again.

aw-qt restarts a module that exits with an error. Status 0 means that the module
stopped on purpose, so it stays off, and recording ends without a word.
"""

import errno
from types import SimpleNamespace
from unittest import mock

import pytest

import aw_watcher_window.main as main_module


@pytest.fixture
def run_main(monkeypatch):
    args = SimpleNamespace(
        testing=True,
        verbose=False,
        host=None,
        port=None,
        poll_time=1.0,
        strategy="xlib",
        exclude_title=False,
        exclude_titles=[],
        exclude_apps=[],
        research_enabled=False,
        research_category_map={},
        research_app_category_map={},
        privacy_filter_rules=[],
    )
    client = mock.MagicMock()
    client.__exit__.return_value = False
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(main_module.sys, "platform", "linux")
    monkeypatch.setattr(main_module, "_warn_wayland_once", lambda: None)
    monkeypatch.setattr(main_module, "setup_logging", lambda **kwargs: None)
    monkeypatch.setattr(main_module, "parse_args", lambda: args)
    monkeypatch.setattr(main_module, "ActivityWatchClient", lambda *a, **kw: client)
    monkeypatch.setattr(main_module, "sleep", lambda seconds: None)
    monkeypatch.setattr(main_module.os, "getppid", lambda: 999)
    return main_module.main


@pytest.mark.parametrize(
    "error",
    [
        OSError(errno.EIO, "Input/output error"),
        main_module.FatalError("X server closed"),
    ],
)
def test_error_that_ends_the_watcher_is_reported_as_failure(
    run_main, monkeypatch, error
):
    monkeypatch.setattr(
        main_module, "get_current_window", mock.Mock(side_effect=error)
    )

    with pytest.raises(SystemExit) as exit_info:
        run_main()

    assert exit_info.value.code == 1


def test_failure_to_log_an_error_is_reported_as_failure(run_main, monkeypatch):
    """Logging an ordinary error fails when the output has been closed."""
    monkeypatch.setattr(
        main_module, "get_current_window", mock.Mock(side_effect=RuntimeError("x"))
    )
    log = mock.Mock(side_effect=OSError(errno.EIO, "Input/output error"))
    monkeypatch.setattr(main_module.logger, "exception", log)

    with pytest.raises(SystemExit) as exit_info:
        run_main()

    log.assert_called_once()
    assert exit_info.value.code == 1


def test_stopping_with_the_parent_process_is_not_a_failure(run_main, monkeypatch):
    monkeypatch.setattr(main_module.os, "getppid", lambda: 1)

    run_main()
