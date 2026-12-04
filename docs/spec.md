# Self-Healing Codebase Agent: v1 Spec

## 1. What it does
When a CI run fails on a Python repo, the agent triages the failure, reproduces it in a
sandbox, diagnoses and fixes it, verifies the fix, and opens a pull request for human review.

## 2. What counts as a successful fix
- The previously failing check passes
- The full suite (ruff, mypy, pytest) is green
- No tests deleted, skipped, or marked xfail; no `# noqa` / `# type: ignore` added
- Diff is under 50 changed lines
- Only files allowed by section 5 were modified

## 3. Scope
In scope (v1): failing pytest tests, ruff lint errors, mypy type errors in a Python 3.11 repo.
Out of scope (v1): flaky tests, infra or network failures, dependency conflicts,
security fixes, non-Python repos.

## 4. Escalation rules
The agent stops and posts a report (no PR) when:
- the failure is classified as flaky or infra
- the failure does not reproduce in the sandbox
- 3 fix attempts fail verification
- the step or token budget is exhausted

## 5. Never touch
- `.github/`
- `requirements.txt`, `pyproject.toml`
- anything under `tests/`, unless the failing test itself is demonstrably wrong
  (v1: never edit tests)

## 6. Limits
- Max 15 agent steps per attempt, 3 attempts per failure
- Token budget per run: TBD in Phase 3

## 7. Metrics (Phase 6)
Fix success rate, attempts per fix, cost and time per fix, false-fix rate,
correct-escalation rate on the negative cases (bugs 09 and 10).
