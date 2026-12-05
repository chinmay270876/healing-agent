from pathlib import Path

from agent.triage import build_report

FIX = Path(__file__).parent / "fixtures"


def report(name, step=""):
    meta = {"run_id": 1, "repo": "o/r", "branch": "bug/x", "head_sha": "abc",
            "workflow": "CI", "job": "checks", "failing_step": step}
    return build_report(meta, (FIX / f"{name}.log").read_text(encoding="utf-8"))


def test_pytest_failure_is_classified_and_fixable():
    r = report("pytest_fail", "Tests")
    assert r.category == "test_failure"
    assert r.fixable is True
    assert r.next_stage == "reproduce"
    assert r.needs_flaky_check is True


def test_pytest_findings_list_failed_tests_and_locations():
    r = report("pytest_fail", "Tests")
    tests = [f["id"] for f in r.findings if f["kind"] == "test"]
    assert tests == [
        "tests/test_cart.py::test_total_items_across_lines",
        "tests/test_cart.py::test_add_item_default_quantity_is_one",
    ]
    locations = [(f["file"], f["line"]) for f in r.findings if f["kind"] == "location"]
    assert ("tests/test_cart.py", 41) in locations
    assert r.summary.startswith("2 test(s) failed")


def test_ruff_failure_extracts_code_file_and_line():
    r = report("ruff_lint", "Lint")
    assert r.category == "lint_error"
    assert r.fixable is True
    assert r.needs_flaky_check is False
    assert r.findings == [{"kind": "lint", "file": "src/shop/utils.py", "line": 1,
                           "code": "F401", "message": "`os` imported but unused"}]


def test_mypy_failure_extracts_error():
    r = report("mypy_error", "Types")
    assert r.category == "type_error"
    assert r.fixable is True
    assert r.findings[0]["file"] == "src/shop/utils.py"
    assert r.findings[0]["line"] == 34
    assert r.findings[0]["code"] == "union-attr"


def test_missing_package_is_infra_and_escalates():
    r = report("pip_nodist", "Run pip install -r requirements.txt")
    assert r.category == "infra"
    assert r.fixable is False
    assert r.next_stage == "escalate"
    assert "nonexistent-package" in r.summary
    assert r.reason


def test_classification_falls_back_to_step_name():
    r = build_report({"run_id": 2, "failing_step": "Lint"}, "##[group]Run ./check.sh\n"
                     "##[endgroup]\nboom\n##[error]Process completed with exit code 1.\n")
    assert r.category == "lint_error"


def test_unknown_failure_escalates():
    r = build_report({"run_id": 3, "failing_step": "Deploy"}, "##[group]Run ./deploy.sh\n"
                     "##[endgroup]\nboom\n##[error]Process completed with exit code 1.\n")
    assert r.category == "unknown"
    assert r.fixable is False
    assert r.next_stage == "escalate"


def test_log_excerpt_is_capped():
    big = "##[group]Run pytest -q\n##[endgroup]\n" + "x" * 50 + "\n"
    big = big * 1 + ("line\n" * 5000) + "##[error]Process completed with exit code 1.\n"
    r = build_report({"run_id": 4}, big)
    assert len(r.log_excerpt) <= 6000


def test_report_saves_json():
    import json
    import tempfile
    r = report("ruff_lint", "Lint")
    with tempfile.TemporaryDirectory() as d:
        path = r.save(d)
        assert json.loads(path.read_text(encoding="utf-8"))["category"] == "lint_error"
