"""The dialog about the accessibility permission (macOS).

The app starts a watcher that ended with an error again and again, so a watcher
that can't run must not open the dialog, and the dialog must not keep one alive.
"""

import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

import aw_watcher_window.main as main_module


@pytest.fixture
def asked(monkeypatch):
    asked = mock.Mock()
    monkeypatch.setattr(main_module, "background_ensure_permissions", asked)
    monkeypatch.setattr(main_module, "SWIFT_HELPER_SETTLED", 1)
    return asked


def helper(code):
    return subprocess.Popen([sys.executable, "-c", code])


def test_helper_that_ends_at_once_opens_no_dialog(asked):
    assert main_module.wait_for_swift_helper(helper("raise SystemExit(1)")) == 1
    asked.assert_not_called()


def test_helper_that_keeps_running_opens_the_dialog_once(asked):
    process = helper("import time; time.sleep(60)")
    asked.side_effect = process.kill

    assert main_module.wait_for_swift_helper(process) != 0
    asked.assert_called_once_with()


@pytest.mark.parametrize("broken", ["exclude_titles", "exclude_apps"])
def test_broken_pattern_opens_no_dialog_without_the_helper(asked, monkeypatch, broken):
    args = SimpleNamespace(
        testing=True,
        verbose=False,
        host=None,
        port=None,
        poll_time=1.0,
        strategy="jxa",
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
    monkeypatch.setattr(main_module.sys, "platform", "darwin")
    monkeypatch.setattr(main_module, "setup_logging", lambda **kwargs: None)
    monkeypatch.setattr(main_module, "parse_args", lambda: args)
    monkeypatch.setattr(main_module, "ActivityWatchClient", lambda *a, **kw: client)
    monkeypatch.setattr(main_module, "heartbeat_loop", lambda *a, **kw: 0)

    main_module.main()
    asked.assert_called_once_with()

    asked.reset_mock()
    setattr(args, broken, ["(bank"])
    with pytest.raises(SystemExit):
        main_module.main()
    asked.assert_not_called()


def test_open_dialog_does_not_keep_the_watcher_alive():
    code = (
        "import functools, sys, time\n"
        "import aw_watcher_window.macos_permissions as permissions\n"
        "if __name__ == '__main__':\n"
        "    permissions.ensure_permissions = functools.partial(time.sleep, 30)\n"
        "    permissions.background_ensure_permissions()\n"
        "    sys.exit(7)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], timeout=15)
    assert done.returncode == 7
