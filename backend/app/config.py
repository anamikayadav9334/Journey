"""App settings, loaded from environment / backend/.env (section 5)."""

from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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
    test_database_url: str = ""

    gemini_api_key: str = ""
    llm_model_understand: str = ""
    llm_model_respond: str = ""
    llm_model_vision: str = ""
    llm_model_fallback: str = ""
    llm_rpm_understand: int = 10
    llm_rpm_respond: int = 10
    llm_rpm_vision: int = 10
    daily_token_budget: int = 200_000
    llm_call_timeout_s: float = 18.0  # free-tier Gemini often takes 8-16 s under load
    llm_thinking_budget: int = 0  # 0 = minimal reasoning (fast); -1 = model default

    admin_passcode: str = ""
    ip_hash_secret: str = ""  # optional; random per process if empty (raw IPs never stored)
    staff_name: str = "Priya from Journey"
    pexels_api_key: str = ""  # Pexels paused new keys (2026-11); Pixabay is used instead
    pixabay_api_key: str = ""

    tax_rate_pct: int = 12
    hold_ttl_hours: int = 24
    quote_ttl_min: int = 30
    tool_timeout_s: float = 3.0
    session_cap: int = 5
    session_idle_close_min: int = 15
    queue_max_wait_s: int = 10
    turn_timeout_s: int = 35
    image_turn_timeout_s: int = 40  # photo turns: vision on the free tier takes 5-20 s+
    log_retention_days: int = 30

    timezone: str = "Asia/Kolkata"


def normalize_db_url(url: str) -> str:
    """Accept a Neon/libpq URL as pasted and make it asyncpg-friendly.

    postgres:// or postgresql:// -> postgresql+asyncpg://
    sslmode=require -> ssl=require ; channel_binding dropped (asyncpg doesn't take it).
    """
    if not url:
        return url
    # Forgive common paste mistakes: spaces/newlines, quotes, a "DATABASE_URL=" prefix,
    # or Neon's "psql '<url>'" snippet.
    url = url.strip()
    if url.startswith("DATABASE_URL="):
        url = url[len("DATABASE_URL=") :].strip()
    if url.startswith("psql "):
        url = url[len("psql ") :].strip()
    url = url.strip("'\"").strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix) :]
    parts = urlsplit(url)
    query = []
    for k, v in parse_qsl(parts.query):
        if k == "sslmode":
            query.append(("ssl", v))
        elif k != "channel_binding":
            query.append((k, v))
    return urlunsplit(parts._replace(query=urlencode(query)))


@lru_cache
def get_settings() -> Settings:
    return Settings()
