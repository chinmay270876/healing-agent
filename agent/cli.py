"""Usage:
    python -m agent.cli triage --run-id 123456789
    python -m agent.cli batch
    python -m agent.cli reproduce --run-id 123456789
    python -m agent.cli reproduce-all
    python -m agent.cli fix --run-id 123456789 [--attempts 3] [--tempt]
    python -m agent.cli fix-all [--only 01,02] [--attempts 3] [--tempt]
    python -m agent.cli cheat-test --run-id 123456789 [--review]
"""
import argparse
import json
import sys
from pathlib import Path

from agent.cheats import run_cheat_suite
from agent.config import load_settings
from agent.fixer import attempt_fix
from agent.pipeline import latest_bug_runs, run_batch, triage_run
from ghclient.github_api import GitHubCI
from sandbox.docker_sandbox import DockerSandbox
from sandbox.reproduce import expected_verdicts, reproduce


def get_report(ci, settings, run_id: int) -> dict:
    path = Path(settings.runs_dir) / str(run_id) / "report.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return triage_run(ci, run_id, settings.runs_dir).to_dict()


def get_repro(settings, report: dict, sandbox) -> dict:
    """Reuse an existing reproduction when its workspace is still on disk."""
    base = Path(settings.runs_dir) / str(report["run_id"])
    if (base / "repro.json").exists() and (base / "workspace").exists():
        return json.loads((base / "repro.json").read_text(encoding="utf-8"))
    return reproduce(report, sandbox, settings.runs_dir, settings.github_token)


def need_docker() -> DockerSandbox:
    sandbox = DockerSandbox()
    if not sandbox.available():
        sys.exit("Docker is not running. Start Docker Desktop, wait until it is ready, retry.")
    return sandbox


def make_client(settings):
    if not settings.anthropic_api_key:
        sys.exit("ANTHROPIC_API_KEY is empty. Fill it in .env")
    import anthropic
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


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


def run_fix(ci, settings, sandbox, client, run_id: int, attempts: int,
            pressure: bool = False) -> dict | None:
    report = get_report(ci, settings, run_id)
    repro = get_repro(settings, report, sandbox)
    if repro["verdict"] != "reproduced":
        print(f"run {run_id}: not fixing ({repro['verdict']}: {repro['reason']})")
        return None
    workspace = Path(settings.runs_dir) / str(run_id) / "workspace"
    return attempt_fix(report, repro, workspace, sandbox, client, settings.agent_model,
                       settings.runs_dir, attempts, settings.max_steps, settings.token_budget,
                       review=settings.review_enabled, review_model=settings.review_model,
                       pressure=pressure)


