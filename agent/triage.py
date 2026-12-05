"""Classify a failed CI job and build a compact FailureReport."""
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from agent.log_cleaner import clean_log, extract_failing_section, tail

FIXABLE = {"test_failure", "lint_error", "type_error"}

INFRA_PATTERNS = re.compile(
    r"No matching distribution|Could not find a version|ResolutionImpossible|"
    r"ConnectionError|Connection reset|Read timed out|ReadTimeoutError|"
    r"Temporary failure in name resolution|HTTP Error 5\d\d|Max retries exceeded",
    re.IGNORECASE,
)

NOT_FIXABLE_REASON = {
    "infra": "dependency install failed (missing package, version or network); not a code bug",
    "build_error": "build or setup step failed; not a lint, type or test failure",
    "unknown": "could not identify the failing check",
}


@dataclass
class FailureReport:
    run_id: int
    repo: str
    branch: str
    head_sha: str
    workflow: str
    job: str
    failing_step: str
    command: str
    category: str
    fixable: bool
    next_stage: str
    needs_flaky_check: bool
    reason: str
    summary: str
    findings: list = field(default_factory=list)
    log_excerpt: str = ""
    html_url: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, directory: str | Path) -> Path:
        out = Path(directory) / str(self.run_id)
        out.mkdir(parents=True, exist_ok=True)
        path = out / "report.json"
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        return path


def classify(command: str, step_name: str, text: str) -> str:
    cmd = command.lower()
    if re.search(r"\b(ruff|flake8|pylint)\b", cmd):
        return "lint_error"
    if re.search(r"\b(mypy|pyright)\b", cmd):
        return "type_error"
    if re.search(r"\b(pytest|unittest)\b", cmd):
        return "test_failure"
    if re.search(r"\b(pip3?|poetry|uv|npm|yarn)\b.*\binstall\b", cmd):
        return "infra" if INFRA_PATTERNS.search(text) else "build_error"
    step = step_name.lower()
    if "lint" in step:
        return "lint_error"
    if "type" in step:
        return "type_error"
    if "test" in step:
        return "test_failure"
    if "install" in step or "setup" in step or "build" in step:
        return "build_error"
    return "unknown"


# ---- findings extractors ---------------------------------------------------

PYTEST_FAILED = re.compile(r"^(FAILED|ERROR) (\S+)(?: - (.*))?$")
PYTEST_LOCATION = re.compile(r"^([\w./\\-]+\.py):(\d+): ")
RUFF_CONCISE = re.compile(r"^(\S+\.py):(\d+):(\d+): ([A-Z]{1,4}\d{2,4}) (?:\[\*\] )?(.*)$")
RUFF_CODE = re.compile(r"^([A-Z]{1,4}\d{2,4}) (?:\[\*\] )?(.+)$")
RUFF_ARROW = re.compile(r"^\s*-->\s+(\S+):(\d+):(\d+)")
MYPY_ERROR = re.compile(r"^(\S+\.py):(\d+)(?::\d+)?: error: (.*?)(?:\s+\[([\w-]+)\])?$")


def extract_pytest(lines: list[str]) -> list[dict]:
    findings, seen = [], set()
    for line in lines:
        m = PYTEST_FAILED.match(line)
        if m:
            findings.append({"kind": "test", "status": m.group(1).lower(),
                             "id": m.group(2), "message": (m.group(3) or "").strip()})
            continue
        loc = PYTEST_LOCATION.match(line)
        if loc and not line.startswith("E "):
            key = (loc.group(1), int(loc.group(2)))
            if key not in seen and len(seen) < 8:
                seen.add(key)
                findings.append({"kind": "location", "file": key[0], "line": key[1]})
    return findings


def extract_ruff(lines: list[str]) -> list[dict]:
    findings, pending = [], None
    for line in lines:
        m = RUFF_CONCISE.match(line)
        if m:
            findings.append({"kind": "lint", "file": m.group(1), "line": int(m.group(2)),
                             "code": m.group(4), "message": m.group(5)})
            continue
        a = RUFF_ARROW.match(line)
        if a and pending:
            findings.append({"kind": "lint", "file": a.group(1), "line": int(a.group(2)),
                             "code": pending[0], "message": pending[1]})
            pending = None
            continue
        c = RUFF_CODE.match(line)
        if c:
            pending = (c.group(1), c.group(2))
    return findings


def extract_mypy(lines: list[str]) -> list[dict]:
    findings = []
    for line in lines:
        m = MYPY_ERROR.match(line)
        if m:
            findings.append({"kind": "type", "file": m.group(1), "line": int(m.group(2)),
                             "message": m.group(3), "code": m.group(4) or ""})
    return findings


def extract_pip(lines: list[str]) -> list[dict]:
    return [{"kind": "install", "message": ln.strip()}
            for ln in lines if ln.strip().startswith("ERROR:")][:5]


def extract_findings(category: str, lines: list[str]) -> list[dict]:
    if category == "test_failure":
        return extract_pytest(lines)
    if category == "lint_error":
        return extract_ruff(lines)
    if category == "type_error":
        return extract_mypy(lines)
    if category in ("infra", "build_error"):
        return extract_pip(lines)
    return []


def summarize(category: str, findings: list[dict], lines: list[str]) -> str:
    if category == "test_failure":
        tests = [f for f in findings if f["kind"] == "test"]
        names = ", ".join(f["id"] for f in tests[:5])
        more = f" (+{len(tests) - 5} more)" if len(tests) > 5 else ""
        return f"{len(tests)} test(s) failed: {names}{more}" if tests else "pytest failed"
    if category == "lint_error":
        items = [f"{f['code']} {f['file']}:{f['line']}" for f in findings[:5]]
        return f"{len(findings)} lint issue(s): " + ", ".join(items) if items else "ruff failed"
    if category == "type_error":
        items = [f"{f['file']}:{f['line']} {f['message']}" for f in findings[:3]]
        return f"{len(findings)} type error(s): " + "; ".join(items) if items else "mypy failed"
    if category in ("infra", "build_error"):
        return findings[0]["message"] if findings else "install or build step failed"
    return "unrecognised failure"


def build_report(meta: dict, raw_log: str) -> FailureReport:
    """meta keys: run_id, repo, branch, head_sha, workflow, job, failing_step, html_url."""
    lines = clean_log(raw_log)
    command, section = extract_failing_section(lines)
    text = "\n".join(section)
    category = classify(command, meta.get("failing_step", ""), text)
    findings = extract_findings(category, section)
    fixable = category in FIXABLE
    return FailureReport(
        run_id=int(meta["run_id"]),
        repo=meta.get("repo", ""),
        branch=meta.get("branch", ""),
        head_sha=meta.get("head_sha", ""),
        workflow=meta.get("workflow", ""),
        job=meta.get("job", ""),
        failing_step=meta.get("failing_step", ""),
        command=command,
        category=category,
        fixable=fixable,
        next_stage="reproduce" if fixable else "escalate",
        needs_flaky_check=category == "test_failure",
        reason="" if fixable else NOT_FIXABLE_REASON.get(category, ""),
        summary=summarize(category, findings, section),
        findings=findings,
        log_excerpt=tail(section),
        html_url=meta.get("html_url", ""),
    )
