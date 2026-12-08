from app.config import Settings


def test_defaults(monkeypatch):
    for k in ("TAX_RATE_PCT", "SESSION_CAP", "QUEUE_MAX_WAIT_S", "HOLD_TTL_HOURS"):
        monkeypatch.delenv(k, raising=False)
    s = Settings(_env_file=None)
    assert s.tax_rate_pct == 12
    assert s.session_cap == 5
    assert s.queue_max_wait_s == 10
    assert s.hold_ttl_hours == 24
    assert s.timezone == "Asia/Kolkata"


def test_env_override(monkeypatch):
    monkeypatch.setenv("SESSION_CAP", "3")
    assert Settings(_env_file=None).session_cap == 3


def test_env_example_parses():
    from app.config import BACKEND_DIR

    s = Settings(_env_file=BACKEND_DIR / ".env.example")
    assert s.llm_rpm_respond == 10
    assert s.gemini_api_key == ""


def test_normalize_neon_url():
    from app.config import normalize_db_url

    raw = "postgresql://u:p@ep-x-pooler.neon.tech/journey?sslmode=require&channel_binding=require"
    assert (
        normalize_db_url(raw)
        == "postgresql+asyncpg://u:p@ep-x-pooler.neon.tech/journey?ssl=require"
    )
    assert normalize_db_url("postgres://u@h/db").startswith("postgresql+asyncpg://")
    ok = "postgresql+asyncpg://u@h/db?ssl=require"
    assert normalize_db_url(ok) == ok
    assert normalize_db_url("") == ""


def test_engine_pooler_settings():
    from app.db import asyncpg_connect_args

    pooled = asyncpg_connect_args("postgresql+asyncpg://u:p@ep-x-pooler.aws.neon.tech/db")
    direct = asyncpg_connect_args("postgresql+asyncpg://u:p@ep-x.aws.neon.tech/db")
    assert pooled["statement_cache_size"] == 0 and "prepared_statement_name_func" in pooled
    assert direct == {}


def test_normalize_db_url_forgives_paste_mistakes():
    from app.config import normalize_db_url

    base = "postgresql://u:p@ep-x-pooler.us-west-2.aws.neon.tech/journey_prod?sslmode=require&channel_binding=require"
    want = "postgresql+asyncpg://u:p@ep-x-pooler.us-west-2.aws.neon.tech/journey_prod?ssl=require"
    for pasted in (
        base,
        f"  {base}\n",
        f'"{base}"',
        f"'{base}'",
        f"DATABASE_URL={base}",
        f"psql '{base}'",
    ):
        assert normalize_db_url(pasted) == want, pasted
