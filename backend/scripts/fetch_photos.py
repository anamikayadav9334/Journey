"""Download curated stock photos from Pixabay -> local WebP + credits (spec section 25,
with Pixabay instead of Pexels: Pexels paused new API keys; owner-approved).

    python -m scripts.fetch_photos                 # fill every missing slot
    python -m scripts.fetch_photos --only casa-azul-villas
    python -m scripts.fetch_photos --replace casa-azul-villas/hero.webp   # re-pick one

Rules: photos are stored locally (never hotlinked), credited, landscape, safe-search;
rejected Pixabay ids (seed/data/photos_rejected.json) are never picked again.
"""

import argparse
import io
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image

from app.config import BACKEND_DIR, get_settings

API = "https://pixabay.com/api/"
OUT_DIR = BACKEND_DIR / "static" / "properties"
DATA_DIR = BACKEND_DIR / "seed" / "data"
PHOTOS_JSON = DATA_DIR / "photos.json"
REJECTED_JSON = DATA_DIR / "photos_rejected.json"
CREDITS_MD = OUT_DIR / "CREDITS.md"
WIDTH = 1200
WEBP_QUALITY = 72
GALLERY = 4  # + 1 hero = 5 per property
PACE_S = 1.0  # between image downloads (be polite to the CDN)

# Curated queries (generic, no brands). First query for the hero, the rest for the gallery.
PROPERTY_QUERIES: dict[str, list[str]] = {
    "casa-azul-villas": [
        "villa private pool tropical",
        "villa garden pool",
        "bedroom villa interior",
        "tropical garden",
        "beach goa",
    ],
    "palm-shade-villa": [
        "villa palm trees pool",
        "plunge pool garden",
        "courtyard house tropical",
        "bedroom interior wooden",
        "palm trees garden",
    ],
    "sea-breeze-cottages": [
        "beach hut",
        "beach cottage sea",
        "palm beach sunset",
        "hammock beach",
        "sea view terrace",
    ],
    "haveli-rajwada": [
        "udaipur palace",
        "heritage haveli",
        "lake pichola",
        "rajasthan architecture",
        "jharokha window",
    ],
    "pine-crest-lodge": [
        "mountain wooden cabin",
        "manali mountains",
        "pine forest snow",
        "wooden cabin interior",
        "himalaya valley",
    ],
    "backwater-bliss": [
        "kerala houseboat",
        "kerala backwaters",
        "houseboat interior",
        "backwaters sunset",
        "coconut trees lake",
    ],
}
ROOM_QUERIES: dict[str, str] = {
    "casa-azul-villas/private-pool-villa": "villa private pool",
    "casa-azul-villas/garden-suite": "hotel suite garden view",
    "casa-azul-villas/family-pool-villa": "large villa swimming pool",
    "palm-shade-villa/pool-cottage": "cottage plunge pool",
    "palm-shade-villa/courtyard-room": "bedroom courtyard",
    "sea-breeze-cottages/beach-hut": "beach hut interior",
    "sea-breeze-cottages/sea-view-cottage": "room sea view",
    "sea-breeze-cottages/family-cottage": "cottage family room",
    "haveli-rajwada/heritage-room": "heritage hotel room india",
    "haveli-rajwada/jharokha-suite": "palace suite window",
    "haveli-rajwada/royal-lake-suite": "luxury suite bathtub",
    "pine-crest-lodge/valley-room": "cozy room mountain view",
    "pine-crest-lodge/family-cabin": "wooden cabin bedroom",
    "pine-crest-lodge/attic-loft": "attic bedroom wooden",
    "backwater-bliss/deluxe-houseboat": "houseboat bedroom",
    "backwater-bliss/family-houseboat": "kerala houseboat",
    "backwater-bliss/lakeside-room": "lake view room",
}


@dataclass
class Slot:
    path: str  # "<slug>/<file>.webp"
    query: str


def slots() -> list[Slot]:
    out = []
    for slug, qs in PROPERTY_QUERIES.items():
        out.append(Slot(f"{slug}/hero.webp", qs[0]))
        out += [Slot(f"{slug}/photo-{i}.webp", qs[i]) for i in range(1, GALLERY + 1)]
    for key, q in ROOM_QUERIES.items():
        slug, room = key.split("/")
        out.append(Slot(f"{slug}/room-{room}.webp", q))
    return out


def load_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def to_webp(raw: bytes) -> bytes:
    img = Image.open(io.BytesIO(raw))
    img = img.convert("RGB")  # drops EXIF/metadata
    if img.width > WIDTH:
        img = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=WEBP_QUALITY, method=6)
    return buf.getvalue()


