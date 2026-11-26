"""Guest photo uploads (section 14): JPEG/PNG/WebP only, <= 4 MB, max 5 per session.
Every image is re-encoded with Pillow, which drops EXIF (GPS, camera) and anything else
hidden in the file. The type is detected from the bytes, never trusted from headers."""

import io
import uuid
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.errors import ApiError
from app.config import BACKEND_DIR
from app.models import Image as ImageRow
from app.models import Session

UPLOAD_DIR = BACKEND_DIR / "static" / "uploads"
MAX_BYTES = 4 * 1024 * 1024
MAX_PER_SESSION = 5
MAX_SIDE = 1600
ALLOWED = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
Image.MAX_IMAGE_PIXELS = 40_000_000  # refuse decompression bombs


def reencode(raw: bytes) -> tuple[bytes, str]:
    """-> (clean JPEG bytes, original mime). Raises ApiError(VALIDATION) on bad input."""
    if len(raw) > MAX_BYTES:
        raise ApiError("VALIDATION", "Photos can be up to 4 MB.")
    try:
        probe = Image.open(io.BytesIO(raw))
        fmt = probe.format
        probe.verify()
        img = Image.open(io.BytesIO(raw))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, SyntaxError):
        raise ApiError("VALIDATION", "That file isn't a photo we can read.") from None
    if fmt not in ALLOWED:
        raise ApiError("VALIDATION", "Please send a JPEG, PNG or WebP photo.")
    img = img.convert("RGB")  # new pixel buffer: no EXIF, no ICC tricks, no alpha
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue(), ALLOWED[fmt]


async def save_upload(
    sm: async_sessionmaker[AsyncSession],
    session_id: uuid.UUID,
    raw: bytes,
    upload_dir: Path = UPLOAD_DIR,
) -> dict:
    clean, _orig = reencode(raw)
    async with sm() as s, s.begin():
        if await s.get(Session, session_id) is None:
            raise ApiError("NOT_FOUND", "Chat session not found.")
        n = await s.scalar(
            select(func.count()).select_from(ImageRow).where(ImageRow.session_id == session_id)
        )
        if n >= MAX_PER_SESSION:
            raise ApiError("RATE_LIMITED", f"Up to {MAX_PER_SESSION} photos per chat.")
        image_id = uuid.uuid4()
        rel = f"{session_id}/{image_id}.jpg"
        dest = upload_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(clean)
        s.add(
            ImageRow(
                id=image_id, session_id=session_id, path=rel, mime="image/jpeg", bytes=len(clean)
            )
        )
    return {"image_id": str(image_id), "url": f"/static/uploads/{rel}", "bytes": len(clean)}


def image_path(rel: str, upload_dir: Path = UPLOAD_DIR) -> Path:
    p = (upload_dir / rel).resolve()
    if not p.is_relative_to(upload_dir.resolve()):
        raise ApiError("VALIDATION", "Bad image path.")
    return p
