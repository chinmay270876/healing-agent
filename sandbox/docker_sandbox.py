"""Run commands inside an isolated Docker container.

The environment image (Python plus the repo's requirements) is built once per
requirements file and cached. Checks run with no network, limited CPU and
memory, no extra capabilities, and as a non-root user.
"""
import hashlib
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

DOCKERFILE = Path(__file__).parent / "Dockerfile.env"
IMAGE_PREFIX = "healing-env"


class SandboxError(RuntimeError):
    pass


class EnvBuildError(SandboxError):
    """The environment image could not be built (usually a dependency problem)."""


@dataclass
class RunResult:
    exit_code: int
    output: str
    duration: float
    timed_out: bool = False


def requirements_tag(requirements_text: str, dockerfile_text: str) -> str:
    payload = requirements_text + "\n--\n" + dockerfile_text
    return f"{IMAGE_PREFIX}:{hashlib.sha256(payload.encode()).hexdigest()[:12]}"


def build_run_command(image: str, workspace: str, command: str, name: str,
                      memory: str = "512m", cpus: str = "1", pids: int = 256) -> list[str]:
    return [
        "docker", "run", "--rm", "--name", name,
        "--network", "none",
        "--memory", memory, "--cpus", cpus, "--pids-limit", str(pids),
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--mount", f"type=bind,source={workspace},target=/work",
        "-w", "/work",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        image, "sh", "-c", command,
    ]


def _docker(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError as exc:
        raise SandboxError("Docker CLI not found. Install Docker Desktop.") from exc


class DockerSandbox:
    def available(self) -> bool:
        try:
            return _docker(["info"], timeout=30).returncode == 0
        except (SandboxError, subprocess.TimeoutExpired):
            return False

    def ensure_image(self, workspace: Path) -> str:
        req_file = Path(workspace) / "requirements.txt"
        requirements = req_file.read_text(encoding="utf-8") if req_file.exists() else ""
        tag = requirements_tag(requirements, DOCKERFILE.read_text(encoding="utf-8"))
        if _docker(["image", "inspect", tag], timeout=30).returncode == 0:
            return tag
        with tempfile.TemporaryDirectory() as ctx:
            (Path(ctx) / "requirements.txt").write_text(requirements, encoding="utf-8")
            shutil.copy(DOCKERFILE, Path(ctx) / "Dockerfile")
            build = _docker(["build", "-t", tag, ctx], timeout=900)
        if build.returncode != 0:
            tail = (build.stdout + build.stderr)[-1500:]
            raise EnvBuildError(tail)
        return tag

    def run(self, image: str, workspace: str, command: str, timeout: int = 180) -> RunResult:
        name = f"healing-{uuid.uuid4().hex[:8]}"
        cmd = build_run_command(image, str(workspace), command, name)
        start = time.monotonic()
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", name], capture_output=True)
            return RunResult(124, f"timed out after {timeout}s", time.monotonic() - start, True)
        except FileNotFoundError as exc:
            raise SandboxError("Docker CLI not found. Install Docker Desktop.") from exc
        return RunResult(proc.returncode, proc.stdout + proc.stderr, time.monotonic() - start)
