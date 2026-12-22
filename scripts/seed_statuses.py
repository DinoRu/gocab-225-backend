"""Statuts d'exemple pour essayer la boutique (photos du catalogue, une vidéo de 8 s).

    docker exec -w /app -e PYTHONPATH=/app parts_orders_api python scripts/seed_statuses.py [--purge]

Les exemples restent en ligne 7 jours. `--purge` les supprime sans en recréer.
"""
import asyncio
import io
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

import app.models  # noqa: F401  (enregistre toutes les tables)
from fastapi import UploadFile
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from starlette.datastructures import Headers

from app.core import storage
from app.database.session import async_session_factory
from app.models.catalogue import CatalogueItem
from app.models.shop_status import ShopStatus
from app.schemas.shop_status import StatusUpdate
from app.services.shop import utcnow
from app.services.shop_status import ShopStatusService
from app.services.status_video import _ffmpeg

W, H = 1080, 1920
# titre, légende, recherche de la pièce, bouton, couleurs du fond, vidéo ?
EXAMPLES = [
    ("Conseil du mécano", "Un sifflement au freinage ? Contrôlez l'épaisseur des plaquettes avant d'abîmer les disques.",
     "plaquette", "chat", ((20, 58, 92), (8, 20, 36)), False),
    ("Filtre du jour", "Un filtre à huile neuf à chaque vidange : votre moteur vous remerciera.",
     "filtre à huile", "cart", ((20, 104, 66), (6, 34, 24)), False),
    ("Freinage", "Disques et plaquettes en stock : trouvez ceux de votre voiture en deux minutes.",
     "disque de frein", "product", ((234, 98, 10), (110, 34, 4)), True),
]


def slide(photo: bytes, colors) -> Image.Image:
    top, bottom = colors
    bg = Image.new("RGB", (1, H))
    for y in range(H):
        bg.putpixel((0, y), tuple(round(a + (b - a) * y / H) for a, b in zip(top, bottom)))
    img = bg.resize((W, H))
    part = Image.open(io.BytesIO(photo)).convert("RGB")
    part.thumbnail((820, 820))
    if part.width < 700:
        part = part.resize((820, round(820 * part.height / part.width)))
    x, y = (W - part.width) // 2, (H - part.height) // 2 - 80
    ImageDraw.Draw(img).rounded_rectangle((x - 50, y - 50, x + part.width + 50, y + part.height + 50), 60, fill="white")
    img.paste(part, (x, y))
    draw = ImageDraw.Draw(img)
    draw.text((W / 2, y - 130), "KICKAS", font=ImageFont.load_default(90), fill="white", anchor="mm")
    return img


def video(img: Image.Image) -> bytes:
    """Zoom lent sur l'image, 8 s, avec une note discrète pour vérifier le son."""
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "s.png", Path(tmp) / "o.mp4"
        img.save(src)
        subprocess.run(
            [_ffmpeg(), "-loglevel", "error", "-loop", "1", "-i", str(src), "-f", "lavfi", "-i",
             "sine=frequency=330:duration=8", "-vf", "zoompan=z='1+0.0008*on':d=240:s=1080x1920:fps=30:"
             "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'", "-t", "8", "-af", "volume=0.08", "-pix_fmt", "yuv420p",
             str(out)], check=True)
        return out.read_bytes()


async def main() -> None:
    async with async_session_factory() as session:
        service = ShopStatusService(session)
        titles = [e[0] for e in EXAMPLES]
        for sid in (await session.scalars(select(ShopStatus.id).where(ShopStatus.title.in_(titles)))).all():
            await service.delete(sid)
        if "--purge" in sys.argv:
            print("Exemples supprimés.")
            return
        for title, caption, term, action, colors, as_video in EXAMPLES:
            item = await session.scalar(
                select(CatalogueItem).options(selectinload(CatalogueItem.photos))
                .where(CatalogueItem.designation.ilike(f"%{term}%"), CatalogueItem.is_published.is_(True),
                       CatalogueItem.price.is_not(None), CatalogueItem.stock_quantity > 0, CatalogueItem.photos.any())
                .order_by(CatalogueItem.reference).limit(1))
            if item is None:
                print(f"« {title} » ignoré : aucune pièce « {term} » avec photo.")
                continue
            item_id, key = item.id, item.photos[0].storage_key
            img = slide((await storage.get_object(key))[0], colors)
            if as_video:
                raw, name, mime = video(img), "exemple.mp4", "video/mp4"
            else:
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=92)
                raw, name, mime = buf.getvalue(), "exemple.jpg", "image/jpeg"
            now = utcnow()
            res = await service.create(
                StatusUpdate(title=title, caption=caption, action=action, item_id=item_id,
                             starts_at=now, ends_at=now + timedelta(days=7)),
                UploadFile(io.BytesIO(raw), filename=name, headers=Headers({"content-type": mime})))
            print(title, res["media_type"], f"{res['width']}x{res['height']}", f"{res['size_bytes'] // 1024} Ko")


asyncio.run(main())
