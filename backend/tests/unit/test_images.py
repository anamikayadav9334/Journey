"""Photo safety (upload re-encode), image matching (tool 7 logic), photo pipeline helpers."""

import io
import json

import httpx
import pytest
from PIL import Image

from app.api.errors import ApiError
from app.services.images import MAX_BYTES, reencode
from app.tools.identify_property_from_image import match_image
from scripts.fetch_photos import Fetcher, Slot, slots, to_webp
from seed.seed import photo_urls
from tests.unit.catalog_fixture import make_catalog


def image_bytes(fmt="JPEG", size=(800, 500), exif=False) -> bytes:
    img = Image.new("RGB", size, (30, 120, 100))
    buf = io.BytesIO()
    kw = {}
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "SecretCam"  # Make
        ex[0x8825] = {2: (28.0, 36.0, 0.0)}  # GPS info
        kw["exif"] = ex.tobytes()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


# ---------------------------------------------------------------- upload re-encode


def test_reencode_strips_exif_and_returns_jpeg():
    raw = image_bytes(exif=True)
    assert Image.open(io.BytesIO(raw)).getexif()  # the original has metadata
    clean, mime = reencode(raw)
    out = Image.open(io.BytesIO(clean))
    assert out.format == "JPEG" and mime == "image/jpeg"
    assert not out.getexif()  # nothing survives


@pytest.mark.parametrize("fmt", ["PNG", "WEBP"])
def test_png_and_webp_accepted(fmt):
    clean, mime = reencode(image_bytes(fmt))
    assert Image.open(io.BytesIO(clean)).format == "JPEG"
    assert mime == f"image/{fmt.lower()}"


def test_large_images_are_downscaled():
    clean, _ = reencode(image_bytes(size=(4000, 3000)))
    assert max(Image.open(io.BytesIO(clean)).size) == 1600


@pytest.mark.parametrize(
    "raw",
    [b"hello, not an image", image_bytes("GIF"), b"\xff\xd8\xff" + b"0" * 100],
)
def test_non_photos_rejected(raw):
    with pytest.raises(ApiError) as e:
        reencode(raw)
    assert e.value.code == "VALIDATION"


def test_over_4mb_rejected():
    with pytest.raises(ApiError):
        reencode(b"x" * (MAX_BYTES + 1))


# ---------------------------------------------------------------- matching (D8)

CAT = make_catalog()


@pytest.mark.parametrize(
    "sign", ["CASA AZUL", "Casa Azul Villas", "casa azul villa", "CASA  AZUL!"]
)
def test_exact_only_via_sign_text(sign):
    m = match_image(CAT, sign, ["villa", "pool"], True)
    assert (m["match"], m["property_name"]) == ("exact", "Casa Azul Villas")


def test_similar_from_tags_never_exact():
    m = match_image(CAT, "", ["pool", "private_pool", "garden", "bedroom"], True)
    assert m["match"] == "similar"
    names = [c["property_name"] for c in m["candidates"]]
    assert set(names[:2]) == {"Casa Azul Villas", "Palm Shade Villa"}
    assert "property_id" not in m  # similar never claims a property


def test_unrelated_sign_text_is_not_exact():
    m = match_image(CAT, "Welcome to Grand Hotel", ["pool"], True)
    assert m["match"] == "similar"


def test_not_a_property_photo():
    assert match_image(CAT, "", ["interior"], False)["match"] == "none"
    assert match_image(CAT, "", ["interior", "bedroom"], True)["match"] == "none"  # generic only


# ---------------------------------------------------------------- photo pipeline


def test_slots_cover_every_property_and_room():
    s = slots()
    assert len(s) == 6 * 5 + 17
    assert len({x.path for x in s}) == len(s)


def test_to_webp_resizes_to_1200():
    out = Image.open(io.BytesIO(to_webp(image_bytes(size=(2400, 1600)))))
    assert out.format == "WEBP" and out.size == (1200, 800)


def make_fetcher(tmp_path, hits, image_responses):
    calls = {"img": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "pixabay.com":
            return httpx.Response(200, json={"hits": hits})
        calls["img"] += 1
        status, ctype, body = image_responses.pop(0)
        return httpx.Response(status, headers={"content-type": ctype}, content=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    f = Fetcher(
        client,
        "k",
        out_dir=tmp_path / "out",
        photos_json=tmp_path / "photos.json",
        rejected_json=tmp_path / "rejected.json",
    )
    f.sleep = lambda s: None
    return f, calls


def hit(i):
    return {
        "id": i,
        "largeImageURL": f"https://cdn.pixabay.com/{i}.jpg",
        "pageURL": f"https://pixabay.com/p/{i}",
        "user": f"user{i}",
        "tags": "villa, pool",
    }


def test_fetcher_gives_up_on_endless_429(tmp_path):
    jpg = image_bytes(size=(1600, 900))
    f, _ = make_fetcher(
        tmp_path,
        [hit(1), hit(2)],
        [(429, "text/plain", b"slow down")] * 4 + [(200, "image/jpeg", jpg)],
    )
    assert f.fill(Slot("x/hero.webp", "villa"))["pixabay_id"] == 2  # moved on from hit 1


def test_fetcher_retries_429_and_skips_non_images(tmp_path):
    jpg = image_bytes(size=(1600, 900))
    f, calls = make_fetcher(
        tmp_path,
        [hit(1), hit(2)],
        [
            (429, "text/plain", b"Too many requests"),
            (200, "text/html", b"<html>"),  # hit 1 is not an image -> skipped
            (200, "image/jpeg", jpg),  # hit 2 ok
        ],
    )
    e = f.fill(Slot("casa-azul-villas/hero.webp", "villa"))
    assert e["pixabay_id"] == 2 and calls["img"] == 3
    assert (tmp_path / "out/casa-azul-villas/hero.webp").exists()
    f.save()
    credits = (tmp_path / "out/CREDITS.md").read_text()
    assert "user2" in credits and "https://pixabay.com/p/2" in credits


def test_reject_never_reuses_an_image(tmp_path):
    jpg = image_bytes(size=(1600, 900))
    f, _ = make_fetcher(tmp_path, [hit(1), hit(2)], [(200, "image/jpeg", jpg)] * 2)
    f.fill(Slot("x/hero.webp", "villa"))
    new = f.reject("x/hero.webp")
    assert new["pixabay_id"] == 2 and 1 in f.rejected
    f.save()
    assert json.loads((tmp_path / "rejected.json").read_text()) == [1]


def test_photo_urls_mapping():
    props, rooms = photo_urls(
        {
            "casa-azul-villas/hero.webp": {},
            "casa-azul-villas/photo-1.webp": {},
            "casa-azul-villas/room-garden-suite.webp": {},
        }
    )
    assert props["casa-azul-villas"] == {
        "hero": "/static/properties/casa-azul-villas/hero.webp",
        "gallery": ["/static/properties/casa-azul-villas/photo-1.webp"],
    }
    assert rooms[("casa-azul-villas", "garden-suite")] == [
        "/static/properties/casa-azul-villas/room-garden-suite.webp"
    ]
