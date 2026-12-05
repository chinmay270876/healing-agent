"""Turn a raw GitHub Actions job log into the part that explains the failure."""
import re

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TIMESTAMP = re.compile(r"^\ufeff?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z ?")

GROUP_RUN = "##[group]Run "
ERROR_EXIT = "##[error]Process completed with exit code"


def clean_log(raw: str) -> list[str]:
    """Strip timestamps and colour codes, normalise line endings."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    return [ANSI.sub("", TIMESTAMP.sub("", line)).rstrip() for line in text.split("\n")]


def extract_failing_section(lines: list[str]) -> tuple[str, list[str]]:
    """Return (command, output lines) of the step that failed.

    Finds the last 'Process completed with exit code' marker, walks back to the
    '##[group]Run <command>' header of that step and returns the output between
    the header's '##[endgroup]' and the marker. Post-job cleanup steps that run
    after the failure are ignored.
    """
    err_idx = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith(ERROR_EXIT):
            err_idx = i
            break
    if err_idx is None:
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].startswith("##[error]"):
                err_idx = i
                break
    if err_idx is None:
        return "", [ln for ln in lines if ln.strip()][-80:]

    start, command = 0, ""
    for i in range(err_idx, -1, -1):
        if lines[i].startswith(GROUP_RUN):
            start, command = i, lines[i][len(GROUP_RUN):].strip()
            break

    body = lines[start:err_idx]
    for j, line in enumerate(body):
        if line.strip() == "##[endgroup]":
            body = body[j + 1:]
            break
    body = [ln for ln in body if not ln.startswith(("##[group]", "##[endgroup]"))]
    return command, body


def tail(lines: list[str], max_lines: int = 60, max_chars: int = 6000) -> str:
    """Last lines of the section, capped in size (errors are at the end)."""
    text = "\n".join(lines[-max_lines:]).strip()
    return text[-max_chars:]
