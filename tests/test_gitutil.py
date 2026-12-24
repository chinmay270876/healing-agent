import subprocess
from types import SimpleNamespace
from unittest import mock

from agent.gitutil import run_git


def ok(stdout="done"):
    return SimpleNamespace(returncode=0, stdout=stdout, stderr="")


def test_transient_permission_errors_are_retried():
    calls = [PermissionError("denied"), PermissionError("denied"), ok("fine")]

    def fake(*a, **k):
        item = calls.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    with mock.patch.object(subprocess, "run", side_effect=fake), \
            mock.patch("agent.gitutil.time.sleep"):
        assert run_git(".", "status") == "fine"
    assert calls == []


def test_gives_up_after_the_retries_with_a_clear_error():
    with mock.patch.object(subprocess, "run", side_effect=PermissionError("denied")), \
            mock.patch("agent.gitutil.time.sleep"):
        try:
            run_git(".", "status", retries=2)
        except RuntimeError as exc:
            assert "could not start after 2 tries" in str(exc)
            return
    raise AssertionError("expected RuntimeError")
