"""Public REST API (prefix /api)."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    # DB check is added in Phase 1 once app/db.py exists.
    return {"status": "ok", "db": "skipped"}
