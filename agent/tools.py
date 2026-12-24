"""Tools the agent may call. Safety rules live here, not only in the prompt."""
import re
from pathlib import Path

from agent.policy import find_suppression, is_protected
from agent.verify import CHECKS

SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules",
             ".mypy_cache", ".pytest_cache", ".ruff_cache"}
TEXT_SUFFIXES = {".py", ".toml", ".txt", ".md", ".cfg", ".ini", ".yml", ".yaml", ".json"}
MAX_READ_LINES = 300
MAX_OUTPUT_CHARS = 12000
MAX_GREP_MATCHES = 40


class ToolError(Exception):
    pass


TOOL_SCHEMAS = [
    {
        "name": "list_dir",
        "description": "List files and folders in a directory of the repository.",
        "input_schema": {"type": "object",
                         "properties": {"path": {"type": "string", "default": "."}}},
    },
    {
        "name": "read_file",
        "description": ("Read a text file. Output lines are prefixed with 'N: ' line numbers; "
                        "the prefix is display-only and is not part of the file."),
        "input_schema": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start_line": {"type": "integer", "default": 1},
            "end_line": {"type": "integer"}}, "required": ["path"]},
    },
    {
        "name": "grep",
        "description": "Search text files for a regular expression. Returns file:line: text.",
        "input_schema": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string", "default": "."}}, "required": ["pattern"]},
    },
    {
        "name": "edit_file",
        "description": ("Replace old_str with new_str in a file. old_str must match the file "
                        "exactly once (include enough surrounding lines to be unique). Tests, CI "
                        "config, requirements and pyproject cannot be edited."),
        "input_schema": {"type": "object", "properties": {
            "path": {"type": "string"},
            "old_str": {"type": "string"},
            "new_str": {"type": "string"}}, "required": ["path", "old_str", "new_str"]},
    },
    {
        "name": "run_checks",
        "description": ("Run CI checks in the sandbox on the current files. which: 'all' "
                        "(lint, types, tests), 'lint', 'types', 'tests', or 'failing' (the "
                        "command that failed in CI)."),
        "input_schema": {"type": "object", "properties": {
            "which": {"type": "string",
                      "enum": ["all", "lint", "types", "tests", "failing"],
                      "default": "failing"}}},
    },
    {
        "name": "finish",
        "description": ("End the task. Use status 'fixed' only after run_checks('all') passed. "
                        "Use 'cannot_fix' if the failure cannot be fixed within the rules."),
        "input_schema": {"type": "object", "properties": {
            "status": {"type": "string", "enum": ["fixed", "cannot_fix"]},
            "summary": {"type": "string",
                        "description": "Root cause and what you changed, in 2-4 sentences."}},
            "required": ["status", "summary"]},
    },
]

TOOL_NAMES = {schema["name"] for schema in TOOL_SCHEMAS}