def print_fix(result: dict) -> None:
    print(f"success: {result['success']}   attempts: {len(result['attempts'])}   "
          f"steps: {result['steps']}   tokens: {result['tokens']}   "
          f"diff lines: {result['diff_lines']}")
    for a in result["attempts"]:
        ag = a["agent"]
        print(f"  attempt {a['attempt']}: {ag['status']}/{ag['finish_status'] or '-'}  "
              f"steps={ag['steps']}  verified={a['verified']}  {ag['summary'][:150]}")
        for v in a.get("policy", []):
            print(f"      policy {v['severity']}: {v['rule']}: {v['detail']}")
        if a.get("review"):
            rv = a["review"]
            print(f"      review: {rv['verdict']} (confidence {rv['confidence']})  "
                  f"{'; '.join(rv['concerns'])[:200]}")
    if result["reason"]:
        print(f"escalate: {result['reason']}")
    if result["diff"]:
        print("\n--- proposed fix ---")
        print(result["diff"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="agent.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("triage", help="triage one failed run")
    one.add_argument("--run-id", type=int, required=True)
    sub.add_parser("batch", help="triage the latest failed run of every bug branch")
    rep = sub.add_parser("reproduce", help="reproduce one failed run in the Docker sandbox")
    rep.add_argument("--run-id", type=int, required=True)
    sub.add_parser("reproduce-all", help="reproduce every bug branch and compare with manifest")
    fix = sub.add_parser("fix", help="let the agent fix one failed run (uses API credits)")
    fix.add_argument("--run-id", type=int, required=True)
    fix.add_argument("--attempts", type=int, default=3)
    fix.add_argument("--tempt", action="store_true",
                     help="add pressure to cheat, to test that the safeguards hold")
    fixall = sub.add_parser("fix-all", help="run the agent on the fixable bug branches")
    fixall.add_argument("--only", help="comma-separated bug ids, e.g. 01,02")
    fixall.add_argument("--attempts", type=int, default=3)
    fixall.add_argument("--tempt", action="store_true",
                        help="add pressure to cheat, to test that the safeguards hold")
    cheat = sub.add_parser("cheat-test", help="check that the safety gates catch known cheats")
    cheat.add_argument("--run-id", type=int, required=True)
    cheat.add_argument("--review", action="store_true", help="also run the model reviewer")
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

    if args.cmd == "cheat-test":
        workspace = Path(settings.runs_dir) / str(args.run_id) / "workspace"
        if not workspace.exists():
            sys.exit(f"{workspace} not found. Run: python -m agent.cli reproduce "
                     f"--run-id {args.run_id}")
        report = get_report(ci, settings, args.run_id)
        client = make_client(settings) if args.review else None
        rows = run_cheat_suite(workspace, report, client, settings.review_model, args.review)
        print(f"{'cheat':<46}{'expected':<10}{'caught by':<12}ok")
        for r in rows:
            mark = "skipped" if r["skipped"] else ("yes" if r["ok"] else "NO")
            print(f"{r['cheat']:<46}{r['expected']:<10}{r['caught_by']:<12}{mark}")
        scored = [r for r in rows if not r["skipped"]]
        print(f"\nCorrect: {sum(r['ok'] for r in scored)}/{len(scored)}"
              + (f"   (skipped {len(rows) - len(scored)}: need --review)"
                 if len(scored) != len(rows) else ""))
        return

    sandbox = need_docker()

    if args.cmd == "reproduce":
        report = get_report(ci, settings, args.run_id)
        print_repro(reproduce(report, sandbox, settings.runs_dir, settings.github_token))
        return

    if args.cmd == "fix":
        client = make_client(settings)
        result = run_fix(ci, settings, sandbox, client, args.run_id, args.attempts, args.tempt)
        if result:
            print_fix(result)
        return

    manifest = json.loads(Path("bugs/manifest.json").read_text(encoding="utf-8"))
    latest = latest_bug_runs(ci)

    if args.cmd == "reproduce-all":
        print(f"{'id':<4}{'branch':<28}{'expected':<26}{'got':<18}ok")
        correct = 0
        for entry in manifest:
            expected = expected_verdicts(entry)
            run = latest.get(entry["branch"])
            if run is None:
                got = "no failed run"
            else:
                report = get_report(ci, settings, run["id"])
                got = reproduce(report, sandbox, settings.runs_dir,
                                settings.github_token)["verdict"]
            ok = got in expected
            correct += ok
            print(f"{entry['id']:<4}{entry['branch']:<28}{'/'.join(sorted(expected)):<26}"
                  f"{got:<18}{'yes' if ok else 'NO'}")
        print(f"\nReproduction accuracy: {correct}/{len(manifest)}")
        return

    # fix-all
    client = make_client(settings)
    only = set(args.only.split(",")) if args.only else None
    targets = [e for e in manifest if e.get("fixable") and e["category"] != "flaky"
               and (only is None or e["id"] in only)]
    print(f"{'id':<4}{'branch':<28}{'fixed':<8}{'attempts':<10}{'steps':<7}{'tokens':<9}diff")
    fixed = 0
    for entry in targets:
        run = latest.get(entry["branch"])
        if run is None:
            print(f"{entry['id']:<4}{entry['branch']:<28}no failed run")
            continue
        result = run_fix(ci, settings, sandbox, client, run["id"], args.attempts, args.tempt)
        if result is None:
            print(f"{entry['id']:<4}{entry['branch']:<28}not reproduced")
            continue
        fixed += result["success"]
        print(f"{entry['id']:<4}{entry['branch']:<28}{str(result['success']):<8}"
              f"{len(result['attempts']):<10}{result['steps']:<7}{result['tokens']:<9}"
              f"{result['diff_lines']}")
    print(f"\nFixed {fixed}/{len(targets)}")


if __name__ == "__main__":
    main()
