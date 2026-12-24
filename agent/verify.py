"""The three CI checks, run in the sandbox against the agent's edited workspace."""

CHECKS = {
    "lint": "ruff check .",
    "types": "mypy src",
    "tests": "pytest -q",
}


def verify_workspace(sandbox, image: str, workspace: str, timeout: int = 180) -> dict:
    """Run every check. Returns {'passed': bool, 'checks': {name: {exit_code, output}}}."""
    checks = {}
    for name, command in CHECKS.items():
        run = sandbox.run(image, str(workspace), command, timeout)
        checks[name] = {"command": command, "exit_code": run.exit_code,
                        "output": run.output[-2500:]}
    return {"passed": all(c["exit_code"] == 0 for c in checks.values()), "checks": checks}


def summarize_failures(verification: dict) -> str:
    parts = []
    for name, check in verification["checks"].items():
        if check["exit_code"] != 0:
            parts.append(f"[{name}] `{check['command']}` exited {check['exit_code']}:\n"
                         f"{check['output'][-1200:]}")
    return "\n\n".join(parts)
