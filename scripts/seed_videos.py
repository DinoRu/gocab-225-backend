"""Vidéos d'exemple pour essayer le fil vertical (diaporamas animés des photos du catalogue).

    docker exec -w /app -e PYTHONPATH=/app parts_orders_api python scripts/seed_videos.py [--purge]

`--purge` supprime les exemples sans en recréer. Photos des fabricants : pour les tests seulement.
"""
import asyncio
import io
import subprocess
import sys
import tempfile
from pathlib import Path

import app.models  # noqa: F401  (enregistre toutes les tables)
import reportlab
from fastapi import UploadFile
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from starlette.datastructures import Headers

from app.core import storage
from app.database.session import async_session_factory
from app.models.catalogue import CatalogueItem, CataloguePhoto
from app.models.shop_video import ShopVideo
from app.schemas.shop_video import VideoUpdate
from app.services.shop_video import ShopVideoService
from app.services.status_video import _ffmpeg

W, H, FPS, SCENE, FADE = 720, 1280, 30, 3.4, 0.4
FONT = Path(reportlab.__file__).parent / "fonts" / "VeraBd.ttf"          # a les majuscules accentuées
# titre, texte, recherche de la pièce, couleurs du fond, phrases (une par scène), note de fond (Hz)
EXAMPLES = [
    ("Vos plaquettes crient ? Ne freinez plus comme ça",
     "Un bruit de métal au freinage : la garniture est finie. Changez les plaquettes avant d'abîmer les disques.",
     "plaquette", ((200, 40, 30), (70, 8, 8)), ("Ça grince\nau freinage ?", "Changez-les\nà temps", "Freinez\ntranquille"), 220),
    ("Un disque rayé se voit en 10 secondes",
     "Passez un ongle sur le disque (roue froide !). S'il accroche, le disque est à remplacer, toujours par paire.",
     "disque de frein", ((234, 98, 10), (100, 30, 4)), ("Le test\nde l'ongle", "Ça accroche ?", "Toujours\npar paire"), 247),
    ("La voiture rebondit après un dos-d'âne ?",
     "Appuyez fort sur l'aile et relâchez : plus d'un rebond, l'amortisseur est fatigué.",
     "amortisseur", ((20, 70, 130), (6, 20, 44)), ("Elle rebondit ?", "Appuyez,\nrelâchez", "Un seul\nrebond, pas plus"), 262),
    ("Filtre à huile : le petit prix qui sauve un moteur",
     "Un filtre neuf à chaque vidange. L'oublier, c'est faire tourner le moteur avec de l'huile sale.",
     "filtre à huile", ((18, 110, 70), (4, 36, 24)), ("À chaque\nvidange", "Filtre neuf,\nhuile propre", "Votre moteur\ndure"), 196),
    ("Direction qui claque en braquant",
     "Un claquement en tournant à l'arrêt vient souvent des rotules. Faites-les contrôler sans attendre.",
     "rotule", ((92, 50, 150), (30, 12, 60)), ("Clac clac\nen braquant ?", "Pensez\nà la rotule", "Un contrôle\nsuffit"), 233),
    ("Surchauffe dans les bouchons d'Abidjan",
     "L'aiguille monte à l'arrêt et redescend en roulant ? Regardez la pompe à eau et le refroidissement.",
     "pompe à eau", ((10, 120, 150), (4, 34, 48)), ("Ça chauffe\ndans les bouchons ?", "Contrôlez\nl'eau", "Roulez\nau frais"), 208),
]


