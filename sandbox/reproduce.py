"""Reproduce a triaged failure in the sandbox and decide: real, flaky, or not reproducible."""
import json
from pathlib import Path

from sandbox.docker_sandbox import EnvBuildError
from sandbox.workspace import checkout_repo

REPEATS = {"test_failure": 5}  # tests are rerun to expose flakiness
DEFAULT_REPEATS = 1            # lint and type checks are deterministic

REASONS = {
    "reproduced": "",
    "flaky": "result changed between identical runs; the failure is unstable",
    "not_reproducible": "the check passed in the sandbox; likely flaky or environment-specific",
    "env_failure": "the sandbox environment could not be built (dependency problem)",
}


def decide(exit_codes: list[int]) -> str:
    fails = sum(1 for code in exit_codes if code != 0)
    if fails == len(exit_codes):
        return "reproduced"
    if fails == 0:
        return "not_reproducible"
    return "flaky"


def expected_verdicts(entry: dict) -> set[str]:
    """What the manifest says reproduction should conclude for a bug."""
    if entry["category"] == "flaky":
        return {"flaky", "not_reproducible"}
    if not entry.get("fixable", True):
        return {"skipped"}
    return {"reproduced"}


def reproduce(report: dict, sandbox, out_dir: str = "runs", token: str = "",
              checkout=checkout_repo, repeats: int | None = None, timeout: int = 180) -> dict:
    run_id = report["run_id"]
    result = {
        "run_id": run_id, "branch": report.get("branch", ""), "head_sha": report["head_sha"],
        "command": report["command"], "category": report["category"],
        "verdict": "", "escalate": True, "reason": "", "image": "",
        "attempts": [], "failure_output": "",
    }
    out = Path(out_dir) / str(run_id)
    out.mkdir(parents=True, exist_ok=True)

    def finish(verdict: str, reason: str = "") -> dict:
        result["verdict"] = verdict
        result["escalate"] = verdict != "reproduced"
        result["reason"] = reason or REASONS.get(verdict, "")
        (out / "repro.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result

    if not report.get("fixable"):
        return finish("skipped", report.get("reason", "triage decided not to fix this failure"))

    workspace = out / "workspace"
    checkout(report["repo"], report["head_sha"], workspace, token)
    try:
        image = sandbox.ensure_image(workspace)
    except EnvBuildError as exc:
        result["failure_output"] = str(exc)
        return finish("env_failure")
    result["image"] = image

    total = repeats or REPEATS.get(report["category"], DEFAULT_REPEATS)
    codes: list[int] = []
    for _ in range(total):
        run = sandbox.run(image, str(workspace.resolve()), report["command"], timeout)
        codes.append(run.exit_code)
        result["attempts"].append({"exit_code": run.exit_code, "seconds": round(run.duration, 2),
                                   "timed_out": run.timed_out})
        if run.exit_code != 0 and not result["failure_output"]:
            result["failure_output"] = run.output[-4000:]
        if len({code == 0 for code in codes}) == 2:  # mixed results: flakiness confirmed
            break
    return finish(decide(codes))
