"""Minimal read-only GitHub Actions client (needs Actions: read on the token)."""
import httpx


class GitHubCI:
    def __init__(self, repo: str, token: str) -> None:
        if not token:
            raise ValueError("GITHUB_TOKEN is empty. Fill it in .env")
        self.repo = repo
        self.client = httpx.Client(
            base_url="https://api.github.com",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30,
            follow_redirects=True,
        )

    def _get(self, path: str, **params):
        resp = self.client.get(path, params=params or None)
        resp.raise_for_status()
        return resp

    def get_run(self, run_id: int) -> dict:
        return self._get(f"/repos/{self.repo}/actions/runs/{run_id}").json()

    def get_jobs(self, run_id: int) -> list[dict]:
        data = self._get(f"/repos/{self.repo}/actions/runs/{run_id}/jobs", per_page=100)
        return data.json()["jobs"]

    def get_job_log(self, job_id: int) -> str:
        return self._get(f"/repos/{self.repo}/actions/jobs/{job_id}/logs").text

    def list_failed_runs(self, limit: int = 100) -> list[dict]:
        data = self._get(f"/repos/{self.repo}/actions/runs", status="failure", per_page=limit)
        return data.json()["workflow_runs"]
