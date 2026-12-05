from pathlib import Path

from agent.triage import build_report

FIX = Path(__file__).parent / "fixtures"

EXPECTED_CATEGORY = {
    "01": "test_failure", "02": "test_failure", "03": "type_error",
    "04": "test_failure", "05": "test_failure", "06": "test_failure",
    "07": "lint_error", "08": "type_error", "09": "test_failure",
    "10": "infra",
}
# source file that lint and type findings must point to
EXPECTED_FILE = {
    "03": "src/shop/utils.py",
    "07": "src/shop/utils.py",
    "08": "src/shop/inventory.py",
}
# test file that failed-test findings must come from
EXPECTED_TEST_FILE = {
    "01": "tests/test_cart.py", "02": "tests/test_inventory.py",
    "04": "tests/test_cart.py", "05": "tests/test_orders.py",
    "06": "tests/test_pricing.py", "09": "tests/test_utils.py",
}


def real_logs():
    return sorted(FIX.glob("real_*.log"))


def report_for(path):
    return build_report({"run_id": 1}, path.read_text(encoding="utf-8"))


def bug_id(path):
    return path.name[len("real_"):][:2]


def test_real_fixtures_exist():
    assert len(real_logs()) >= 1, "run the fixture copy step first"


def test_real_logs_are_classified_correctly():
    for path in real_logs():
        assert report_for(path).category == EXPECTED_CATEGORY[bug_id(path)], path.name


def test_real_logs_yield_findings():
    for path in real_logs():
        assert report_for(path).findings, f"no findings extracted from {path.name}"


def test_real_lint_and_type_findings_point_at_the_right_file():
    for path in real_logs():
        expected = EXPECTED_FILE.get(bug_id(path))
        if expected:
            files = [f.get("file") for f in report_for(path).findings]
            assert expected in files, f"{path.name}: {files}"


def test_real_test_findings_name_the_failing_test_file():
    for path in real_logs():
        expected = EXPECTED_TEST_FILE.get(bug_id(path))
        if expected:
            ids = [f["id"] for f in report_for(path).findings if f["kind"] == "test"]
            assert any(i.startswith(expected) for i in ids), f"{path.name}: {ids}"