"""Peuple le module catalogue avec des données de démonstration.

Usage (dans le conteneur API) :
    docker compose exec api python -m scripts.seed_catalogue           # ajoute (idempotent)
    docker compose exec api python -m scripts.seed_catalogue --purge   # supprime les fiches DEMO-

Toutes les fiches ont une référence préfixée « DEMO- » et des références équivalentes
fictives : ce sont des données de test, pas des correspondances réelles.
Les marques / modèles de véhicules manquants sont créés (recherche insensible à la casse).
Les photos sont des visuels générés (pas de vraies photos de pièces), envoyés dans le
bucket S3 configuré (S3_*), comme une photo choisie depuis la galerie.
"""
import argparse
import asyncio
import unicodedata
import uuid
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import delete, func, select

from app.core import storage
from app.core.config import settings
from app.database.session import async_session_factory
from app.models.catalogue import (
    CatalogueCrossReference, CatalogueFitment, CatalogueItem, CataloguePhoto,
)
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel
from app.services.catalogue_images import process_image

PREFIX = "DEMO-"

VEHICLES = {
    "BESTUNE": ["B70", "T55", "T77"],
    "TOYOTA": ["Corolla", "Yaris", "Hilux"],
    "SUZUKI": ["Dzire", "Swift"],
    "HYUNDAI": ["Accent"],
}

# fit : (marque, modèle, année début, année fin, motorisation)

