"""An app opened without the model counts as open only once it is in front."""
import asyncio
import sys
import types

from freefall import cli


def fake_appkit(monkeypatch, names):
    seq = iter(names)
    last = {"n": None}

    class App:
        def __init__(self, n):
            self.n = n

        def localizedName(self):
            return self.n

    class WS:
        def frontmostApplication(self):
            last["n"] = next(seq, last["n"])
            return App(last["n"])

    mod = types.SimpleNamespace(NSWorkspace=types.SimpleNamespace(sharedWorkspace=lambda: WS()))
    monkeypatch.setitem(sys.modules, "AppKit", mod)


def test_an_app_that_comes_to_the_front_late_is_waited_for(monkeypatch):
    fake_appkit(monkeypatch, ["Calculator", "Calculator", "TextEdit"])
    assert asyncio.run(cli._in_front("TextEdit", wait_s=2))


def test_an_app_that_never_comes_to_the_front_is_not_reported_open(monkeypatch):
    fake_appkit(monkeypatch, ["Calculator"])
    assert not asyncio.run(cli._in_front("System Settings", wait_s=0.3))


def test_a_folder_counts_once_opened(monkeypatch):
    fake_appkit(monkeypatch, ["Calculator"])
    assert asyncio.run(cli._in_front("~/Downloads", wait_s=0.1))