class Fetcher:
    def __init__(
        self,
        client: httpx.Client,
        key: str,
        out_dir: Path = OUT_DIR,
        photos_json: Path = PHOTOS_JSON,
        rejected_json: Path = REJECTED_JSON,
    ):
        self.client, self.key, self.out_dir = client, key, out_dir
        self.photos_json, self.rejected_json = photos_json, rejected_json
        self.photos: dict[str, dict] = load_json(photos_json, {})
        self.rejected: set[int] = set(load_json(rejected_json, []))
        self._search_cache: dict[str, list[dict]] = {}
        self.sleep: Callable[[float], None] = time.sleep

    def used_ids(self) -> set[int]:
        return {p["pixabay_id"] for p in self.photos.values()}

    def _get_with_retry(self, url: str, params: dict, timeout: float, tries: int = 5):
        for attempt in range(tries):
            try:
                return self.client.get(url, params=params, timeout=timeout)
            except httpx.HTTPError:
                if attempt == tries - 1:
                    raise
                self.sleep(10.0 * (attempt + 1))

    def search(self, query: str) -> list[dict]:
        if query not in self._search_cache:  # Pixabay asks clients to cache results
            r = self._get_with_retry(
                API,
                params={
                    "key": self.key,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "safesearch": "true",
                    "min_width": WIDTH,
                    "per_page": 50,
                    "order": "popular",
                },
                timeout=30,
            )
            r.raise_for_status()
            self._search_cache[query] = r.json().get("hits", [])
        return self._search_cache[query]

    def download(self, url: str, max_wait_s: float = 30.0) -> bytes | None:
        """Image bytes, pacing politely. On 429 waits (capped) then gives up on this image."""
        waited = 0.0
        while True:
            self.sleep(PACE_S)
            try:
                r = self.client.get(url, timeout=60)
            except httpx.HTTPError:  # network blip (DNS, reset, timeout): wait, then retry
                if waited >= max_wait_s:
                    return None
                self.sleep(10.0)
                waited += 10.0
                continue
            if r.status_code == 429:
                wait = min(float(r.headers.get("retry-after") or 0) or 10.0, max_wait_s - waited)
                if wait <= 0:
                    return None  # try the next candidate instead of stalling
                self.sleep(wait)
                waited += wait
                continue
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/"):
                return r.content
            return None

    def fill(self, slot: Slot) -> dict | None:
        taken = self.used_ids() | self.rejected
        for hit in self.search(slot.query):
            if hit["id"] in taken:
                continue
            raw = self.download(hit["largeImageURL"])
            if raw is None:
                continue  # not an image / gave up: try the next candidate
            try:
                data = to_webp(raw)
            except Exception:
                continue
            dest = self.out_dir / slot.path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            entry = {
                "file": slot.path,
                "pixabay_id": hit["id"],
                "page_url": hit["pageURL"],
                "photographer": hit.get("user", ""),
                "tags": hit.get("tags", ""),
                "query": slot.query,
                "bytes": len(data),
            }
            self.photos[slot.path] = entry
            return entry
        return None

    def reject(self, path: str) -> dict | None:
        """Owner rejected a photo: never use that image again, pick a replacement."""
        old = self.photos.pop(path, None)
        if old:
            self.rejected.add(old["pixabay_id"])
        query = old["query"] if old else next(s.query for s in slots() if s.path == path)
        return self.fill(Slot(path, query))

    def save(self) -> None:
        ordered = {k: self.photos[k] for k in sorted(self.photos)}
        self.photos_json.write_text(json.dumps(ordered, indent=1, ensure_ascii=False) + "\n")
        self.rejected_json.write_text(json.dumps(sorted(self.rejected)) + "\n")
        lines = [
            "# Photo credits",
            "",
            "Illustrative stock photos from [Pixabay](https://pixabay.com) "
            "(Pixabay Content License), stored locally. Not photos of the fictional properties.",
            "",
        ]
        for p in ordered.values():
            lines.append(
                f"- `{p['file']}`: photo by {p['photographer']} on [Pixabay]({p['page_url']})"
            )
        (self.out_dir / "CREDITS.md").write_text("\n".join(lines) + "\n")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", help="property slug")
    ap.add_argument("--replace", nargs="*", default=[], help="photo paths to reject + re-pick")
    args = ap.parse_args(argv)
    key = get_settings().pixabay_api_key
    if not key:
        print("PIXABAY_API_KEY is not set in backend/.env")
        return 1
    with httpx.Client(headers={"User-Agent": "journey-demo/1.0"}) as client:
        f = Fetcher(client, key)
        if args.replace:
            for path in args.replace:
                e = f.reject(path)
                print(
                    f"replaced {path}: {'pixabay ' + str(e['pixabay_id']) if e else 'NO CANDIDATE'}"
                )
        else:
            todo = [
                s
                for s in slots()
                if (not args.only or s.path.startswith(args.only + "/")) and s.path not in f.photos
            ]
            for s in todo:
                e = f.fill(s)
                f.save()  # progress survives an interruption; reruns resume
                print(f"{'ok  ' if e else 'MISS'} {s.path}  ({s.query})", flush=True)
        f.save()
    total = sum(p["bytes"] for p in f.photos.values())
    print(f"{len(f.photos)} photos, {total / 1e6:.1f} MB · credits: static/properties/CREDITS.md")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