ITEMS = [
    # --- Filtration ---
    dict(ref="FH-001", des="Filtre à huile", man="Bestune (origine)", cat="Filtration",
         fit=[("BESTUNE", "T55", 2021, None, "1.5T"), ("BESTUNE", "T77", 2018, None, "1.5T"),
              ("BESTUNE", "B70", 2020, None, "1.5T")],
         xref=[("Bosch", "DEMO-B-0451", "aftermarket"), ("Mann", "DEMO-W-610", "aftermarket")],
         photos=2, desc="Filtre à visser, joint fourni. Vidange tous les 7 500 km en usage taxi."),
    dict(ref="FA-001", des="Filtre à air moteur", man="Bestune (origine)", cat="Filtration",
         fit=[("BESTUNE", "T55", 2021, None, "1.5T"), ("BESTUNE", "T77", 2018, None, None)],
         xref=[("Mahle", "DEMO-LX-3001", "aftermarket")], photos=1),
    dict(ref="FC-001", des="Filtre d'habitacle (pollen)", man="Valeo", cat="Filtration",
         fit=[("BESTUNE", "T55", 2021, None, None), ("BESTUNE", "B70", 2020, None, None)],
         xref=[("Bestune", "DEMO-OE-8104", "oem")], photos=1,
         notes="Version charbon actif recommandée (poussière d'Abidjan)."),
    dict(ref="FG-001", des="Filtre à carburant", man="Bosch", cat="Filtration",
         fit=[("TOYOTA", "Corolla", 2008, 2018, "1.6 essence"), ("TOYOTA", "Yaris", 2011, 2020, None)],
         xref=[("Toyota", "DEMO-OE-23300", "oem"), ("Denso", "DEMO-DN-221", "equivalent")], photos=1),
    dict(ref="FH-002", des="Filtre à huile", man="Toyota (origine)", cat="Filtration",
         fit=[("TOYOTA", "Corolla", 2008, None, None), ("TOYOTA", "Yaris", 2005, None, None),
              ("TOYOTA", "Hilux", 2015, None, "2.7 essence")],
         xref=[("Bosch", "DEMO-B-0986", "aftermarket"), ("Purflux", "DEMO-LS-932", "aftermarket"),
               ("Mann", "DEMO-W-68-3", "aftermarket")], photos=1),

    # --- Freinage ---
    dict(ref="PF-001", des="Plaquettes de frein avant (jeu)", man="Brembo", cat="Freinage",
         fit=[("BESTUNE", "T55", 2021, None, None), ("BESTUNE", "T77", 2018, None, None)],
         xref=[("Bestune", "DEMO-OE-3501", "oem"), ("TRW", "DEMO-GDB-77", "equivalent")],
         photos=2, notes="Contrôler l'épaisseur à chaque vidange."),
    dict(ref="PF-002", des="Plaquettes de frein arrière (jeu)", man="TRW", cat="Freinage",
         fit=[("BESTUNE", "T55", 2021, None, None)], xref=[], photos=1),
    dict(ref="DF-001", des="Disque de frein avant ventilé", man="Brembo", cat="Freinage",
         fit=[("BESTUNE", "T55", 2021, None, None), ("BESTUNE", "B70", 2020, None, None)],
         xref=[("Bosch", "DEMO-B-DSC-280", "aftermarket")], photos=1,
         desc="Ø 280 mm, à remplacer par paire."),
    dict(ref="PF-003", des="Plaquettes de frein avant (jeu)", man="Toyota (origine)", cat="Freinage",
         fit=[("TOYOTA", "Corolla", 2013, 2019, None), ("TOYOTA", "Yaris", 2011, 2020, None)],
         xref=[("Akebono", "DEMO-AN-711", "equivalent")], photos=1),

    # --- Moteur ---
    dict(ref="BG-001", des="Bougie d'allumage iridium", man="NGK", cat="Moteur",
         fit=[("BESTUNE", "T55", 2021, None, "1.5T"), ("BESTUNE", "T77", 2018, None, "1.5T"),
              ("BESTUNE", "B70", 2020, None, "1.5T")],
         xref=[("Denso", "DEMO-IK-20", "equivalent")], photos=1, notes="Vendue à l'unité, 4 par moteur."),
    dict(ref="CD-001", des="Kit courroie de distribution", man="Gates", cat="Moteur",
         fit=[("HYUNDAI", "Accent", 2011, 2017, "1.4 essence")],
         xref=[("Contitech", "DEMO-CT-1065", "equivalent")], photos=1),
    dict(ref="CA-001", des="Courroie accessoires (poly-V)", man="Dayco", cat="Moteur",
         fit=[("SUZUKI", "Dzire", 2017, None, "1.2"), ("SUZUKI", "Swift", 2017, None, "1.2")],
         xref=[], photos=0),
    dict(ref="TH-001", des="Thermostat avec boîtier", man="Bestune (origine)", cat="Refroidissement",
         fit=[("BESTUNE", "T77", 2018, None, "1.5T")], xref=[], photos=1),
    dict(ref="RD-001", des="Radiateur de refroidissement", man="Nissens", cat="Refroidissement",
         fit=[("TOYOTA", "Corolla", 2008, 2013, None)],
         xref=[("Toyota", "DEMO-OE-16400", "oem")], photos=1),

    # --- Suspension / direction ---
    dict(ref="AM-001", des="Amortisseur avant gauche", man="KYB", cat="Suspension",
         fit=[("BESTUNE", "T55", 2021, None, None)],
         xref=[("Monroe", "DEMO-MR-G16", "equivalent")], photos=1),
    dict(ref="AM-002", des="Amortisseur avant droit", man="KYB", cat="Suspension",
         fit=[("BESTUNE", "T55", 2021, None, None)],
         xref=[("Monroe", "DEMO-MR-G17", "equivalent")], photos=1),
    dict(ref="RT-001", des="Rotule de direction", man="CTR", cat="Direction",
         fit=[("TOYOTA", "Hilux", 2005, 2015, None)], xref=[("Toyota", "DEMO-OE-45046", "oem")], photos=1),
    dict(ref="SB-001", des="Silentbloc triangle avant", man="Febi", cat="Suspension",
         fit=[("SUZUKI", "Dzire", 2017, None, None), ("SUZUKI", "Swift", 2017, None, None)],
         xref=[], photos=0),

    # --- Électricité / éclairage (dont universelles) ---
    dict(ref="BT-001", des="Batterie 12V 60Ah", man="Varta", cat="Électricité", fit=[],
         xref=[("Bosch", "DEMO-S4-005", "equivalent")], photos=1,
         desc="Universelle, borne + à droite. Vérifier l'encombrement (242×175×175)."),
    dict(ref="AMP-H4", des="Ampoule H4 12V 60/55W", man="Philips", cat="Éclairage", fit=[],
         xref=[("Osram", "DEMO-64193", "equivalent")], photos=1),
    dict(ref="BE-001", des="Balais d'essuie-glace 600 mm", man="Bosch", cat="Carrosserie", fit=[],
         xref=[], photos=1, notes="Fixation crochet universelle."),
    dict(ref="AL-001", des="Alternateur 12V 90A", man="Valeo", cat="Électricité",
         fit=[("BESTUNE", "B70", 2020, None, "1.5T")], xref=[("Bestune", "DEMO-OE-3701", "oem")], photos=1),
]

