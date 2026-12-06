"""Runtime configuration, read from environment (and an optional .env file)."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Haiku: ~$0.01 per full plan vs ~$0.28 for Sonnet, with 100% plan success and
# 90% first-pass validity in the evals (evals/results/2026-11-19/summary.md).
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"

# Repo root in a checkout, /app in the container (code stays at <root>/src).
ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str
    model: str
    db_path: Path
    log_path: Path
    cache_dir: Path
    # Postgres when set (password via PGPASSWORD, not the URL); SQLite otherwise.
    database_url: str
    seed_demo: bool
    seed_file: Path


def get_settings() -> Settings:
    data_dir = Path(os.environ.get("PM_DATA_DIR", ".pm-agent"))
    return Settings(
        api_key=os.environ.get("OPENROUTER_API_KEY", ""),
        base_url=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        model=os.environ.get("PM_MODEL", DEFAULT_MODEL),
        db_path=Path(os.environ.get("PM_DB", data_dir / "pm.db")),
        log_path=Path(os.environ.get("PM_LLM_LOG", data_dir / "llm_calls.jsonl")),
        cache_dir=data_dir / "cache",
        database_url=os.environ.get("DATABASE_URL", ""),
        seed_demo=os.environ.get("PM_SEED_DEMO") == "1",
        seed_file=Path(os.environ.get("PM_SEED_FILE",
                                      ROOT / "examples" / "campus_events_project.json")),
    )
