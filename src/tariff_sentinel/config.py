"""Settings read from environment variables (and an optional .env file) with safe defaults.

Nothing here requires an API key. Every optional integration is off by default.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]
RULES_DIR = ROOT / "rules"
DATA_DIR = ROOT / "data"
FIXTURES_DIR = DATA_DIR / "fixtures"
SYNTHETIC_DIR = DATA_DIR / "synthetic"
SNAPSHOT_DIR = DATA_DIR / "snapshots"
CACHE_DIR = DATA_DIR / "cache"
EVALS_DIR = ROOT / "evals"
DOCS_DIR = ROOT / "docs"

DISCLAIMER = (
    "Estimates for planning only. Classification and duty must be confirmed with a "
    "licensed customs broker or your trade compliance team."
)


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_file, override=False)
    except ImportError:  # pragma: no cover - python-dotenv is a core dependency
        pass


class Settings(BaseModel):
    db_path: Path
    run_date: date
    offline: bool
    llm_provider: str
    ollama_host: str
    ollama_model: str
    gemini_api_key: str
    gemini_model: str
    log_level: str

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key)


def get_settings() -> Settings:
    _load_dotenv()
    env = os.environ
    db = env.get("TS_DB_PATH") or str(DATA_DIR / "tariff_sentinel.duckdb")
    run_date_s = env.get("TS_RUN_DATE") or ""
    run_date = date.fromisoformat(run_date_s) if run_date_s else date.today()
    return Settings(
        db_path=Path(db),
        run_date=run_date,
        offline=(env.get("TS_OFFLINE") or "0").strip() in {"1", "true", "yes"},
        llm_provider=(env.get("TS_LLM_PROVIDER") or "none").strip().lower(),
        ollama_host=env.get("OLLAMA_HOST") or "http://localhost:11434",
        ollama_model=env.get("OLLAMA_MODEL") or "llama3.1:8b",
        gemini_api_key=env.get("GEMINI_API_KEY") or "",
        gemini_model=env.get("GEMINI_MODEL") or "gemini-2.0-flash",
        log_level=(env.get("TS_LOG_LEVEL") or "INFO").upper(),
    )


# The demo dataset and golden tests are pinned to this date so results are reproducible.
DEMO_RUN_DATE = date(2026, 12, 14)