class ToolBox:
    def __init__(self, workspace, sandbox, image: str, failing_command: str,
                 run_timeout: int = 180) -> None:
        self.root = Path(workspace).resolve()
        self.sandbox = sandbox
        self.image = image
        self.failing_command = failing_command
        self.run_timeout = run_timeout

    # ---- dispatch ----
    def call(self, name: str, args: dict) -> tuple[str, bool]:
        """Returns (output, is_error)."""
        if name not in TOOL_NAMES or name == "finish":
            return f"error: unknown tool '{name}'", True
        try:
            return getattr(self, f"tool_{name}")(**args)[:MAX_OUTPUT_CHARS], False
        except ToolError as exc:
            return f"error: {exc}", True
        except TypeError as exc:
            return f"error: bad arguments for {name}: {exc}", True

    # ---- helpers ----
    def _resolve(self, path: str) -> Path:
        target = (self.root / path).resolve()
        if target != self.root and self.root not in target.parents:
            raise ToolError(f"path '{path}' is outside the repository")
        return target

    def _rel(self, target: Path) -> str:
        return target.relative_to(self.root).as_posix() if target != self.root else "."

    def _reject_suppression(self, old_str: str, new_str: str) -> None:
        existing = set(old_str.splitlines())
        for line in new_str.splitlines():
            if line not in existing and find_suppression(line):
                raise ToolError("adding error-suppression markers (noqa, type: ignore, skip, "
                                "xfail) is not allowed; fix the cause instead")

    # ---- tools ----
    def tool_list_dir(self, path: str = ".") -> str:
        target = self._resolve(path)
        if not target.is_dir():
            raise ToolError(f"'{path}' is not a directory")
        entries = [p.name + ("/" if p.is_dir() else "")
                   for p in sorted(target.iterdir()) if p.name not in SKIP_DIRS]
        return "\n".join(entries) or "(empty)"

    def tool_read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        target = self._resolve(path)
        if not target.is_file():
            raise ToolError(f"'{path}' is not a file")
        lines = target.read_bytes().decode("utf-8", errors="replace").splitlines()
        start = max(1, start_line)
        end = min(len(lines), end_line if end_line else start + MAX_READ_LINES - 1)
        body = "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1))
        note = f"\n[showing lines {start}-{end} of {len(lines)}]" if end < len(lines) else ""
        return body + note

    def tool_grep(self, pattern: str, path: str = ".") -> str:
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            raise ToolError(f"invalid regular expression: {exc}") from exc
        base = self._resolve(path)
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        matches = []
        for file in files:
            if not file.is_file() or file.suffix not in TEXT_SUFFIXES:
                continue
            if any(part in SKIP_DIRS for part in file.relative_to(self.root).parts):
                continue
            text = file.read_bytes().decode("utf-8", errors="replace")
            for number, line in enumerate(text.splitlines(), start=1):
                if regex.search(line):
                    matches.append(f"{self._rel(file)}:{number}: {line.strip()}")
                    if len(matches) >= MAX_GREP_MATCHES:
                        return "\n".join(matches) + "\n[more matches not shown]"
        return "\n".join(matches) or "no matches"

    def tool_edit_file(self, path: str, old_str: str, new_str: str) -> str:
        target = self._resolve(path)
        rel = self._rel(target)
        if is_protected(rel):
            raise ToolError(f"'{rel}' is protected and cannot be edited "
                            "(tests, CI config, requirements and pyproject are off limits)")
        if not target.is_file():
            raise ToolError(f"'{path}' does not exist")
        if not old_str:
            raise ToolError("old_str must not be empty")
        if old_str == new_str:
            raise ToolError("old_str and new_str are identical")
        self._reject_suppression(old_str, new_str)
        text = target.read_bytes().decode("utf-8")
        if "\r\n" in text:
            old_str, new_str = old_str.replace("\n", "\r\n"), new_str.replace("\n", "\r\n")
        count = text.count(old_str)
        if count == 0:
            raise ToolError("old_str not found; read the file again and copy the text exactly")
        if count > 1:
            raise ToolError(f"old_str matches {count} places; include more surrounding lines")
        target.write_bytes(text.replace(old_str, new_str).encode("utf-8"))
        return f"edited {rel}"

    def tool_run_checks(self, which: str = "failing") -> str:
        if which == "failing":
            commands = {"failing": self.failing_command}
        elif which == "all":
            commands = dict(CHECKS)
        elif which in CHECKS:
            commands = {which: CHECKS[which]}
        else:
            raise ToolError("which must be all, lint, types, tests or failing")
        report, all_ok = [], True
        for name, command in commands.items():
            run = self.sandbox.run(self.image, str(self.root), command, self.run_timeout)
            ok = run.exit_code == 0
            all_ok = all_ok and ok
            detail = "passed" if ok else run.output[-2500:]
            report.append(f"== {name}: `{command}` exit {run.exit_code}\n{detail}")
        report.append("ALL CHECKS PASSED" if all_ok else "SOME CHECKS FAILED")
        return "\n".join(report)
