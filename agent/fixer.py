"""Fix a reproduced failure: up to N attempts, each from a clean workspace."""
import json
import subprocess
from pathlib import Path

from agent.loop import run_agent
from agent.prompts import SYSTEM_PROMPT, build_task
from agent.tools import ToolBox
from agent.verify import summarize_failures, verify_workspace


def _git(workspace, *args) -> str:
    proc = subprocess.run(["git", *args], cwd=workspace, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout


def reset_workspace(workspace) -> None:
    _git(workspace, "checkout", "--", ".")
    _git(workspace, "clean", "-fdq")


def get_diff(workspace) -> str:
    return _git(workspace, "diff", "--no-color")


def diff_size(diff: str) -> int:
    return sum(1 for line in diff.splitlines()
               if line[:1] in "+-" and not line.startswith(("+++", "---")))


def attempt_fix(report: dict, repro: dict, workspace, sandbox, client, model: str,
                out_dir: str = "runs", max_attempts: int = 3, max_steps: int = 15,
                token_budget: int = 150_000) -> dict:
    run_id = report["run_id"]
    fix_dir = Path(out_dir) / str(run_id) / "fix"
    fix_dir.mkdir(parents=True, exist_ok=True)
    image = repro["image"]
    result = {"run_id": run_id, "branch": report.get("branch", ""), "success": False,
              "escalate": True, "reason": "", "attempts": [], "diff": "", "diff_lines": 0,
              "steps": 0, "tokens": 0}
    feedback = ""

    for number in range(1, max_attempts + 1):
        reset_workspace(workspace)
        toolbox = ToolBox(workspace, sandbox, image, report["command"])
        agent = run_agent(client, model, SYSTEM_PROMPT, build_task(report, repro, number, feedback),
                          toolbox, fix_dir / f"attempt_{number}.jsonl", max_steps, token_budget)
        diff = get_diff(workspace)
        record = {"attempt": number, "agent": agent.to_dict(), "diff_lines": diff_size(diff),
                  "verified": False}
        result["attempts"].append(record)
        result["steps"] += agent.steps
        result["tokens"] += agent.tokens

        if agent.status == "error":
            result["reason"] = f"API error: {agent.summary}"
            break
        if agent.finish_status == "cannot_fix":
            result["reason"] = f"agent reported it cannot fix this: {agent.summary}"
            break
        if agent.status != "finished":
            feedback = f"The previous attempt stopped early ({agent.status}) without finishing."
            continue

        verification = verify_workspace(sandbox, image, str(Path(workspace).resolve()))
        record["verified"] = verification["passed"]
        if verification["passed"] and diff.strip():
            result.update(success=True, escalate=False, reason="", diff=diff,
                          diff_lines=diff_size(diff))
            (fix_dir / "fix.diff").write_text(diff, encoding="utf-8")
            break
        feedback = (f"The previous attempt's change:\n{diff[-1500:]}\n\nStill failing:\n"
                    f"{summarize_failures(verification)}")
    else:
        result["reason"] = f"no verified fix after {max_attempts} attempts"
    if not result["success"] and not result["reason"]:
        result["reason"] = "no verified fix"

    (fix_dir / "fix_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
