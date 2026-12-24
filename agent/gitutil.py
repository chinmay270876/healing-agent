"""Run git with a small retry: on Windows, antivirus or indexing can briefly lock a folder."""
import subprocess
import time


def run_git(cwd, *args, retries: int = 3, delay: float = 0.3) -> str:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
        except PermissionError as exc:  # [WinError 5] Access is denied, usually transient
            last = exc
            time.sleep(delay * (attempt + 1))
            continue
        if proc.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()}")
        return proc.stdout
    raise RuntimeError(f"git {args[0]} could not start after {retries} tries: {last}") from last
