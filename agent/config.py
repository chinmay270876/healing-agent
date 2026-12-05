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


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        github_token=os.getenv("GITHUB_TOKEN", ""),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        target_repo=os.getenv("TARGET_REPO", "chinmay270876/playground-app"),
        webhook_secret=os.getenv("WEBHOOK_SECRET", ""),
        runs_dir=os.getenv("RUNS_DIR", "runs"),
    )
