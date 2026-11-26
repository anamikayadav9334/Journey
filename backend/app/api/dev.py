"""Development-only photo review (section 25): contact sheet + Reject -> re-pick.
Disabled when APP_ENV=production."""

import asyncio
import json

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.errors import ApiError
from app.api.state import AppState, get_state
from scripts.fetch_photos import PHOTOS_JSON, Fetcher
from seed.seed import apply_photos

router = APIRouter()


def _dev_only(st: AppState = Depends(get_state)) -> AppState:
    if st.services.settings.app_env == "production":
        raise ApiError("NOT_FOUND", "Not found.")
    return st


@router.get("/photos")
async def list_photos(st: AppState = Depends(_dev_only)) -> dict:
    photos = json.loads(PHOTOS_JSON.read_text()) if PHOTOS_JSON.exists() else {}
    return {"photos": [{**p, "url": f"/static/properties/{p['file']}"} for p in photos.values()]}


class RejectIn(BaseModel):
    file: str  # "<slug>/<name>.webp"


@router.post("/photos/reject")
async def reject_photo(body: RejectIn, st: AppState = Depends(_dev_only)) -> dict:
    key = st.services.settings.pixabay_api_key
    if not key:
        raise ApiError("VALIDATION", "PIXABAY_API_KEY is not set.")

    def work() -> dict | None:
        with httpx.Client(headers={"User-Agent": "journey-demo/1.0"}) as client:
            f = Fetcher(client, key)
            if body.file not in f.photos:
                raise ApiError("NOT_FOUND", "Unknown photo.")
            entry = f.reject(body.file)
            f.save()
            return entry

    entry = await asyncio.to_thread(work)
    async with st.services.sm() as s, s.begin():
        await apply_photos(s)
    st.services.catalog.invalidate()
    if entry is None:
        return {"replaced": False, "file": body.file}
    return {
        "replaced": True,
        **entry,
        "url": f"/static/properties/{entry['file']}?v={entry['pixabay_id']}",
    }
