"""Usage:
    python -m agent.cli triage --run-id 123456789
    python -m agent.cli batch
"""
import argparse
import json

from agent.config import load_settings
from agent.pipeline import run_batch, triage_run
from ghclient.github_api import GitHubCI


def main() -> None:
    parser = argparse.ArgumentParser(prog="agent.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("triage", help="triage one failed run")
    one.add_argument("--run-id", type=int, required=True)
    sub.add_parser("batch", help="triage the latest failed run of every bug branch")
    parser.add_argument("--repo", help="owner/name (default: TARGET_REPO from .env)")
    args = parser.parse_args()

    settings = load_settings()
    ci = GitHubCI(args.repo or settings.target_repo, settings.github_token)

    if args.cmd == "triage":
        report = triage_run(ci, args.run_id, settings.runs_dir)
        print(json.dumps(report.to_dict(), indent=2))
        return

    rows = run_batch(ci, "bugs/manifest.json", settings.runs_dir)
    print(f"{'id':<4}{'branch':<28}{'expected':<14}{'got':<14}ok")
    for bug_id, branch, expected, got, ok in rows:
        print(f"{bug_id:<4}{branch:<28}{expected:<14}{got:<14}{'yes' if ok else 'NO'}")
    correct = sum(1 for r in rows if r[4])
    print(f"\nTriage accuracy: {correct}/{len(rows)}")


if __name__ == "__main__":
    main()
