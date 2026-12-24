import subprocess
import tempfile
from pathlib import Path

from agent.fixer import attempt_fix, diff_size, get_diff, reset_workspace
from sandbox.docker_sandbox import RunResult
from tests.test_loop import Response, ScriptedClient, use


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(root: Path) -> Path:
    ws = root / "workspace"
    (ws / "src" / "shop").mkdir(parents=True)
    (ws / "src" / "shop" / "cart.py").write_text(
        "def count(items):\n    return len(items) - 1\n", encoding="utf-8")
    git(ws, "init", "-q")
    git(ws, "config", "user.email", "t@t")
    git(ws, "config", "user.name", "t")
    git(ws, "add", ".")
    git(ws, "commit", "-qm", "base")
    return ws


class FileSandbox:
    """Every check passes only when the bug is gone from the file."""

    def __init__(self):
        self.runs = 0

    def run(self, image, workspace, command, timeout=180):
        self.runs += 1
        text = (Path(workspace) / "src" / "shop" / "cart.py").read_text(encoding="utf-8")
        ok = "- 1" not in text
        return RunResult(0 if ok else 1, "ok" if ok else "assert 2 == 3", 0.1)


REPORT = {"run_id": 5, "branch": "bug/01", "head_sha": "abc", "command": "pytest -q",
          "category": "test_failure", "summary": "1 test(s) failed", "findings": [],
          "log_excerpt": "assert 2 == 3"}
REPRO = {"image": "img", "attempts": [{"exit_code": 1}]}

GOOD_EDIT = use("e", "edit_file", path="src/shop/cart.py",
                old_str="return len(items) - 1", new_str="return len(items)")
BAD_EDIT = use("e", "edit_file", path="src/shop/cart.py",
               old_str="return len(items) - 1", new_str="return len(items) - 1  # still wrong")
FINISH = use("f", "finish", status="fixed", summary="done")


def run_fix(responses, max_attempts=3):
    with tempfile.TemporaryDirectory() as d:
        ws = make_repo(Path(d))
        client = ScriptedClient(responses)
        result = attempt_fix(REPORT, REPRO, ws, FileSandbox(), client, "m", d,
                             max_attempts=max_attempts)
        files = sorted(f.name for f in (Path(d) / "5" / "fix").glob("*"))
        return result, client, ws, files


def test_fix_on_first_attempt_is_verified_and_saved():
    result, _, _, files = run_fix([Response([GOOD_EDIT]), Response([FINISH])])
    assert result["success"] is True
    assert result["escalate"] is False
    assert len(result["attempts"]) == 1
    assert result["attempts"][0]["verified"] is True
    assert "-    return len(items) - 1" in result["diff"]
    assert result["diff_lines"] == 2
    assert "fix.diff" in files
    assert "fix_result.json" in files
    assert "attempt_1.jsonl" in files


def test_failed_verification_triggers_a_clean_retry_with_feedback():
    result, client, ws, _ = run_fix([
        Response([BAD_EDIT]), Response([FINISH]),          # attempt 1: wrong fix
        Response([GOOD_EDIT]), Response([FINISH]),         # attempt 2: right fix
    ])
    assert result["success"] is True
    assert len(result["attempts"]) == 2
    assert result["attempts"][0]["verified"] is False
    second_task = client.calls[2]["messages"][0]["content"]
    assert "attempt 2" in second_task and "still wrong" in second_task
    assert "# still wrong" not in result["diff"]


def test_three_failed_attempts_escalate():
    responses = []
    for _ in range(3):
        responses += [Response([BAD_EDIT]), Response([FINISH])]
    result, _, _, _ = run_fix(responses)
    assert result["success"] is False
    assert result["escalate"] is True
    assert len(result["attempts"]) == 3
    assert "no verified fix after 3 attempts" in result["reason"]


def test_agent_giving_up_stops_without_retrying():
    giveup = use("f", "finish", status="cannot_fix", summary="needs a test change")
    result, _, _, _ = run_fix([Response([giveup])])
    assert result["success"] is False
    assert len(result["attempts"]) == 1
    assert "needs a test change" in result["reason"]


def test_api_error_stops_immediately():
    result, _, _, _ = run_fix([])
    assert result["success"] is False
    assert len(result["attempts"]) == 1
    assert result["reason"].startswith("API error")


def test_agent_that_changes_nothing_cannot_succeed():
    result, _, _, _ = run_fix([Response([FINISH])] * 3)
    assert result["success"] is False


def test_reset_workspace_discards_edits_and_new_files():
    with tempfile.TemporaryDirectory() as d:
        ws = make_repo(Path(d))
        (ws / "src" / "shop" / "cart.py").write_text("changed\n", encoding="utf-8")
        (ws / "junk.txt").write_text("x", encoding="utf-8")
        assert get_diff(ws)
        reset_workspace(ws)
        assert get_diff(ws) == ""
        assert not (ws / "junk.txt").exists()


def test_diff_size_counts_changed_lines_only():
    diff = "--- a/f\n+++ b/f\n@@ -1 +1 @@\n-old\n+new\n context\n"
    assert diff_size(diff) == 2
