import json
import tempfile
from pathlib import Path

from agent.pipeline import run_batch, triage_run

FIX = Path(__file__).parent / "fixtures"

LOGS = {
    "bug/03-none-handling": "mypy_error",
    "bug/07-unused-import": "ruff_lint",
    "bug/01-off-by-one": "pytest_fail",
    "bug/10-infra-failure": "pip_nodist",
}
STEPS = {
    "mypy_error": "Types",
    "ruff_lint": "Lint",
    "pytest_fail": "Tests",
    "pip_nodist": "Run pip install -r requirements.txt",
}


class FakeCI:
    repo = "o/r"

    def __init__(self):
        self.runs = {}
        for i, (branch, fixture) in enumerate(LOGS.items(), start=100):
            self.runs[i] = (branch, fixture)

    def get_run(self, run_id):
        branch, _ = self.runs[run_id]
        return {"head_branch": branch, "head_sha": "abc", "name": "CI",
                "html_url": f"https://example/{run_id}", "conclusion": "failure"}

    def get_jobs(self, run_id):
        _, fixture = self.runs[run_id]
        return [{"id": run_id * 10, "name": "checks", "conclusion": "failure",
                 "steps": [{"name": "Checkout", "conclusion": "success"},
                           {"name": STEPS[fixture], "conclusion": "failure"}]}]

    def get_job_log(self, job_id):
        _, fixture = self.runs[job_id // 10]
        return (FIX / f"{fixture}.log").read_text(encoding="utf-8")

    def list_failed_runs(self, limit=100):
        return [{"id": i, "head_branch": b} for i, (b, _) in self.runs.items()]


def test_triage_run_builds_report_and_saves_files():
    with tempfile.TemporaryDirectory() as out:
        report = triage_run(FakeCI(), 101, out)
        assert report.category == "lint_error"
        assert report.branch == "bug/07-unused-import"
        assert report.failing_step == "Lint"
        assert (Path(out) / "101" / "report.json").exists()
        assert (Path(out) / "101" / "job.log").exists()


def test_run_batch_compares_against_manifest():
    manifest = [
        {"id": "01", "branch": "bug/01-off-by-one", "category": "test_failure",
         "failing_check": "pytest"},
        {"id": "03", "branch": "bug/03-none-handling", "category": "test_failure",
         "failing_check": "mypy+pytest"},
        {"id": "07", "branch": "bug/07-unused-import", "category": "lint_error",
         "failing_check": "ruff"},
        {"id": "09", "branch": "bug/09-flaky-test", "category": "flaky",
         "failing_check": "pytest"},
        {"id": "10", "branch": "bug/10-infra-failure", "category": "infra",
         "failing_check": "pip install"},
    ]
    with tempfile.TemporaryDirectory() as out:
        path = Path(out) / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        rows = {r[0]: r for r in run_batch(FakeCI(), str(path), out)}
    assert rows["01"][4] is True
    assert rows["03"][3] == "type_error" and rows["03"][4] is True
    assert rows["07"][4] is True
    assert rows["10"][3] == "infra" and rows["10"][4] is True
    assert rows["09"][3] == "no failed run" and rows["09"][4] is False
