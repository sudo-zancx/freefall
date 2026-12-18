"""Snapshot / restore logic of evals.helpers against a fake macos module: no real app is touched."""
import os

import pytest

from evals import helpers, macos


class FakeDesk:
    def __init__(self):
        self.apps = {}  # app -> list of window dicts {"title", "urls", "closable"}
        self.quit_calls = []
        self.unquittable = set()

    def install(self, mp):
        mp.setattr(macos, "running", lambda app: app in self.apps)
        mp.setattr(macos, "windows", lambda app: list(self.apps.get(app, [])))
        mp.setattr(macos, "window_title", lambda w: w["title"])
        mp.setattr(macos, "window_titles", lambda app: [w["title"] for w in self.apps.get(app, [])])
        mp.setattr(macos, "window_urls", lambda w: w.get("urls", []))
        mp.setattr(macos, "close_window", self.close)
        mp.setattr(macos, "quit_app", self.quit)
        mp.setattr(helpers.time, "sleep", lambda s: None)

    def close(self, w):
        if not w.get("closable", True):
            return False
        for wins in self.apps.values():
            if w in wins:
                wins.remove(w)
        return True

    def quit(self, app, wait_s=5.0):
        self.quit_calls.append(app)
        if app in self.unquittable:
            return False
        self.apps.pop(app, None)
        return True


@pytest.fixture
def desk(monkeypatch, eval_root):
    d = FakeDesk()
    d.install(monkeypatch)
    return d


def test_quit_only_data_free_apps(desk, capsys):
    desk.apps["Calculator"] = [{"title": "Calculator"}]
    helpers.main(["quit", "Calculator"])
    assert desk.quit_calls == ["Calculator"]
    with pytest.raises(SystemExit):
        helpers.main(["quit", "TextEdit"])


def test_restore_quits_app_the_task_started(desk):
    helpers.main(["app-snapshot", "TextEdit"])
    desk.apps["TextEdit"] = [{"title": "todo.txt"}]
    helpers.main(["app-restore", "TextEdit"])
    assert desk.quit_calls == ["TextEdit"] and "TextEdit" not in desk.apps


def test_restore_closes_only_new_windows(desk, capsys):
    mine = {"title": "Budget.rtf"}
    desk.apps["TextEdit"] = [mine]
    helpers.main(["app-snapshot", "TextEdit"])
    desk.apps["TextEdit"] += [{"title": "todo.txt"}, {"title": "story.txt — Edited", "closable": False}]
    helpers.main(["app-restore", "TextEdit"])
    assert desk.apps["TextEdit"][0] is mine
    assert [w["title"] for w in desk.apps["TextEdit"]] == ["Budget.rtf", "story.txt — Edited"]
    assert desk.quit_calls == []
    assert "LEFT_OPEN: TextEdit: window 'story.txt — Edited' did not close" in capsys.readouterr().out


def test_unquittable_is_recorded(desk, capsys):
    helpers.main(["app-snapshot", "Preview"])
    desk.apps["Preview"] = [{"title": "wide.png"}]
    desk.unquittable.add("Preview")
    helpers.main(["app-restore", "Preview"])
    assert "LEFT_OPEN: Preview: did not quit" in capsys.readouterr().out


def test_safari_restore_closes_only_new_eval_windows(desk, monkeypatch):
    user = {"title": "Bank", "urls": ["https://bank.example.org/"]}
    desk.apps["Safari"] = [user]
    calls = []
    monkeypatch.setattr(helpers.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or type("P", (), {"returncode": 0, "stderr": ""})())
    helpers.main(["safari-open", "about:blank"])
    assert calls == [["open", "-a", "Safari", "about:blank"]]
    desk.apps["Safari"] += [{"title": "Example Domain", "urls": ["https://example.com/"]},
                            {"title": "Other", "urls": ["https://news.example.net/"]}]
    helpers.main(["safari-restore"])
    assert [w["title"] for w in desk.apps["Safari"]] == ["Bank", "Other"]


def test_finder_close_ours(desk, eval_root):
    folder = f"{eval_root}/t1"
    os.makedirs(f"{folder}/projects")
    desk.apps["Finder"] = [{"title": "projects"}]  # the user's own window with the same name stays
    helpers.main(["finder-snapshot"])
    desk.apps["Finder"] += [{"title": "projects"}, {"title": "t1"}, {"title": "Applications"}]
    helpers.main(["finder-close-ours", folder])
    # Titles are the only identity: the pre-existing title is kept, new eval folders close.
    assert sorted(w["title"] for w in desk.apps["Finder"]) == ["Applications", "projects", "projects"]
    with pytest.raises(SystemExit):
        helpers.main(["finder-close-ours", "/var/tmp"])


def test_restore_without_snapshot_closes_nothing(desk, capsys):
    desk.apps["Preview"] = [{"title": "x.png"}]
    helpers.main(["app-restore", "Preview"])
    assert desk.apps["Preview"] and "no snapshot" in capsys.readouterr().out
