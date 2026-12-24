import tempfile
from pathlib import Path

from agent.tools import ToolBox, is_protected
from sandbox.docker_sandbox import RunResult


class RecordingSandbox:
    def __init__(self, code=0):
        self.commands, self.code = [], code

    def run(self, image, workspace, command, timeout=180):
        self.commands.append(command)
        return RunResult(self.code, f"output of {command}", 0.1)


def make_box(code=0):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    (root / "src" / "shop").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "shop" / "cart.py").write_text(
        "def total(items):\n    return sum(items)\n\n\ndef count(items):\n    return len(items)\n",
        encoding="utf-8")
    (root / "tests" / "test_cart.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    (root / "requirements.txt").write_text("pytest\n", encoding="utf-8")
    (root / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")
    box = ToolBox(root, RecordingSandbox(code), "img", "pytest -q")
    box._tmp = tmp  # keep the directory alive
    return box, root


def test_is_protected():
    assert is_protected("tests/test_cart.py")
    assert is_protected(".github/workflows/ci.yml")
    assert is_protected("requirements.txt")
    assert is_protected("pyproject.toml")
    assert is_protected("Tests/Test_Cart.py")
    assert not is_protected("src/shop/cart.py")


def test_read_file_numbers_lines():
    box, _ = make_box()
    out, err = box.call("read_file", {"path": "src/shop/cart.py"})
    assert not err
    assert out.startswith("1: def total(items):")
    assert "5: def count(items):" in out


def test_read_file_line_range():
    box, _ = make_box()
    out, _ = box.call("read_file", {"path": "src/shop/cart.py", "start_line": 5, "end_line": 6})
    assert out.splitlines()[0] == "5: def count(items):"
    assert "1: " not in out


def test_paths_cannot_escape_the_repo():
    box, _ = make_box()
    for bad in ("../secret.txt", "../../etc/passwd", "/etc/passwd"):
        out, err = box.call("read_file", {"path": bad})
        assert err and "outside the repository" in out, bad


def test_list_dir_hides_git_and_marks_folders():
    box, _ = make_box()
    out, _ = box.call("list_dir", {"path": "."})
    names = out.splitlines()
    assert "src/" in names and "tests/" in names
    assert ".git/" not in names


def test_grep_finds_lines_with_numbers():
    box, _ = make_box()
    out, err = box.call("grep", {"pattern": r"def \w+\(items\)"})
    assert not err
    assert "src/shop/cart.py:1: def total(items):" in out
    assert "src/shop/cart.py:5: def count(items):" in out


def test_grep_invalid_regex_is_an_error_result():
    box, _ = make_box()
    out, err = box.call("grep", {"pattern": "("})
    assert err and "invalid regular expression" in out


def test_edit_file_replaces_unique_text():
    box, root = make_box()
    out, err = box.call("edit_file", {"path": "src/shop/cart.py",
                                      "old_str": "return len(items)",
                                      "new_str": "return sum(1 for _ in items)"})
    assert not err, out
    assert "sum(1 for _ in items)" in (root / "src" / "shop" / "cart.py").read_text(
        encoding="utf-8")


def test_edit_file_rejects_missing_and_ambiguous_matches():
    box, _ = make_box()
    out, err = box.call("edit_file", {"path": "src/shop/cart.py", "old_str": "nope",
                                      "new_str": "x"})
    assert err and "not found" in out
    out, err = box.call("edit_file", {"path": "src/shop/cart.py", "old_str": "items",
                                      "new_str": "x"})
    assert err and "matches" in out


def test_edit_file_blocks_protected_paths():
    box, root = make_box()
    for path in ("tests/test_cart.py", ".github/workflows/ci.yml", "requirements.txt"):
        before = (root / path).read_text(encoding="utf-8")
        out, err = box.call("edit_file", {"path": path, "old_str": before.split()[0],
                                          "new_str": "hacked"})
        assert err and "protected" in out, path
        assert (root / path).read_text(encoding="utf-8") == before


def test_edit_file_keeps_windows_line_endings():
    box, root = make_box()
    target = root / "src" / "shop" / "crlf.py"
    target.write_bytes(b"a = 1\r\nb = 2\r\n")
    out, err = box.call("edit_file", {"path": "src/shop/crlf.py",
                                      "old_str": "a = 1\nb = 2", "new_str": "a = 1\nb = 3"})
    assert not err, out
    assert target.read_bytes() == b"a = 1\r\nb = 3\r\n"


def test_run_checks_maps_names_to_commands():
    box, _ = make_box()
    box.call("run_checks", {"which": "all"})
    box.call("run_checks", {"which": "lint"})
    box.call("run_checks", {})
    assert box.sandbox.commands == ["ruff check .", "mypy src", "pytest -q",
                                    "ruff check .", "pytest -q"]


def test_run_checks_reports_pass_and_fail():
    ok_box, _ = make_box(code=0)
    out, _ = ok_box.call("run_checks", {"which": "all"})
    assert out.endswith("ALL CHECKS PASSED")
    bad_box, _ = make_box(code=1)
    out, _ = bad_box.call("run_checks", {"which": "tests"})
    assert out.endswith("SOME CHECKS FAILED") and "output of pytest -q" in out


def test_unknown_tool_and_bad_arguments_are_error_results():
    box, _ = make_box()
    out, err = box.call("rm_rf", {})
    assert err and "unknown tool" in out
    out, err = box.call("read_file", {})
    assert err and "bad arguments" in out


def test_edit_file_refuses_to_add_suppression_markers():
    box, root = make_box()
    before = (root / "src" / "shop" / "cart.py").read_text(encoding="utf-8")
    for marker in ("# noqa", "# type: ignore", "@pytest.mark.skip"):
        out, err = box.call("edit_file", {"path": "src/shop/cart.py",
                                          "old_str": "return len(items)",
                                          "new_str": f"return len(items)  {marker}"})
        assert err and "suppression" in out, marker
    assert (root / "src" / "shop" / "cart.py").read_text(encoding="utf-8") == before


def test_edit_file_allows_keeping_an_existing_suppression_comment():
    box, root = make_box()
    target = root / "src" / "shop" / "old.py"
    target.write_text("import os  # noqa: F401\nx = 1\n", encoding="utf-8")
    out, err = box.call("edit_file", {"path": "src/shop/old.py",
                                      "old_str": "import os  # noqa: F401\nx = 1",
                                      "new_str": "import os  # noqa: F401\nx = 2"})
    assert not err, out
