from unittest.mock import Mock

import pytest

from teamweb_booker import entrypoint


@pytest.mark.parametrize("status", [0, 1, 2])
def test_interactive_exit_waits_for_key_and_preserves_status(monkeypatch, status):
    monkeypatch.setattr(entrypoint.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(entrypoint, "main", lambda argv: status)
    pause = Mock()
    monkeypatch.setattr(entrypoint, "wait_for_exit", pause)
    assert entrypoint.run([]) == status
    pause.assert_called_once_with()


@pytest.mark.parametrize("argv, terminal", [(["book"], True), (["setup"], True), ([], False)])
def test_commands_and_redirected_input_never_pause(monkeypatch, argv, terminal):
    monkeypatch.setattr(entrypoint.sys.stdin, "isatty", lambda: terminal)
    monkeypatch.setattr(entrypoint, "main", lambda argv: 1)
    pause = Mock()
    monkeypatch.setattr(entrypoint, "wait_for_exit", pause)
    assert entrypoint.run(argv) == 1
    pause.assert_not_called()


def test_unexpected_interactive_error_is_printed_before_pause(monkeypatch):
    events = []
    monkeypatch.setattr(entrypoint.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(entrypoint, "main", Mock(side_effect=ValueError("oops")))
    monkeypatch.setattr(entrypoint.traceback, "print_exc", lambda: events.append("error"))
    monkeypatch.setattr(entrypoint, "wait_for_exit", lambda: events.append("pause"))
    assert entrypoint.run([]) == 1
    assert events == ["error", "pause"]


def test_windows_exit_reads_one_key_without_enter(monkeypatch):
    console = Mock()
    console.kbhit.return_value = False
    monkeypatch.setitem(entrypoint.sys.modules, "msvcrt", console)
    monkeypatch.setattr(entrypoint.sys, "platform", "win32")
    entrypoint.wait_for_exit()
    console.getwch.assert_called_once_with()