def slide(photo: bytes, colors, text: str) -> Image.Image:
    top, bottom = colors
    bg = Image.new("RGB", (1, H))
    for y in range(H):
        bg.putpixel((0, y), tuple(round(a + (b - a) * y / H) for a, b in zip(top, bottom)))
    img = bg.resize((W, H))
    draw = ImageDraw.Draw(img)
    size = 74
    while size > 40 and draw.multiline_textbbox((0, 0), text, font=ImageFont.truetype(FONT, size))[2] > W - 200:
        size -= 4
    draw.multiline_text((W / 2, 270), text, font=ImageFont.truetype(FONT, size), fill="white", anchor="mm",
                        align="center", spacing=14)
    part = Image.open(io.BytesIO(photo)).convert("RGB")
    ratio = min(430 / part.width, 400 / part.height)
    part = part.resize((round(part.width * ratio), round(part.height * ratio)), Image.LANCZOS)
    draw.rounded_rectangle((105, 420, W - 105, 900), 44, fill="white")
    img.paste(part, ((W - part.width) // 2, 660 - part.height // 2))
    return img


def montage(slides: list[Image.Image], tone: int) -> bytes:
    """Scènes en zoom lent, fondu glissé vers le haut entre elles, accord discret en fond."""
    n = len(slides)
    total = n * SCENE - (n - 1) * FADE
    with tempfile.TemporaryDirectory() as tmp:
        args, chains = [], []
        for i, img in enumerate(slides):
            path = Path(tmp) / f"{i}.png"
            img.save(path)
            args += ["-i", str(path)]
            chains.append(f"[{i}:v]scale=1440:2560,zoompan=z='1+0.0007*on':d={round(SCENE * FPS)}:s={W}x{H}:fps={FPS}:"
                          f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)',setsar=1[v{i}]")
        last = "v0"
        for i in range(1, n):
            chains.append(f"[{last}][v{i}]xfade=transition=slideup:duration={FADE}:offset={i * (SCENE - FADE):.2f}[x{i}]")
            last = f"x{i}"
        args += ["-f", "lavfi", "-i",
                 f"aevalsrc='0.05*(sin(2*PI*{tone}*t)+sin(2*PI*{tone * 1.25}*t)+sin(2*PI*{tone * 1.5}*t))"
                 f"*(0.35+0.65*exp(-4*mod(t,0.75)))':d={total:.2f}"]
        out = Path(tmp) / "o.mp4"
        subprocess.run([_ffmpeg(), "-loglevel", "error", *args, "-filter_complex", ";".join(chains),
                        "-map", f"[{last}]", "-map", f"{n}:a", "-t", f"{total:.2f}", "-pix_fmt", "yuv420p",
                        "-preset", "veryfast", str(out)], check=True)
        return out.read_bytes()


async def main() -> None:
    async with async_session_factory() as session:
        service = ShopVideoService(session)
        titles = [e[0] for e in EXAMPLES]
        for vid in (await session.scalars(select(ShopVideo.id).where(ShopVideo.title.in_(titles)))).all():
            await service.delete(vid)
        if "--purge" in sys.argv:
            print("Exemples supprimés.")
            return
        ready = []
        for title, caption, term, colors, texts, tone in EXAMPLES:
            photos = (select(func.count(CataloguePhoto.id)).where(CataloguePhoto.item_id == CatalogueItem.id)
                      .scalar_subquery())
            item = await session.scalar(
                select(CatalogueItem).options(selectinload(CatalogueItem.photos))
                .where(CatalogueItem.designation.ilike(f"%{term}%"), CatalogueItem.is_published.is_(True),
                       CatalogueItem.price.is_not(None), CatalogueItem.stock_quantity > 0, photos > 0)
                .order_by(photos.desc(), CatalogueItem.reference).limit(1))
            if item is None:
                print(f"« {title} » ignorée : aucune pièce « {term} » avec photo.")
                continue
            keys = [p.storage_key for p in item.photos]
            slides = [slide((await storage.get_object(keys[i % len(keys)]))[0], colors, t) for i, t in enumerate(texts)]
            ready.append((VideoUpdate(title=title, caption=caption, item_id=item.id), slides, tone))
        limit = asyncio.Semaphore(3)

        async def build(slides, tone):
            async with limit:
                return await asyncio.to_thread(montage, slides, tone)

        raws = await asyncio.gather(*(build(s, t) for _, s, t in ready))
        # Enregistrées dans l'ordre inverse : la première de la liste est la plus récente, donc en tête du fil.
        for (data, _, _), raw in reversed(list(zip(ready, raws))):
            res = await service.create(
                data, UploadFile(io.BytesIO(raw), filename="exemple.mp4", headers=Headers({"content-type": "video/mp4"})))
            print(data.title, f"{res['width']}x{res['height']}", f"{res['duration_ms'] / 1000:.1f} s",
                  f"{res['size_bytes'] // 1024} Ko")


asyncio.run(main())
