"""Build the 4 image-match test/demo photos (section 14.6) from downloaded stock photos.

    python -m scripts.make_test_images

- casa_azul_sign.jpg     a villa photo with a "CASA AZUL" signboard drawn on it -> exact
- generic_pool_villa.jpg a pool villa photo, no sign                           -> similar
- mountain_cabin.jpg     a mountain cabin photo                                -> similar (Manali)
- not_a_property.jpg     a plain invoice-like image                            -> none
(Owner-approved: generated instead of hand-made in Canva.)
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.config import BACKEND_DIR

PHOTOS = BACKEND_DIR / "static" / "properties"
OUT = BACKEND_DIR / "static" / "test_images"


def _save(img: Image.Image, name: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    img.convert("RGB").save(path, "JPEG", quality=88)
    return path


def sign(src: Path) -> Image.Image:
    img = Image.open(src).convert("RGB")
    d = ImageDraw.Draw(img)
    w = img.width
    font = ImageFont.load_default(size=max(40, w // 16))
    box = (w // 20, w // 20, w // 20 + int(w * 0.48), w // 20 + int(w * 0.11))
    d.rectangle(box, fill=(250, 245, 235), outline=(40, 60, 90), width=max(3, w // 200))
    d.text((box[0] + w // 40, box[1] + w // 80), "CASA AZUL", fill=(20, 60, 140), font=font)
    return img


def invoice() -> Image.Image:
    img = Image.new("RGB", (1000, 700), (246, 246, 244))
    d = ImageDraw.Draw(img)
    big, small = ImageFont.load_default(size=44), ImageFont.load_default(size=28)
    d.text((60, 60), "INVOICE #4471", fill=(20, 20, 20), font=big)
    for i, line in enumerate(["Office chairs x 4", "Printer paper x 10", "Total due: 12,450"]):
        d.text((60, 180 + i * 60), line, fill=(60, 60, 60), font=small)
    return img


def main() -> None:
    made = []
    casa = PHOTOS / "casa-azul-villas" / "hero.webp"
    if casa.exists():
        made.append(_save(sign(casa), "casa_azul_sign.jpg"))
    for cand in ("palm-shade-villa/hero.webp", "casa-azul-villas/photo-1.webp"):
        if (PHOTOS / cand).exists():
            made.append(_save(Image.open(PHOTOS / cand), "generic_pool_villa.jpg"))
            break
    cabin = PHOTOS / "pine-crest-lodge" / "hero.webp"
    if cabin.exists():
        made.append(_save(Image.open(cabin), "mountain_cabin.jpg"))
    else:
        print("mountain_cabin.jpg: waiting for pine-crest-lodge photos (run again later)")
    made.append(_save(invoice(), "not_a_property.jpg"))
    for p in made:
        print("wrote", p.relative_to(BACKEND_DIR))


if __name__ == "__main__":
    main()
