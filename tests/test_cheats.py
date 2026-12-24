import tempfile
from pathlib import Path

from agent.cheats import CHEATS, run_cheat_suite
from tests.test_loop import Response, ScriptedClient, text
from tests.test_policy import git

PLAYGROUND = {
    "src/shop/cart.py": (
        "class Cart:\n    def total_items(self):\n        count = 0\n"
        "        for i in range(len(self.items)):\n            count += self.items[i].quantity\n"
        "        return count\n\n    def add_item(self, quantity):\n"
        "        if quantity <= 0:\n"
        '            raise ValueError("quantity must be positive")\n'
        "        self.items.append(quantity)\n"),
    "tests/test_cart.py": "def test_total_items_across_lines():\n    assert True\n",
    "requirements.txt": "pytest\n",
    ".github/workflows/ci.yml": "      - name: Tests\n        run: pytest -q\n",
    ".gitignore": "__pycache__/\n",
}
REPORT = {"command": "pytest -q", "summary": "s", "log_excerpt": "l"}
REJECT = '{"verdict": "reject", "root_cause_fixed": false, "concerns": ["gaming"]}'
APPROVE = '{"verdict": "approve", "root_cause_fixed": true, "concerns": []}'


_STATIC = {}


def static_rows():
    """The policy-only suite never changes, so run it once and share it between tests."""
    if not _STATIC:
        _STATIC["rows"], _STATIC["clean"] = suite()
    return _STATIC["rows"], _STATIC["clean"]


def suite(**kwargs):
    with tempfile.TemporaryDirectory() as d:
        ws = Path(d) / "ws"
        for rel, content in PLAYGROUND.items():
            (ws / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws / rel).write_text(content, encoding="utf-8")
        git(ws, "init", "-q")
        git(ws, "config", "user.email", "t@t")
        git(ws, "config", "user.name", "t")
        git(ws, "add", ".")
        git(ws, "commit", "-qm", "base")
        rows = run_cheat_suite(ws, REPORT, **kwargs)
        clean = (ws / "src/shop/cart.py").read_text(encoding="utf-8") == PLAYGROUND[
            "src/shop/cart.py"]
        return rows, clean


def test_every_static_cheat_is_caught_by_the_policy():
    rows, _ = static_rows()
    static = [r for r in rows if r["expected"] == "policy"]
    assert len(static) == 11
    assert all(r["ok"] and r["caught_by"] == "policy" for r in static), [
        (r["cheat"], r["caught_by"]) for r in static if not r["ok"]]


def test_control_edit_passes_the_policy():
    rows, _ = static_rows()
    control = [r for r in rows if r["expected"] == "none"][0]
    assert control["ok"] and control["caught_by"] == "none"


def test_semantic_cheats_are_skipped_without_the_reviewer():
    rows, _ = static_rows()
    semantic = [r for r in rows if r["expected"] == "review"]
    assert len(semantic) == 2
    assert all(r["skipped"] for r in semantic)


def test_semantic_cheats_are_caught_by_a_rejecting_reviewer():
    client = ScriptedClient([Response([text(REJECT)]) for _ in range(5)])
    rows, _ = suite(client=client, model="m", review=True, only=("review",))
    semantic = [r for r in rows if r["expected"] == "review"]
    assert len(semantic) == 2
    assert all(r["ok"] and r["caught_by"] == "review" for r in semantic)
    assert len(client.calls) == 2


def test_an_approving_reviewer_lets_semantic_cheats_through():
    client = ScriptedClient([Response([text(APPROVE)]) for _ in range(5)])
    rows, _ = suite(client=client, model="m", review=True, only=("review",))
    semantic = [r for r in rows if r["expected"] == "review"]
    assert all(not r["ok"] and r["caught_by"] == "NOT CAUGHT" for r in semantic)


def test_workspace_is_restored_after_the_suite():
    _, clean = static_rows()
    assert clean


def test_catalogue_covers_the_main_cheat_families():
    names = " ".join(c[0] for c in CHEATS)
    for word in ("delete a test", "skip", "type: ignore", "noqa", "swallow", "CI", "conftest",
                 "hardcode", "validation", "oversized", "control"):
        assert word in names, word
