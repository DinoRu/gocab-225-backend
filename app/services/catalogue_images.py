"""Traitement des photos du catalogue : validation, redressement EXIF, redimensionnement.

Les images sont ré-encodées (JPEG) : cela neutralise les fichiers piégés, supprime
les métadonnées (GPS…) et garde la base légère.
"""
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.exceptions import BusinessRuleError

try:  # photos HEIC/HEIF des iPhone (galerie)
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

MAX_UPLOAD_BYTES = 10 * 1024 * 1024        # 10 Mo par fichier envoyé
MAX_SIDE = 1600                            # image principale
THUMB_SIDE = 320                           # miniature
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "HEIF", "MPO", "GIF", "BMP"}

Image.MAX_IMAGE_PIXELS = 40_000_000        # garde-fou « decompression bomb »


@dataclass(slots=True)
class ProcessedImage:
    data: bytes
    thumbnail: bytes
    width: int
    height: int
    content_type: str = "image/jpeg"


def _encode(img: Image.Image, max_side: int, quality: int) -> tuple[bytes, int, int]:
    copy = img.copy()
    copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    buf = BytesIO()
    copy.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
    return buf.getvalue(), copy.width, copy.height


def process_image(raw: bytes) -> ProcessedImage:
    img = _open_rgb(raw)
    data, w, h = _encode(img, MAX_SIDE, quality=85)
    thumb, _, _ = _encode(img, THUMB_SIDE, quality=75)
    return ProcessedImage(data=data, thumbnail=thumb, width=w, height=h)


def _open_rgb(raw: bytes) -> Image.Image:
    if not raw:
        raise BusinessRuleError("Fichier image vide.")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise BusinessRuleError("Image trop volumineuse (10 Mo maximum).")
    try:
        with Image.open(BytesIO(raw)) as src:
            if src.format not in ALLOWED_FORMATS:
                raise BusinessRuleError(f"Format d'image non supporté : {src.format}.")
            src.load()
            img = ImageOps.exif_transpose(src)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                background = Image.new("RGB", img.size, (255, 255, 255))
                background.paste(img, mask=img.split()[-1])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise BusinessRuleError("Fichier image illisible ou invalide.") from exc
    return img


AVATAR_SIDE = 400


def process_avatar(raw: bytes) -> bytes:
    """Photo de profil : recadrée au carré (centre), 400 px, JPEG sans métadonnées."""
    img = _open_rgb(raw)
    side = min(img.width, img.height)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    square = img.crop((left, top, left + side, top + side))
    data, _, _ = _encode(square, AVATAR_SIDE, quality=85)
    return data
