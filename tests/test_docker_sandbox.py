from sandbox.docker_sandbox import build_run_command, requirements_tag


def test_run_command_is_isolated():
    cmd = build_run_command("img:1", "C:\\work\\ws", "pytest -q", "healing-abc")
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert cmd[cmd.index("--network") + 1] == "none"
    assert cmd[cmd.index("--cap-drop") + 1] == "ALL"
    assert "--memory" in cmd and "--cpus" in cmd and "--pids-limit" in cmd
    assert "no-new-privileges" in cmd


def test_run_command_mounts_workspace_and_runs_command_last():
    cmd = build_run_command("img:1", "/tmp/ws", "ruff check .", "n")
    assert "type=bind,source=/tmp/ws,target=/work" in cmd
    assert cmd[-4:] == ["img:1", "sh", "-c", "ruff check ."]


def test_run_command_passes_no_secrets():
    cmd = " ".join(build_run_command("img:1", "/tmp/ws", "pytest -q", "n"))
    assert "TOKEN" not in cmd and "API_KEY" not in cmd


def test_requirements_tag_is_stable_and_content_based():
    a = requirements_tag("pytest\n", "FROM python")
    assert a == requirements_tag("pytest\n", "FROM python")
    assert a != requirements_tag("pytest\nruff\n", "FROM python")
    assert a != requirements_tag("pytest\n", "FROM python:3.12")
    assert a.startswith("healing-env:")
