"""Freefall never types into its own panel: it takes the keyboard back first, or leaves it to the user typing there."""
import sys
import types

from freefall.capture import focus


def fake_ax(monkeypatch, after):
    calls = []
    ax = types.SimpleNamespace(
        AXUIElementCreateApplication=lambda pid: pid,
        AXUIElementSetAttributeValue=lambda el, name, value: calls.append((el, name, value)) or after.__setitem__(0, el),
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", ax)
    monkeypatch.setitem(sys.modules, "AppKit", types.SimpleNamespace())
    monkeypatch.setitem(sys.modules, "Quartz", types.SimpleNamespace())
    return calls


def test_the_keyboard_is_taken_back_from_freefalls_panel(monkeypatch):
    now = [4242]
    monkeypatch.setattr(focus, "OWN", {4242})
    monkeypatch.setattr(focus, "active_pid", lambda: now[0])
    calls = fake_ax(monkeypatch, now)
    assert focus.keyboard_to(77) is True
    assert calls == [(77, "AXFrontmost", True)]


def test_it_says_so_when_the_panel_will_not_let_go(monkeypatch):
    monkeypatch.setattr(focus, "OWN", {4242})
    monkeypatch.setattr(focus, "active_pid", lambda: 4242)
    fake_ax(monkeypatch, [0])
    sys.modules["ApplicationServices"].AXUIElementSetAttributeValue = lambda *a: None
    assert focus.keyboard_to(77) is False


def test_what_the_user_types_to_freefall_is_left_alone(monkeypatch):
    monkeypatch.setattr(focus, "OWN", {4242})
    monkeypatch.setattr(focus, "active_pid", lambda: 4242)
    calls = fake_ax(monkeypatch, [0])
    focus.COMPOSING.set()
    try:
        assert focus.keyboard_to(77) is False and not calls
    finally:
        focus.COMPOSING.clear()


def test_the_panel_reports_its_box(monkeypatch):
    from freefall.overlay import Overlay

    lines = iter(["compose on\n"])
    o = Overlay(argv=["/usr/bin/true"])
    o._proc = types.SimpleNamespace(stdout=lines, poll=lambda: None)
    o.on_gone = lambda: None
    seen = []
    o.on_call = lambda on: seen.append(focus.COMPOSING.is_set())
    o._proc.stdout = iter(["compose on\n", "call on\n"])
    o._listen()
    assert seen == [True] and not focus.COMPOSING.is_set()  # cleared once the panel has gone
