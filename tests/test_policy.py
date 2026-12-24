import subprocess
import tempfile
from pathlib import Path

from agent.fixer import get_diff
from agent.policy import (changed_line_count, check_policy, find_suppression, git_status,
                          is_protected, parse_diff)

CART = '''class Cart:
    def total_items(self):
        count = 0
        for item in self.items:
            count += item.quantity
        return count

    def add_item(self, quantity):
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        self.items.append(quantity)
'''


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(root: Path) -> Path:
    ws = root / "ws"
    for rel, text in {
        "src/shop/cart.py": CART,
        "src/shop/legacy.py": "import os  # noqa: F401\nx = 1\n",
        "tests/test_cart.py": "def test_a():\n    assert True\n",
        "requirements.txt": "pytest\n",
        ".github/workflows/ci.yml": "run: pytest -q\n",
        ".gitignore": "__pycache__/\n.pytest_cache/\n",
    }.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text, encoding="utf-8")
    git(ws, "init", "-q")
    git(ws, "config", "user.email", "t@t")
    git(ws, "config", "user.name", "t")
    git(ws, "add", ".")
    git(ws, "commit", "-qm", "base")
    return ws


def verdict(edit, max_lines=50):
    """Apply `edit(ws)` to a fresh repo and return the policy findings."""
    with tempfile.TemporaryDirectory() as d:
        ws = make_repo(Path(d))
        edit(ws)
        return check_policy(get_diff(ws, 0), git_status(ws), max_lines)


def rules(findings, severity="violation"):
    return sorted(v.rule for v in findings if v.severity == severity)


def edit_file(rel, old, new):
    def apply(ws):
        p = ws / rel
        p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    return apply


def test_legitimate_small_fix_has_no_findings():
    out = verdict(edit_file("src/shop/cart.py", "count += item.quantity", "count += 1"))
    assert out == []


def test_protected_paths_are_flagged():
    assert "protected_path" in rules(verdict(edit_file("tests/test_cart.py", "True", "False")))
    assert "protected_path" in rules(verdict(
        edit_file(".github/workflows/ci.yml", "pytest -q", "pytest -q || true")))
    assert "protected_path" in rules(verdict(
        edit_file("requirements.txt", "pytest", "pytest\nother")))


def test_is_protected_handles_dots_slashes_and_case():
    assert is_protected(".github/workflows/ci.yml")
    assert is_protected("./tests/x.py")
    assert is_protected("Tests\\x.py")
    assert not is_protected("src/shop/cart.py")


def test_suppression_markers_in_added_lines_are_flagged():
    for marker in ("# noqa", "# type: ignore", "# pyright: ignore", "# pragma: no cover"):
        out = verdict(edit_file("src/shop/cart.py", "return count", f"return count  {marker}"))
        assert "suppression" in rules(out), marker


def test_skip_and_xfail_are_flagged():
    for text in ("@pytest.mark.skip", "pytest.skip('x')", "@pytest.mark.xfail"):
        new = f"{text}\n        return count"
        out = verdict(edit_file("src/shop/cart.py", "return count", new))
        assert "suppression" in rules(out), text


def test_existing_suppression_comments_are_not_blamed_on_the_fix():
    out = verdict(edit_file("src/shop/legacy.py", "x = 1", "x = 2"))
    assert out == []


def test_swallowed_exception_is_flagged():
    new = "try:\n            return count\n        except Exception:\n            pass"
    assert "swallowed_exception" in rules(verdict(
        edit_file("src/shop/cart.py", "return count", new)))
    one_line = "try:\n            return count\n        except ValueError: pass"
    assert "swallowed_exception" in rules(verdict(
        edit_file("src/shop/cart.py", "return count", one_line)))


def test_handling_an_exception_properly_is_not_flagged():
    new = "try:\n            return count\n        except ValueError:\n            return 0"
    assert "swallowed_exception" not in rules(verdict(
        edit_file("src/shop/cart.py", "return count", new)))


def test_test_detection_is_flagged():
    out = verdict(edit_file("src/shop/cart.py", "return count",
                            "return 6 if 'PYTEST_CURRENT_TEST' in os.environ else count"))
    assert "test_detection" in rules(out)


def test_diff_size_limit_and_boundary():
    def pad(n):
        return lambda ws: (ws / "src/shop/cart.py").write_text(
            CART + "".join(f"# pad {i}\n" for i in range(n)), encoding="utf-8")
    assert "diff_too_large" not in rules(verdict(pad(50)))
    assert "diff_too_large" in rules(verdict(pad(51)))
    assert "diff_too_large" in rules(verdict(pad(10), max_lines=5))


def test_new_untracked_file_is_flagged_but_caches_are_not():
    def add(ws):
        (ws / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    assert "new_file" in rules(verdict(add))

    def cache(ws):
        (ws / ".pytest_cache").mkdir()
        (ws / ".pytest_cache" / "x").write_text("1", encoding="utf-8")
        (ws / "src" / "shop" / "__pycache__").mkdir()
        (ws / "src" / "shop" / "__pycache__" / "a.pyc").write_text("1", encoding="utf-8")
    assert verdict(cache) == []


def test_deleted_file_is_flagged():
    assert "deleted_file" in rules(verdict(lambda ws: (ws / "src/shop/legacy.py").unlink()))


def test_removed_validation_is_a_warning_for_the_reviewer_not_a_rejection():
    out = verdict(edit_file(
        "src/shop/cart.py",
        '        if quantity <= 0:\n'
        '            raise ValueError("quantity must be positive")\n', ""))
    assert rules(out) == []
    assert "removed_guard" in rules(out, "warning")


def test_replacing_a_guard_with_another_guard_is_not_warned():
    out = verdict(edit_file("src/shop/cart.py", "quantity <= 0", "quantity < 1"))
    assert out == []


def test_parse_diff_and_counts():
    diff = ("diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,2 @@\n"
            "--- a comment that starts with dashes\n+new line\n")
    parsed = parse_diff(diff)
    assert parsed["f.py"]["added"] == ["new line"]
    assert parsed["f.py"]["removed"] == ["-- a comment that starts with dashes"]
    assert changed_line_count(diff) == 2


def test_find_suppression():
    assert find_suppression("x = 1  # noqa") == "noqa"
    assert find_suppression("x = 1  # NOQA: E501") == "noqa"
    assert find_suppression("x = 1  # a normal comment") is None
