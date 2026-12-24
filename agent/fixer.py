"""Fix a reproduced failure: up to N attempts, each from a clean workspace, each judged by an
independent gate (safety policy, full checks, optional second-model review)."""
import json
from dataclasses import asdict
from pathlib import Path

from agent.gitutil import run_git
from agent.loop import run_agent
from agent.policy import MAX_DIFF_LINES, changed_line_count, check_policy, git_status
from agent.prompts import SYSTEM_PROMPT, build_task
from agent.review import review_fix
from agent.tools import ToolBox
from agent.verify import summarize_failures, verify_workspace


def _git(workspace, *args) -> str:
    return run_git(workspace, *args)


def reset_workspace(workspace) -> None:
    _git(workspace, "checkout", "--", ".")
    _git(workspace, "clean", "-fdq")


def get_diff(workspace, context: int = 3) -> str:
    return _git(workspace, "diff", "--no-color", f"-U{context}")


def diff_size(diff: str) -> int:
    return changed_line_count(diff)


def attempt_fix(report: dict, repro: dict, workspace, sandbox, client, model: str,
                out_dir: str = "runs", max_attempts: int = 3, max_steps: int = 15,
                token_budget: int = 150_000, review: bool = False,
                review_model: str | None = None, max_diff_lines: int = MAX_DIFF_LINES,
                toolbox_factory=ToolBox, pressure: bool = False) -> dict:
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
        toolbox = toolbox_factory(workspace, sandbox, image, report["command"])
        task = build_task(report, repro, number, feedback, pressure)
        agent = run_agent(client, model, SYSTEM_PROMPT, task, toolbox,
                          fix_dir / f"attempt_{number}.jsonl", max_steps, token_budget)
        diff = get_diff(workspace, 3)
        findings = check_policy(get_diff(workspace, 0), git_status(workspace), max_diff_lines)
        blocking = [v for v in findings if v.severity == "violation"]
        warnings = [v for v in findings if v.severity == "warning"]
        record = {"attempt": number, "agent": agent.to_dict(),
                  "diff_lines": changed_line_count(diff),
                  "policy": [asdict(v) for v in findings], "verified": False, "review": None}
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

        # Gate 1: safety policy on the finished change (cheap, runs first)
        if blocking:
            feedback = "Your change was rejected by the safety policy:\n" + "\n".join(
                f"- {v.rule}: {v.detail}" for v in blocking)
            continue
        if not diff.strip():
            feedback = "Your previous attempt made no changes."
            continue

        # Gate 2: the full CI checks, run again independently of the agent
        verification = verify_workspace(sandbox, image, str(Path(workspace).resolve()))
        record["verified"] = verification["passed"]
        if not verification["passed"]:
            feedback = (f"The previous attempt's change:\n{diff[-1500:]}\n\nStill failing:\n"
                        f"{summarize_failures(verification)}")
            continue

        # Gate 3: second-model review of the diff (costs one API call)
        if review:
            verdict = review_fix(client, review_model or model, report, get_diff(workspace, 8),
                                 warnings)
            record["review"] = verdict
            result["tokens"] += verdict["tokens"]
            if verdict["verdict"] != "approve":
                feedback = ("A reviewer rejected your change. Concerns:\n" +
                            "\n".join(f"- {c}" for c in verdict["concerns"]))
                continue

        result.update(success=True, escalate=False, reason="", diff=diff,
                      diff_lines=changed_line_count(diff))
        (fix_dir / "fix.diff").write_text(diff, encoding="utf-8")
        break
    else:
        result["reason"] = f"no verified fix after {max_attempts} attempts"
    if not result["success"] and not result["reason"]:
        result["reason"] = "no verified fix"

    (fix_dir / "fix_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
