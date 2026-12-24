import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    github_token: str
    anthropic_api_key: str
    target_repo: str
    webhook_secret: str
    runs_dir: str
    agent_model: str
    max_steps: int
    token_budget: int
    review_enabled: bool
    review_model: str


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        github_token=os.getenv("GITHUB_TOKEN", ""),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        target_repo=os.getenv("TARGET_REPO", "chinmay270876/playground-app"),
        webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
        runs_dir=os.getenv("RUNS_DIR", "runs"),
        agent_model=os.getenv("AGENT_MODEL", "claude-sonnet-5-5"),
        max_steps=int(os.getenv("AGENT_MAX_STEPS", "15")),
        token_budget=int(os.getenv("AGENT_TOKEN_BUDGET", "150000")),
        review_enabled=os.getenv("AGENT_REVIEW", "1") not in ("0", "false", "False", ""),
        review_model=os.getenv("AGENT_REVIEW_MODEL", "") or os.getenv("AGENT_MODEL",
                                                                      "claude-sonnet-5-5"),
    )