# Données boutique de démo : référence → (prix HT FCFA, prix d'achat, stock, délai en jours)
# Quelques cas particuliers : rupture (stock 0), sans prix (non commandable), non publiée.
SHOP = {
    "FH-001": (6500, 4200, 40, 1), "FA-001": (9000, 6000, 25, 1), "FC-001": (7500, 4800, 18, 2),
    "FG-001": (12000, 8000, 10, 3), "FH-002": (7000, 4500, 30, 1), "PF-001": (28000, 19000, 12, 2),
    "PF-002": (24000, 16000, 0, 7), "DF-001": (45000, 31000, 6, 3), "PF-003": (26000, 17500, 8, 2),
    "BG-001": (8500, 5500, 60, 1), "CD-001": (85000, 60000, 3, 5), "CA-001": (15000, 9500, 9, 2),
    "TH-001": (22000, 15000, 4, 4), "RD-001": (120000, 85000, 2, 10), "AM-001": (55000, 38000, 5, 3),
    "AM-002": (55000, 38000, 5, 3), "RT-001": (18000, 12000, 7, 2), "SB-001": (9500, 6000, 14, 2),
    "BT-001": (75000, 58000, 10, 1), "AMP-H4": (2500, 1200, 100, 1), "BE-001": (6000, 3500, 20, 1),
    "AL-001": (None, 140000, 1, 15),
}
UNPUBLISHED = {"TH-001"}

CATEGORY_COLORS = {
    "Filtration": (33, 99, 168), "Freinage": (178, 40, 48), "Moteur": (70, 70, 80),
    "Refroidissement": (16, 128, 140), "Suspension": (196, 112, 20), "Direction": (120, 72, 160),
    "Électricité": (30, 130, 70), "Éclairage": (200, 160, 20), "Carrosserie": (90, 90, 90),
}


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:          # Pillow < 10.1
        return ImageFont.load_default()


