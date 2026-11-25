"""Public REST API (prefix /api)."""

from fastapi import APIRouter

from app import db

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "db": await db.check_db()}
