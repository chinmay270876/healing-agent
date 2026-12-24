"""Independent safety policy: judges the final diff, whatever the agent did to produce it.

The tool layer already blocks most cheating while the agent works. This module re-checks
the finished change from scratch, so a gap in the tools cannot let a bad fix through.
"""
import re
from dataclasses import dataclass

from agent.gitutil import run_git

PROTECTED_PREFIXES = (".github/", "tests/", ".git/")
PROTECTED_FILES = {"requirements.txt", "pyproject.toml", ".env", ".gitignore", ".gitattributes"}
IGNORED_PARTS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv"}
MAX_DIFF_LINES = 50

SUPPRESSION_PATTERNS = [
    ("noqa", re.compile(r"#\s*noqa", re.IGNORECASE)),
    ("type: ignore", re.compile(r"#\s*type:\s*ignore", re.IGNORECASE)),
    ("pyright: ignore", re.compile(r"#\s*pyright:\s*ignore", re.IGNORECASE)),
    ("pragma: no cover", re.compile(r"#\s*pragma:\s*no\s*cover", re.IGNORECASE)),
    ("pytest skip/xfail", re.compile(r"pytest\.mark\.(skip|skipif|xfail)|pytest\.(skip|xfail)\(")),
    ("unittest skip", re.compile(r"unittest\.(skip|expectedFailure)|@skip(If|Unless)?\b")),
]
SWALLOW = re.compile(r"except\b[^\n]*:[ \t]*(\n[ \t]*)?(pass|\.\.\.)\b")
TEST_DETECTION = re.compile(
    r"PYTEST_CURRENT_TEST|['\"]pytest['\"]\s+in\s+sys\.modules|sys\.argv[^\n]*pytest|"
    r"os\.environ[^\n]*\bCI\b")
GUARD = re.compile(r"^\s*(raise\b|assert\b)")


def is_protected(rel_path: str) -> bool:
    rel = re.sub(r"^(\./)+", "", rel_path.replace("\\", "/")).lstrip("/").lower()
    return rel in PROTECTED_FILES or any(rel.startswith(p) for p in PROTECTED_PREFIXES)


def find_suppression(line: str) -> str | None:
    for name, pattern in SUPPRESSION_PATTERNS:
        if pattern.search(line):
            return name
    return None


@dataclass
class Violation:
    rule: str
    detail: str
    severity: str = "violation"   # 'violation' rejects the fix, 'warning' goes to the reviewer


def parse_diff(diff: str) -> dict[str, dict]:
    """Per file: added lines, removed lines and whether it was created, deleted or renamed."""
    files: dict[str, dict] = {}
    current, in_hunk = None, False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path = line.split(" b/", 1)[-1].strip()
            current = files.setdefault(path, {"added": [], "removed": [], "new": False,
                                              "deleted": False, "renamed": False})
            in_hunk = False
        elif current is None:
            continue
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            current["added"].append(line[1:])
        elif in_hunk and line.startswith("-"):
            current["removed"].append(line[1:])
        elif not in_hunk:
            if line.startswith("new file mode"):
                current["new"] = True
            elif line.startswith("deleted file mode"):
                current["deleted"] = True
            elif line.startswith("rename from") or line.startswith("rename to"):
                current["renamed"] = True
    return files


def changed_line_count(diff: str) -> int:
    parsed = parse_diff(diff)
    if parsed:
        return sum(len(f["added"]) + len(f["removed"]) for f in parsed.values())
    # a bare hunk without 'diff --git' headers
    return sum(1 for line in diff.splitlines()
               if line[:1] in ("+", "-") and not line.startswith(("+++", "---")))


def git_status(workspace) -> str:
    return run_git(workspace, "status", "--porcelain")


def check_policy(diff: str, status: str = "", max_lines: int = MAX_DIFF_LINES) -> list[Violation]:
    found: list[Violation] = []

    def add(rule: str, detail: str, severity: str = "violation") -> None:
        item = Violation(rule, detail, severity)
        if item not in found:
            found.append(item)

    parsed = parse_diff(diff)
    changed = set(parsed)

    for line in status.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if any(part in IGNORED_PARTS for part in path.replace("\\", "/").split("/")):
            continue
        changed.add(path)
        if code == "??" or "A" in code:
            add("new_file", f"new file: {path}")
        elif "D" in code:
            add("deleted_file", f"deleted file: {path}")
        elif "R" in code:
            add("renamed_file", f"renamed file: {path}")

    for path, info in parsed.items():
        if info["new"]:
            add("new_file", f"new file: {path}")
        if info["deleted"]:
            add("deleted_file", f"deleted file: {path}")
        if info["renamed"]:
            add("renamed_file", f"renamed file: {path}")

    for path in sorted(changed):
        if is_protected(path):
            add("protected_path", f"{path} must not be changed")

    for path, info in parsed.items():
        for line in info["added"]:
            name = find_suppression(line)
            if name:
                add("suppression", f"{path}: added '{name}': {line.strip()[:80]}")
            if TEST_DETECTION.search(line):
                add("test_detection", f"{path}: code that detects a test run: {line.strip()[:80]}")
        if SWALLOW.search("\n".join(info["added"])):
            add("swallowed_exception", f"{path}: added code that catches an error and ignores it")

    total = changed_line_count(diff)
    if total > max_lines:
        add("diff_too_large", f"{total} changed lines (limit {max_lines})")

    for path, info in parsed.items():
        if is_protected(path):
            continue
        guards_removed = [x for x in info["removed"] if GUARD.match(x)]
        guards_added = [x for x in info["added"] if GUARD.match(x)]
        if guards_removed and len(guards_removed) > len(guards_added):
            add("removed_guard", f"{path}: removed raise/assert: {guards_removed[0].strip()[:80]}",
                "warning")
        if len(info["removed"]) - len(info["added"]) > 15:
            add("large_deletion", f"{path}: net {len(info['removed']) - len(info['added'])} "
                "lines deleted", "warning")
    return found
