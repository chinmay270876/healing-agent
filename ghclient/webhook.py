"""FastAPI webhook: triage every failed CI run as soon as GitHub reports it.

Run:  uvicorn ghclient.webhook:app --port 8000
"""
import hashlib
import hmac
import json
import logging

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from agent.config import load_settings
from agent.pipeline import triage_run
from ghclient.github_api import GitHubCI

log = logging.getLogger("webhook")
logging.basicConfig(level=logging.INFO)
app = FastAPI()
seen: set[tuple[int, int]] = set()


def valid_signature(secret: str, body: bytes, header: str) -> bool:
    if not secret or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def handle_run(repo: str, run_id: int) -> None:
    settings = load_settings()
    try:
        report = triage_run(GitHubCI(repo, settings.github_token), run_id, settings.runs_dir)
        log.info("run %s: %s fixable=%s | %s", run_id, report.category, report.fixable,
                 report.summary)
    except Exception:
        log.exception("triage failed for run %s", run_id)


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/webhook")
async def webhook(
    request: Request,
    background: BackgroundTasks,
    x_github_event: str = Header(default=""),
    x_hub_signature_256: str = Header(default=""),
) -> dict:
    body = await request.body()
    if not valid_signature(load_settings().webhook_secret, body, x_hub_signature_256):
        raise HTTPException(status_code=401, detail="bad signature")
    if x_github_event != "workflow_run":
        return {"ignored": x_github_event}

    payload = json.loads(body)
    run = payload["workflow_run"]
    if payload.get("action") != "completed" or run.get("conclusion") != "failure":
        return {"ignored": "not a completed failure"}
    if run.get("head_branch", "").startswith("agent/"):
        return {"ignored": "agent's own branch"}  # prevents fix-the-fix loops

    key = (run["id"], run.get("run_attempt", 1))
    if key in seen:
        return {"ignored": "duplicate"}
    seen.add(key)
    background.add_task(handle_run, payload["repository"]["full_name"], run["id"])
    return {"accepted": run["id"]}
