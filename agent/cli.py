"""Usage:
    python -m agent.cli triage --run-id 123456789
    python -m agent.cli batch
    python -m agent.cli reproduce --run-id 123456789
    python -m agent.cli reproduce-all
"""
import argparse
import json
import sys
from pathlib import Path

from agent.config import load_settings
from agent.pipeline import latest_bug_runs, run_batch, triage_run
from ghclient.github_api import GitHubCI
from sandbox.docker_sandbox import DockerSandbox
from sandbox.reproduce import expected_verdicts, reproduce


def get_report(ci, settings, run_id: int) -> dict:
    path = Path(settings.runs_dir) / str(run_id) / "report.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return triage_run(ci, run_id, settings.runs_dir).to_dict()


def need_docker() -> DockerSandbox:
    sandbox = DockerSandbox()
    if not sandbox.available():
        sys.exit("Docker is not running. Start Docker Desktop, wait until it is ready, retry.")
    return sandbox


def print_repro(result: dict) -> None:
    codes = [a["exit_code"] for a in result["attempts"]]
    print(f"verdict:  {result['verdict']}  (escalate={result['escalate']})")
    print(f"command:  {result['command']}")
    print(f"attempts: {codes}")
    if result["reason"]:
        print(f"reason:   {result['reason']}")
    if result["failure_output"]:
        print("\n--- failure output (tail) ---")
        print(result["failure_output"][-1500:])


def main() -> None:
    parser = argparse.ArgumentParser(prog="agent.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("triage", help="triage one failed run")
    one.add_argument("--run-id", type=int, required=True)
    sub.add_parser("batch", help="triage the latest failed run of every bug branch")
    rep = sub.add_parser("reproduce", help="reproduce one failed run in the Docker sandbox")
    rep.add_argument("--run-id", type=int, required=True)
    sub.add_parser("reproduce-all", help="reproduce every bug branch and compare with manifest")
    parser.add_argument("--repo", help="owner/name (default: TARGET_REPO from .env)")
    args = parser.parse_args()

    settings = load_settings()
    ci = GitHubCI(args.repo or settings.target_repo, settings.github_token)

    if args.cmd == "triage":
        print(json.dumps(triage_run(ci, args.run_id, settings.runs_dir).to_dict(), indent=2))
        return

    if args.cmd == "batch":
        rows = run_batch(ci, "bugs/manifest.json", settings.runs_dir)
        print(f"{'id':<4}{'branch':<28}{'expected':<14}{'got':<14}ok")
        for bug_id, branch, expected, got, ok in rows:
            print(f"{bug_id:<4}{branch:<28}{expected:<14}{got:<14}{'yes' if ok else 'NO'}")
        print(f"\nTriage accuracy: {sum(1 for r in rows if r[4])}/{len(rows)}")
        return

    sandbox = need_docker()

    if args.cmd == "reproduce":
        report = get_report(ci, settings, args.run_id)
        print_repro(reproduce(report, sandbox, settings.runs_dir, settings.github_token))
        return

    manifest = json.loads(Path("bugs/manifest.json").read_text(encoding="utf-8"))
    latest = latest_bug_runs(ci)
    print(f"{'id':<4}{'branch':<28}{'expected':<26}{'got':<18}ok")
    correct = 0
    for entry in manifest:
        expected = expected_verdicts(entry)
        run = latest.get(entry["branch"])
        if run is None:
            got = "no failed run"
        else:
            report = get_report(ci, settings, run["id"])
            got = reproduce(report, sandbox, settings.runs_dir, settings.github_token)["verdict"]
        ok = got in expected
        correct += ok
        print(f"{entry['id']:<4}{entry['branch']:<28}{'/'.join(sorted(expected)):<26}"
              f"{got:<18}{'yes' if ok else 'NO'}")
    print(f"\nReproduction accuracy: {correct}/{len(manifest)}")


if __name__ == "__main__":
    main()
