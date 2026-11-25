"""App settings, loaded from environment / backend/.env (section 5)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str = ""

    gemini_api_key: str = ""
    llm_model_understand: str = ""
    llm_model_respond: str = ""
    llm_model_vision: str = ""
    llm_model_fallback: str = ""
    llm_rpm_understand: int = 10
    llm_rpm_respond: int = 10
    llm_rpm_vision: int = 10
    daily_token_budget: int = 200_000

    admin_passcode: str = ""
    pexels_api_key: str = ""

    tax_rate_pct: int = 12
    hold_ttl_hours: int = 24
    session_cap: int = 5
    session_idle_close_min: int = 15
    queue_max_wait_s: int = 10
    turn_timeout_s: int = 12
    log_retention_days: int = 30

    timezone: str = "Asia/Kolkata"


@lru_cache
def get_settings() -> Settings:
    return Settings()
