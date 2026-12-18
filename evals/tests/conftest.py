import os
import tempfile

import pytest

from evals import tasks as _tasks


@pytest.fixture
def eval_root(monkeypatch):
    """A private eval root under the system temp folder, so tests never touch /tmp/ffeval."""
    root = os.path.realpath(tempfile.mkdtemp(prefix="ffeval-test-"))
    monkeypatch.setattr(_tasks, "EVAL_ROOT", root)
    monkeypatch.setenv("FFEVAL_ROOT", root)
    yield root
    import shutil
    shutil.rmtree(root, ignore_errors=True)


def no_shell(cmd, timeout=15.0):
    """Stub for Ctx.sh: every external read fails, as on a machine where nothing happened."""
    return 1, ""


class NoMac:
    """Stub for Ctx.mac: nothing runs, nothing is in front, no windows."""

    @staticmethod
    def running(app):
        return False

    @staticmethod
    def frontmost():
        return ""

    @staticmethod
    def window_titles(app):
        return []

    @staticmethod
    def window_text(app):
        return ""

    @staticmethod
    def safari_urls():
        return []
