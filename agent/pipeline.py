"""Fetch a failed run from GitHub and turn it into a FailureReport."""
import json
from pathlib import Path

from agent.triage import FailureReport, build_report

# CI stops at the first failing step, in this order: lint, types, tests.
EXPECTED_BY_CHECK = {
    "ruff": "lint_error",
    "mypy": "type_error",
    "mypy+pytest": "type_error",
    "pytest": "test_failure",
    "pip install": "infra",
}


def triage_run(ci, run_id: int, out_dir: str = "runs") -> FailureReport:
    run = ci.get_run(run_id)
    jobs = ci.get_jobs(run_id)
    failed = [j for j in jobs if j.get("conclusion") == "failure"]
    if not failed:
        raise RuntimeError(f"run {run_id} has no failed job (conclusion={run.get('conclusion')})")
    job = failed[0]
    step = next((s for s in job.get("steps", []) if s.get("conclusion") == "failure"), {})
    raw_log = ci.get_job_log(job["id"])

    meta = {
        "run_id": run_id,
        "repo": ci.repo,
        "branch": run.get("head_branch", ""),
        "head_sha": run.get("head_sha", ""),
        "workflow": run.get("name", ""),
        "job": job.get("name", ""),
        "failing_step": step.get("name", ""),
        "html_url": run.get("html_url", ""),
    }
    report = build_report(meta, raw_log)

    out = Path(out_dir) / str(run_id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "job.log").write_text(raw_log, encoding="utf-8")
    report.save(out_dir)
    return report


def latest_bug_runs(ci) -> dict[str, dict]:
    """Latest failed run for each bug/* branch."""
    latest: dict[str, dict] = {}
    for run in ci.list_failed_runs(limit=100):  # newest first
        branch = run.get("head_branch", "")
        if branch.startswith("bug/") and branch not in latest:
            latest[branch] = run
    return latest


def run_batch(ci, manifest_path: str, out_dir: str = "runs") -> list[tuple]:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    latest = latest_bug_runs(ci)

    rows = []
    for entry in manifest:
        expected = EXPECTED_BY_CHECK.get(entry["failing_check"], "unknown")
        if entry["category"] == "flaky":
            expected = "test_failure"  # flaky is only confirmed later, by rerunning (Phase 2)
        run = latest.get(entry["branch"])
        if run is None:
            rows.append((entry["id"], entry["branch"], expected, "no failed run", False))
            continue
        report = triage_run(ci, run["id"], out_dir)
        rows.append((entry["id"], entry["branch"], expected, report.category,
                     report.category == expected))
    return rows
