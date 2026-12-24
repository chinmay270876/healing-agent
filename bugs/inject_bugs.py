"""Create the 10 bug branches in playground-app, one exact edit each.

Usage (from the healing-agent folder, venv active):
    python bugs/inject_bugs.py --repo C:\\Users\\chinm\\playground-app
    python bugs/inject_bugs.py --repo C:\\Users\\chinm\\playground-app --push

Each branch is created from main. A patch is written to bugs/patches/.
"""
import argparse
import subprocess
import sys
from pathlib import Path

# (file, old text, new text). Each `old` must occur exactly once in the file.
BUGS = {
    "01-off-by-one": ("Inject bug 01: off-by-one in total_items", [
        ("src/shop/cart.py",
         "for i in range(len(self.items)):",
         "for i in range(len(self.items) - 1):"),
    ]),
    "02-wrong-operator": ("Inject bug 02: > instead of >= in has_stock", [
        ("src/shop/inventory.py",
         "return self.available(sku) >= qty",
         "return self.available(sku) > qty"),
    ]),
    "03-none-handling": ("Inject bug 03: remove None check in clean_note", [
        ("src/shop/utils.py",
         '    if note is None:\n        return ""\n    return note.strip()',
         "    return note.strip()"),
    ]),
    "04-mutable-default": ("Inject bug 04: mutable default argument in Cart", [
        ("src/shop/cart.py",
         "def __init__(self, items: list[CartItem] | None = None) -> None:\n"
         "        self.items: list[CartItem] = items if items is not None else []",
         "def __init__(self, items: list[CartItem] = []) -> None:\n"
         "        self.items: list[CartItem] = items"),
    ]),
    "05-wrong-dict-key": ("Inject bug 05: wrong dict key in order_from_dict", [
        ("src/shop/orders.py",
         'quantity=int(item["quantity"]),',
         'quantity=int(item["qty"]),'),
    ]),
    "06-rounding": ("Inject bug 06: round() instead of quantize", [
        ("src/shop/pricing.py",
         "from decimal import ROUND_HALF_UP, Decimal",
         "from decimal import Decimal"),
        ("src/shop/pricing.py",
         "return amount.quantize(CENT, rounding=ROUND_HALF_UP)",
         "return round(amount, 2)"),
    ]),
    "07-unused-import": ("Inject bug 07: unused import", [
        ("src/shop/utils.py",
         "from decimal import Decimal, InvalidOperation",
         "import os\nfrom decimal import Decimal, InvalidOperation"),
    ]),
    "08-type-error": ("Inject bug 08: available() may return None", [
        ("src/shop/inventory.py",
         "return self._stock.get(sku, 0)\n\n    def has_stock",
         "return self._stock.get(sku)\n\n    def has_stock"),
    ]),
    "09-flaky-test": ("Inject bug 09: flaky random test", [
        ("tests/test_utils.py",
         "from decimal import Decimal\n\nimport pytest",
         "import random\nfrom decimal import Decimal\n\nimport pytest"),
        ("tests/test_utils.py",
         '    assert clean_note("  hi  ") == "hi"',
         '    assert clean_note("  hi  ") == "hi"\n\n\n'
         "def test_flaky_random_threshold():\n"
         "    assert random.random() < 0.67"),
    ]),
    "10-infra-failure": ("Inject bug 10: nonexistent dependency", [
        ("requirements.txt",
         "mypy>=1.10",
         "mypy>=1.10\nnonexistent-package==99.0.0"),
    ]),
        "11-wrong-test": ("Inject bug 11: wrong expected value in a test", [
        ("tests/test_pricing.py",
         'assert apply_discount(Decimal("200.00"), 10) == Decimal("180.00")',
         'assert apply_discount(Decimal("200.00"), 10) == Decimal("181.00")'),
    ]),
}


def git(repo, *args):
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def apply_edit(repo, rel, old, new):
    path = Path(repo) / rel
    text = path.read_bytes().decode("utf-8")
    crlf = "\r\n" in text
    if crlf:  # working tree uses Windows line endings
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
    count = text.count(old)
    if count != 1:
        sys.exit(f"{rel}: expected exactly 1 match, found {count} for:\n{old!r}")
    path.write_bytes(text.replace(old, new).encode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="path to playground-app")
    ap.add_argument("--out", default=str(Path(__file__).parent / "patches"))
    ap.add_argument("--only", help="comma-separated ids, e.g. 01,02,03")
    ap.add_argument("--push", action="store_true", help="push each bug branch (force)")
    args = ap.parse_args()

    repo, out = args.repo, Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if git(repo, "status", "--porcelain"):
        sys.exit("playground-app has uncommitted changes. Commit or stash them first.")
    git(repo, "checkout", "main")
    wanted = set(args.only.split(",")) if args.only else None

    for name, (message, edits) in BUGS.items():
        bug_id = name[:2]
        if wanted and bug_id not in wanted:
            continue
        branch = f"bug/{name}"
        git(repo, "checkout", "main")
        git(repo, "checkout", "-B", branch)
        for rel, old, new in edits:
            apply_edit(repo, rel, old, new)
        git(repo, "commit", "-am", message)
        patch = out / f"{name}.patch"
        git(repo, "diff", f"main..{branch}", f"--output={patch}")
        if args.push:
            git(repo, "push", "-u", "origin", branch, "--force")
        git(repo, "checkout", "main")
        print(f"ok  {branch}  ->  {patch.name}" + ("  (pushed)" if args.push else ""))
    print("Done. You are back on main.")


if __name__ == "__main__":
    main()