"""Check out a repo at an exact commit into a local folder."""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path


def _make_writable(func, path, *_):
    os.chmod(path, stat.S_IWRITE)  # Windows marks .git files read-only
    func(path)


def remove_tree(path: Path) -> None:
    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable)
    else:
        shutil.rmtree(path, onerror=_make_writable)


def _git(args: list[str], cwd=None, secret: str = "") -> None:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        message = (proc.stdout + proc.stderr).strip()
        if secret:
            message = message.replace(secret, "***")
        raise RuntimeError(f"git {args[0]} failed: {message}")


def checkout_repo(repo: str, sha: str, dest, token: str = "") -> Path:
    dest = Path(dest)
    remove_tree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    public_url = f"https://github.com/{repo}.git"
    url = f"https://x-access-token:{token}@github.com/{repo}.git" if token else public_url
    _git(["clone", "--quiet", url, str(dest)], secret=token)
    try:
        _git(["checkout", "--quiet", sha], cwd=dest)
    except RuntimeError:
        _git(["fetch", "--quiet", "origin", sha], cwd=dest, secret=token)
        _git(["checkout", "--quiet", sha], cwd=dest)
    # never leave the token inside the folder that gets mounted into the container
    _git(["remote", "set-url", "origin", public_url], cwd=dest)
    return dest
