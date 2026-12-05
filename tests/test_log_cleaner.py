from pathlib import Path

from agent.log_cleaner import clean_log, extract_failing_section

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return clean_log((FIX / f"{name}.log").read_text(encoding="utf-8"))


def test_clean_log_strips_timestamps_and_carriage_returns():
    lines = load("pytest_fail")
    assert not any(line.startswith("2026-") for line in lines)
    assert not any("\r" in line for line in lines)


def test_clean_log_strips_ansi_colours():
    assert clean_log("2026-12-05T09:00:00.0000000Z \x1b[31mFAILED\x1b[0m x") == ["FAILED x"]


def test_failing_section_finds_the_right_command():
    command, _ = extract_failing_section(load("pytest_fail"))
    assert command == "pytest -q"


def test_failing_section_ignores_earlier_passing_steps():
    _, section = extract_failing_section(load("pytest_fail"))
    text = "\n".join(section)
    assert "All checks passed!" not in text
    assert "short test summary info" in text


def test_failing_section_ignores_post_job_cleanup():
    _, section = extract_failing_section(load("pytest_fail"))
    assert not any("Post job cleanup" in line for line in section)


def test_failing_section_skips_group_header_and_env_block():
    _, section = extract_failing_section(load("ruff_lint"))
    assert not any(line.startswith("shell:") for line in section)
    assert not any("pythonLocation" in line for line in section)


def test_log_without_error_marker_falls_back_to_tail():
    command, section = extract_failing_section(["a", "b", "c"])
    assert command == ""
    assert section == ["a", "b", "c"]
