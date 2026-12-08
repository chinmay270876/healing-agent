import json
import tempfile
from pathlib import Path

from sandbox.docker_sandbox import EnvBuildError, RunResult
from sandbox.reproduce import decide, expected_verdicts, reproduce


class FakeSandbox:
    def __init__(self, codes, env_error=False):
        self.codes, self.env_error, self.calls = list(codes), env_error, 0

    def ensure_image(self, workspace):
        if self.env_error:
            raise EnvBuildError("pip failed")
        return "healing-env:test"

    def run(self, image, workspace, command, timeout=180):
        code = self.codes[self.calls % len(self.codes)]
        self.calls += 1
        return RunResult(code, f"output {code}", 0.1)


class FakeCheckout:
    def __init__(self):
        self.calls = []

    def __call__(self, repo, sha, dest, token=""):
        self.calls.append((repo, sha))
        Path(dest).mkdir(parents=True, exist_ok=True)


def make_report(category="test_failure", fixable=True, command="pytest -q"):
    return {"run_id": 7, "repo": "o/r", "branch": "bug/x", "head_sha": "abc", "command": command,
            "category": category, "fixable": fixable, "reason": "not a code bug"}


def test_decide():
    assert decide([1, 1, 1]) == "reproduced"
    assert decide([0, 0]) == "not_reproducible"
    assert decide([1, 0, 1]) == "flaky"
    assert decide([1]) == "reproduced"


def test_deterministic_test_failure_is_reproduced_after_five_runs():
    box = FakeSandbox([1])
    with tempfile.TemporaryDirectory() as out:
        result = reproduce(make_report(), box, out, checkout=FakeCheckout())
    assert result["verdict"] == "reproduced"
    assert result["escalate"] is False
    assert len(result["attempts"]) == 5
    assert result["failure_output"] == "output 1"


def test_mixed_results_stop_early_and_are_flaky():
    box = FakeSandbox([1, 0, 1, 1, 1])
    with tempfile.TemporaryDirectory() as out:
        result = reproduce(make_report(), box, out, checkout=FakeCheckout())
    assert result["verdict"] == "flaky"
    assert result["escalate"] is True
    assert len(result["attempts"]) == 2


def test_check_that_passes_in_sandbox_is_not_reproducible():
    box = FakeSandbox([0])
    with tempfile.TemporaryDirectory() as out:
        result = reproduce(make_report(), box, out, checkout=FakeCheckout())
    assert result["verdict"] == "not_reproducible"
    assert result["escalate"] is True


def test_lint_failure_runs_once():
    box = FakeSandbox([1])
    with tempfile.TemporaryDirectory() as out:
        result = reproduce(make_report("lint_error", command="ruff check ."), box, out,
                           checkout=FakeCheckout())
    assert result["verdict"] == "reproduced"
    assert len(result["attempts"]) == 1


def test_environment_build_failure_is_reported():
    box = FakeSandbox([1], env_error=True)
    with tempfile.TemporaryDirectory() as out:
        result = reproduce(make_report(), box, out, checkout=FakeCheckout())
    assert result["verdict"] == "env_failure"
    assert result["escalate"] is True
    assert "pip failed" in result["failure_output"]


def test_unfixable_failure_is_skipped_without_checkout():
    checkout = FakeCheckout()
    with tempfile.TemporaryDirectory() as out:
        result = reproduce(make_report("infra", fixable=False), FakeSandbox([1]), out,
                           checkout=checkout)
    assert result["verdict"] == "skipped"
    assert checkout.calls == []
    assert result["reason"] == "not a code bug"


def test_result_is_saved_and_checks_out_the_failing_commit():
    checkout = FakeCheckout()
    with tempfile.TemporaryDirectory() as out:
        reproduce(make_report(), FakeSandbox([1]), out, checkout=checkout)
        saved = json.loads((Path(out) / "7" / "repro.json").read_text(encoding="utf-8"))
    assert checkout.calls == [("o/r", "abc")]
    assert saved["verdict"] == "reproduced"


def test_expected_verdicts_follow_the_manifest():
    assert expected_verdicts({"category": "test_failure", "fixable": True}) == {"reproduced"}
    assert expected_verdicts({"category": "flaky", "fixable": False}) == {
        "flaky", "not_reproducible"}
    assert expected_verdicts({"category": "infra", "fixable": False}) == {"skipped"}