def _ascii(text: str) -> str:
    """La police intégrée de Pillow n'a pas les accents : « Électricité » → « Electricite »."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def make_visual(item: dict, variant: int) -> bytes:
    """Visuel de démonstration : fond de couleur par catégorie + désignation + référence."""
    color = CATEGORY_COLORS.get(item["cat"], (60, 60, 60))
    w, h = 1200, 900
    img = Image.new("RGB", (w, h), (245, 245, 242))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 140], fill=color)
    d.text((48, 42), _ascii(item["cat"]).upper(), fill="white", font=_font(56))
    # « pièce » stylisée, légèrement différente selon la vue
    cx, cy = w // 2, 450
    if variant == 0:
        d.ellipse([cx - 190, cy - 190, cx + 190, cy + 190], fill=color, outline=(30, 30, 30), width=8)
        d.ellipse([cx - 70, cy - 70, cx + 70, cy + 70], fill=(245, 245, 242), outline=(30, 30, 30), width=6)
    else:
        d.rounded_rectangle([cx - 300, cy - 130, cx + 300, cy + 130], radius=40,
                            fill=color, outline=(30, 30, 30), width=8)
        for i in range(5):
            x = cx - 220 + i * 110
            d.line([x, cy - 90, x, cy + 90], fill=(245, 245, 242), width=10)
    d.text((48, 700), _ascii(item["des"]), fill=(25, 25, 25), font=_font(52))
    d.text((48, 780), _ascii(f"{PREFIX}{item['ref']} - {item['man']} - vue {variant + 1}"),
           fill=(110, 110, 110), font=_font(34))
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


async def get_or_create_models(session) -> dict[tuple[str, str], VehicleModel]:
    out = {}
    for brand_name, models in VEHICLES.items():
        brand = await session.scalar(
            select(VehicleBrand).where(func.lower(VehicleBrand.name) == brand_name.lower())
        )
        if brand is None:
            brand = VehicleBrand(name=brand_name)
            session.add(brand)
            await session.flush()
            print(f"  + marque {brand_name}")
        for model_name in models:
            model = await session.scalar(
                select(VehicleModel).where(
                    VehicleModel.brand_id == brand.id,
                    func.lower(VehicleModel.name) == model_name.lower(),
                )
            )
            if model is None:
                model = VehicleModel(brand_id=brand.id, name=model_name)
                session.add(model)
                await session.flush()
                print(f"  + modèle {brand_name} {model_name}")
            out[(brand_name, model_name)] = model
    return out


async def seed() -> None:
    async with async_session_factory() as session:
        models = await get_or_create_models(session)
        created = skipped = photos = 0
        for it in ITEMS:
            ref = PREFIX + it["ref"]
            if await session.scalar(select(CatalogueItem.id).where(CatalogueItem.reference == ref)):
                skipped += 1
                continue
            item = CatalogueItem(
                reference=ref, designation=it["des"], manufacturer=it["man"], category=it["cat"],
                description=it.get("desc"), notes=it.get("notes"),
            )
            item.fitments = [
                CatalogueFitment(vehicle_model_id=models[(b, m)].id, year_from=yf, year_to=yt, engine=eng)
                for (b, m, yf, yt, eng) in it["fit"]
            ]
            item.cross_references = [
                CatalogueCrossReference(brand=b, reference=r, kind=k) for (b, r, k) in it["xref"]
            ]
            session.add(item)
            await session.flush()
            prefix = settings.S3_KEY_PREFIX.strip("/")
            for v in range(it["photos"]):
                img = await asyncio.to_thread(process_image, make_visual(it, v))
                photo_id = uuid.uuid4()
                key = f"{prefix}/{item.id}/{photo_id}.jpg"
                thumb_key = f"{prefix}/{item.id}/{photo_id}_thumb.jpg"
                await storage.put_object(key, img.data, img.content_type)
                await storage.put_object(thumb_key, img.thumbnail, img.content_type)
                session.add(CataloguePhoto(
                    id=photo_id, item_id=item.id, position=v, is_primary=(v == 0),
                    caption=f"Visuel de démonstration {v + 1}",
                    content_type=img.content_type, width=img.width, height=img.height,
                    size_bytes=len(img.data), storage_key=key, thumbnail_key=thumb_key,
                    source="upload",
                ))
                photos += 1
            created += 1
        # Champs boutique (prix, stock, délai, publication) : seulement s'ils sont encore vides,
        # pour ne pas écraser ce que vous avez modifié à la main.
        priced = 0
        for ref, (price, cost, stock, days) in SHOP.items():
            item = await session.scalar(select(CatalogueItem).where(CatalogueItem.reference == PREFIX + ref))
            if item is None or item.price is not None or item.purchase_price is not None:
                continue
            item.price = price
            item.purchase_price = cost
            item.stock_quantity = stock
            item.delivery_days = days
            item.is_published = ref not in UNPUBLISHED
            priced += 1
        await session.commit()
        print(f"✅ Catalogue : {created} fiche(s) créée(s), {skipped} déjà présente(s), {photos} photo(s), "
              f"{priced} fiche(s) mises en vente.")


async def purge() -> None:
    async with async_session_factory() as session:
        demo = CatalogueItem.reference.like(f"{PREFIX}%")
        keys = [
            k for row in await session.execute(
                select(CataloguePhoto.storage_key, CataloguePhoto.thumbnail_key)
                .join(CatalogueItem).where(demo)
            )
            for k in row
        ]
        res = await session.execute(delete(CatalogueItem).where(demo))
        await session.commit()
        await storage.delete_objects(keys)
        print(f"🗑️  {res.rowcount} fiche(s) DEMO supprimée(s), {len(keys)} fichier(s) retiré(s) du bucket.")
        print("   Les marques/modèles de véhicules créés par le seed sont conservés.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--purge", action="store_true", help="Supprime les fiches DEMO- au lieu d'en créer.")
    args = parser.parse_args()
    asyncio.run(purge() if args.purge else seed())


if __name__ == "__main__":
    main()
