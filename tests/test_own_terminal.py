"""Freefall may use terminal windows it opened itself, and no others (offline: windows and answers are given)."""
import asyncio
from types import SimpleNamespace

import pytest

from freefall.act import shell
from freefall.commands import parse_line
from freefall.elements import ElementTable
from freefall.safety.gate import SafetyGate
from freefall.safety.guard import SafetyGuard

LATE = ElementTable("t", 0, 1000, 1000, {}, late=True)


def run(lines, answer="look yes", refuses="", window="Terminal, me"):
    """The verdict of each line, and what the model was asked."""
    asked = []

    async def ask(messages, timeout):
        asked.append(messages[-1]["content"])
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def go():
        guard = SafetyGuard(ask)
        guard.task, guard.window = "how much space is left", window
        guard.shells = SimpleNamespace(front=7, refuses=lambda: refuses)
        gate = SafetyGate(guard, confirm=guard.confirm, live=True)
        return [(await gate.check(parse_line(x, width=1000, height=1000, elements=LATE), None, "")).action for x in lines]

    return asyncio.run(go()), asked
















@pytest.fixture
def mac(monkeypatch):
    """Terminal with one window of the user's; `open` adds another."""
    m = SimpleNamespace(windows=[1], ttys={"ttys001": ["login", "-zsh", "ssh"]}, active=50, says="me % ", elsewhere=[], adds=[(2, "ttys002")])

    def opened(*_a, **_k):
        for w, t in m.adds:
            m.windows.insert(0, w)
            m.ttys[t] = ["login", "-zsh"]
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(shell, "terminal_pid", lambda: 50)
    monkeypatch.setattr(shell, "windows", lambda _pid, hidden=False: list(m.windows) + (m.elsewhere if hidden else []))
    monkeypatch.setattr(shell, "ttys", lambda _pid: dict(m.ttys))
    monkeypatch.setattr(shell.subprocess, "run", opened)
    monkeypatch.setattr(shell.time, "sleep", lambda _s: None)
    monkeypatch.setattr(shell.OwnShells, "_read", lambda _self, _pid: m.says)
    monkeypatch.setattr("freefall.capture.focus.active_pid", lambda: m.active)
    return m


def test_only_the_window_he_opened_is_his(mac):
    own = shell.OwnShells()
    assert "user's" in own.refuses()
    assert own.open_new() is None and own.refuses() == "" and own.front == 2
    mac.windows = [1, 2]
    assert "user's" in own.refuses()
    mac.windows, mac.active = [2, 1], 99
    assert "not in front" in own.refuses()


def test_his_window_is_shut_while_it_is_on_a_server(mac):
    own = shell.OwnShells()
    own.open_new()
    for away in ("ssh", "sudo", "mosh-client"):
        mac.ttys["ttys002"] = ["login", "-zsh", away]
        assert away in own.refuses()
    mac.ttys["ttys002"] = ["login", "-zsh", "python3.12"]
    assert own.refuses() == ""


def test_two_new_windows_at_once_are_not_trusted(mac, monkeypatch):
    mac.adds = [(2, "ttys002"), (3, "ttys003")]
    clock = iter(range(1000))
    monkeypatch.setattr(shell.time, "monotonic", lambda: next(clock))
    own = shell.OwnShells()
    assert "not certain" in own.open_new() and "user's" in own.refuses()


def test_a_window_that_comes_back_from_another_desktop_is_not_the_new_one(mac):
    mac.elsewhere, mac.adds = [9], [(9, "ttys001"), (2, "ttys002")]
    own = shell.OwnShells()
    assert own.open_new() is None and own.refuses() == "" and own.front == 2


def test_a_password_question_is_the_users(mac):
    own = shell.OwnShells()
    own.open_new()
    for mac.says in ("git push\nPassword for 'https://me@github.com': ", "Enter passphrase for key 'x': ", "API key: "):
        assert "user's to type" in own.refuses() and own.output() == ""


def test_he_reads_the_end_of_his_own_window_and_of_no_other(mac):
    own = shell.OwnShells()
    mac.says = "the user's work"
    assert own.output() == ""
    own.open_new()
    mac.says = "\n".join(f"line {i}" for i in range(2000)) + "\n5 passed"
    assert own.output().endswith("5 passed") and len(own.output()) < 4100
    mac.windows = [1, 2]
    assert own.output() == ""


