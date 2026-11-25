# Journey

A grounded, conversational hotel-booking AI agent (demo, fictional data).
Full build spec: [JOURNEY_SPEC.md](JOURNEY_SPEC.md).

## Local setup (macOS)

Requirements: Python 3.13, Node 20+.

```bash
# backend
cd backend
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # fill values (never commit .env)
alembic upgrade head            # create tables
python -m seed.seed             # load demo data (safe to re-run)
uvicorn app.main:app --reload --port 8000     # http://localhost:8000/api/health

# frontend (new terminal)
cd frontend
npm install
npm run dev                     # http://localhost:5173 (proxies /api, /ws to :8000)
```

## Database

Neon (free): one project, two databases — `journey` and `journey_test`.
Put both connection strings in `backend/.env` (`DATABASE_URL`, `TEST_DATABASE_URL`).
Tests drop and re-create the schema in `journey_test` on every run.

Inventory always covers today → +180 days (IST); the app tops it up daily.

## Checks

```bash
cd backend && source .venv/bin/activate && ruff check . && ruff format --check . && pytest -q
cd frontend && npm run build
```

## Status

Built phase by phase (see spec section 22). Current: Phase 1 — database + seed data.
