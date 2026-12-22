"""Lecture d'un numéro VIN (17 caractères, champ « E » de la carte grise).

Le VIN ne donne pas le modèle exact de façon universelle, mais il donne de façon fiable :
- le constructeur et le pays (WMI, caractères 1 à 3) ;
- l'année modèle (caractère 10, cycle de 30 ans).
On propose ensuite les modèles de la marque reconnue pour finir la sélection.

Les caractères 4 à 8 (VDS) codent le modèle, mais sans table publique : Kickas apprend la sienne
(`vin_patterns`) à chaque véhicule identifié par un client, et l'équipe la valide. Un VIN dont le code
est connu arrive avec un modèle proposé (`suggestion`).
"""
import re
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.catalogue import CatalogueFitment, CatalogueItem
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel
from app.models.vin import VinObservation, VinPattern

VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

# WMI → (marque telle qu'au référentiel, constructeur affiché). Liste orientée parc ivoirien.
WMI: dict[str, tuple[str, str]] = {
    # Chine
    "LGX": ("BYD", "BYD Auto"), "LC0": ("BYD", "BYD Auto"), "LGF": ("BYD", "BYD Auto"),
    "LS5": ("CHANGAN", "Changan"), "LS4": ("CHANGAN", "Changan"), "LDY": ("CHANGAN", "Changan"),
    "LVV": ("CHERY", "Chery"), "LVT": ("CHERY", "Chery"), "LNN": ("CHERY", "Chery"),
    "LGW": ("GREAT WALL", "Great Wall / Haval"),
    "LB3": ("GEELY", "Geely"), "L6T": ("GEELY", "Geely"), "LB2": ("GEELY", "Geely"),
    "LFP": ("FAW", "FAW"), "LFN": ("FAW", "FAW"), "LFB": ("BESTUNE", "FAW (Bestune)"),
    "LJ1": ("JAC", "JAC Motors"), "LJ1E": ("JAC", "JAC Motors"),
    "LDC": ("DONGFENG", "Dongfeng"), "LGA": ("DONGFENG", "Dongfeng"), "LGG": ("DONGFENG", "Dongfeng"),
    "LZW": ("WULING", "SAIC-GM-Wuling"),
    "LSJ": ("MG", "SAIC Motor (MG)"), "LSH": ("MAXUS", "SAIC Maxus"), "LSK": ("MAXUS", "SAIC Maxus"),
    "LNB": ("BAIC", "BAIC"), "LSY": ("BRILLIANCE", "Brilliance"),
    "LMG": ("GAC", "GAC Motor"), "LZG": ("SHACMAN", "Shaanxi Automobile (Shacman)"),
    "LZZ": ("SINOTRUK", "Sinotruk"), "LVB": ("FOTON", "Foton"), "LRD": ("FOTON", "Foton"),
    "LEF": ("JMC", "Jiangling (JMC)"), "LUZ": ("DFSK", "Dongfeng Sokon (DFSK)"),
    "LFZ": ("HONGQI", "FAW Hongqi"),
    # Japon
    "JTD": ("TOYOTA", "Toyota"), "JTE": ("TOYOTA", "Toyota"), "JTF": ("TOYOTA", "Toyota"),
    "JTM": ("TOYOTA", "Toyota"), "JTN": ("TOYOTA", "Toyota"), "JT1": ("TOYOTA", "Toyota"),
    "JT2": ("TOYOTA", "Toyota"), "JT3": ("TOYOTA", "Toyota"), "JTH": ("TOYOTA", "Lexus"),
    "JTK": ("TOYOTA", "Toyota"), "JTL": ("TOYOTA", "Toyota"),
    "JS1": ("SUZUKI", "Suzuki"), "JS2": ("SUZUKI", "Suzuki"), "JS3": ("SUZUKI", "Suzuki"),
    "JSA": ("SUZUKI", "Suzuki"),
    "JN1": ("NISSAN", "Nissan"), "JN8": ("NISSAN", "Nissan"), "JNK": ("NISSAN", "Nissan"),
    "JMB": ("MITSUBISHI", "Mitsubishi"), "JA3": ("MITSUBISHI", "Mitsubishi"), "JA4": ("MITSUBISHI", "Mitsubishi"),
    "JHM": ("HONDA", "Honda"), "JHL": ("HONDA", "Honda"), "JM1": ("MAZDA", "Mazda"), "JMZ": ("MAZDA", "Mazda"),
    "JAA": ("ISUZU", "Isuzu"), "JAL": ("ISUZU", "Isuzu"),
    # Corée
    "KMH": ("HYUNDAI", "Hyundai"), "KM8": ("HYUNDAI", "Hyundai"), "KMF": ("HYUNDAI", "Hyundai (utilitaire)"),
    "KNA": ("KIA", "Kia"), "KNB": ("KIA", "Kia"), "KNC": ("KIA", "Kia"), "KND": ("KIA", "Kia"),
    "KNE": ("KIA", "Kia"),
    # Assemblages hors pays d'origine
    "MR0": ("TOYOTA", "Toyota (Thaïlande)"), "MR1": ("TOYOTA", "Toyota (Thaïlande)"),
    "MR2": ("TOYOTA", "Toyota (Thaïlande)"), "AHT": ("TOYOTA", "Toyota (Afrique du Sud)"),
    "SB1": ("TOYOTA", "Toyota (Royaume-Uni)"), "NMT": ("TOYOTA", "Toyota (Turquie)"),
    "VNK": ("TOYOTA", "Toyota (France)"), "MHF": ("TOYOTA", "Toyota (Indonésie)"),
    "MA3": ("SUZUKI", "Maruti Suzuki (Inde)"), "TSM": ("SUZUKI", "Suzuki (Hongrie)"),
    "MMB": ("MITSUBISHI", "Mitsubishi (Thaïlande)"), "MPA": ("ISUZU", "Isuzu (Thaïlande)"),
    "MAL": ("HYUNDAI", "Hyundai (Inde)"), "TMA": ("HYUNDAI", "Hyundai (Tchéquie)"),
    "MNT": ("NISSAN", "Nissan (Thaïlande)"), "VSK": ("NISSAN", "Nissan (Espagne)"),
    # Europe
    "VF1": ("RENAULT", "Renault"), "VF3": ("PEUGEOT", "Peugeot"), "VF7": ("CITROEN", "Citroën"),
    "UU1": ("DACIA", "Dacia"), "WVW": ("VOLKSWAGEN", "Volkswagen"), "WV1": ("VOLKSWAGEN", "Volkswagen utilitaires"),
    "WV2": ("VOLKSWAGEN", "Volkswagen utilitaires"), "WDB": ("MERCEDES-BENZ", "Mercedes-Benz"),
    "WDD": ("MERCEDES-BENZ", "Mercedes-Benz"), "W1K": ("MERCEDES-BENZ", "Mercedes-Benz"),
    "WBA": ("BMW", "BMW"), "WF0": ("FORD", "Ford (Europe)"), "VSS": ("SEAT", "Seat"),
    "TMB": ("SKODA", "Škoda"), "ZFA": ("FIAT", "Fiat"),
    # Amérique du Nord
    "1FA": ("FORD", "Ford"), "1FT": ("FORD", "Ford"), "1HG": ("HONDA", "Honda (États-Unis)"),
    "4T1": ("TOYOTA", "Toyota (États-Unis)"), "5TD": ("TOYOTA", "Toyota (États-Unis)"),
    "2T1": ("TOYOTA", "Toyota (Canada)"),
}

COUNTRIES = [
    ("A", "H", "Afrique"), ("J", "J", "Japon"), ("K", "K", "Corée du Sud"), ("L", "L", "Chine"),
    ("MA", "ME", "Inde"), ("MF", "MK", "Indonésie"), ("ML", "MR", "Thaïlande"), ("N", "N", "Turquie / Iran"),
    ("S", "S", "Royaume-Uni"), ("T", "T", "Europe centrale"), ("U", "U", "Roumanie"),
    ("VF", "VR", "France"), ("VS", "VW", "Espagne"), ("W", "W", "Allemagne"), ("Z", "Z", "Italie"),
    ("1", "1", "États-Unis"), ("4", "5", "États-Unis"), ("2", "2", "Canada"), ("3", "3", "Mexique"),
    ("9", "9", "Brésil"),
]

YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"   # A = 1980 / 2010, Y = 2000 / 2030, 1 = 2001 / 2031…
TRANSLIT = {**{str(d): d for d in range(10)}, "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "G": 7, "H": 8,
            "J": 1, "K": 2, "L": 3, "M": 4, "N": 5, "P": 7, "R": 9, "S": 2, "T": 3, "U": 4, "V": 5, "W": 6,
            "X": 7, "Y": 8, "Z": 9}
WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]


def normalize(raw: str) -> str:
    v = re.sub(r"[\s\-.]", "", (raw or "").upper())
    return v.replace("O", "0").replace("I", "1").replace("Q", "0")   # lettres interdites dans un VIN


def _country(vin: str) -> str | None:
    two = vin[:2]
    for lo, hi, name in COUNTRIES:
        if len(lo) == 1 and lo <= vin[0] <= hi:
            return name
        if len(lo) == 2 and lo <= two <= hi:
            return name
    return None


def _years(code: str) -> list[int]:
    if code not in YEAR_CODES:
        return []
    i = YEAR_CODES.index(code)
    latest = date.today().year + 1
    return sorted((y for y in (1980 + i, 2010 + i) if y <= latest), reverse=True)


def checksum_ok(vin: str) -> bool:
    total = sum(TRANSLIT[c] * w for c, w in zip(vin, WEIGHTS))
    check = "X" if total % 11 == 10 else str(total % 11)
    return vin[8] == check


def decode(raw: str) -> dict:
    vin = normalize(raw)
    if not VIN_RE.match(vin):
        return {"vin": vin, "valid": False,
                "error": "Un VIN compte 17 caractères (lettres et chiffres, sans I, O ni Q)."}
    hit = WMI.get(vin[:3])
    return {
        "vin": vin, "valid": True, "error": None, "wmi": vin[:3],
        "brand_name": hit[0] if hit else None, "manufacturer": hit[1] if hit else None,
        "country": _country(vin), "years": _years(vin[9]),
        # La clé de contrôle (9e caractère) n'est obligatoire qu'en Amérique du Nord.
        "checksum_ok": checksum_ok(vin) if vin[0] in "12345" else None,
    }


async def lookup(session: AsyncSession, raw: str) -> dict:
    """VIN décodé + marque du référentiel et ses modèles (avec le nombre de pièces publiées)."""
    data = decode(raw)
    data.update(brand=None, models=[])
    if not data["valid"] or not data["brand_name"]:
        return data
    brand = await session.scalar(
        select(VehicleBrand).where(func.upper(VehicleBrand.name) == data["brand_name"])
    )
    if brand is None:
        return data
    counts = dict((await session.execute(
        select(CatalogueFitment.vehicle_model_id, func.count(func.distinct(CatalogueItem.id)))
        .join(CatalogueItem, CatalogueItem.id == CatalogueFitment.item_id)
        .join(VehicleModel, VehicleModel.id == CatalogueFitment.vehicle_model_id)
        .where(CatalogueItem.is_published.is_(True), VehicleModel.brand_id == brand.id)
        .group_by(CatalogueFitment.vehicle_model_id)
    )).all())
    models = await session.scalars(
        select(VehicleModel).where(VehicleModel.brand_id == brand.id).order_by(VehicleModel.name)
    )
    data["brand"] = {"id": brand.id, "name": brand.name, "logo_url": brand.logo_url}
    data["models"] = [
        {"id": m.id, "name": m.name, "thumbnail_url": m.thumbnail_url, "product_count": counts.get(m.id, 0)}
        for m in models
    ]
    data["suggestion"] = await suggest(session, data["vin"], {m["id"] for m in data["models"]})
    sug = data["suggestion"]
    if sug:
        # Le modèle reconnu d'abord ; l'année qui tombe dans celles déjà vues pour ce code, d'abord aussi.
        data["models"].sort(key=lambda m: m["id"] != sug["model_id"])
        lo, hi = sug["year_min"], sug["year_max"]
        if lo is not None and hi is not None:
            data["years"].sort(key=lambda y: not (lo - 1 <= y <= hi + 1))
    return data


# ---------------------------------------------------------------------------
# Table VIN Kickas : apprentissage et suggestion
# ---------------------------------------------------------------------------

# Part minimale des véhicules d'un même code qui doivent désigner le même modèle pour le proposer.
MIN_SHARE = 0.6


def code_of(vin: str) -> tuple[str, str]:
    """(WMI, VDS) : caractères 1-3 et 4-8."""
    return vin[:3], vin[3:8]


async def suggest(session: AsyncSession, vin: str, allowed: set) -> dict | None:
    """Modèle proposé pour ce VIN : validé par l'équipe, déjà identifié (même VIN), ou appris des clients."""
    wmi, vds = code_of(vin)
    patterns = list(await session.scalars(
        select(VinPattern).where(VinPattern.wmi == wmi, VinPattern.vds == vds, VinPattern.status != "rejected")
    ))
    patterns = [p for p in patterns if p.vehicle_model_id in allowed]
    by_model = {p.vehicle_model_id: p for p in patterns}

    def answer(p: VinPattern | None, model_id, confidence: str) -> dict:
        m = p.model if p is not None else None
        return {
            "model_id": model_id, "model_name": m.name if m else None, "confidence": confidence,
            "vins": p.vins if p else 1,
            "year_min": p.year_min if p else None, "year_max": p.year_max if p else None,
        }

    verified = sorted((p for p in patterns if p.status == "verified"), key=lambda p: -p.vins)
    if verified:
        return answer(verified[0], verified[0].vehicle_model_id, "verified")
    seen = await session.get(VinObservation, vin)
    if seen is not None and seen.vehicle_model_id in allowed:
        p = by_model.get(seen.vehicle_model_id)
        out = answer(p, seen.vehicle_model_id, "exact")
        if out["model_name"] is None:
            m = await session.get(VehicleModel, seen.vehicle_model_id)
            out["model_name"] = m.name if m else None
        return out
    total = sum(p.vins for p in patterns)
    best = max(patterns, key=lambda p: p.vins, default=None)
    if best is not None and best.vins > 0 and best.vins / total >= MIN_SHARE:
        return answer(best, best.vehicle_model_id, "learned")
    return None


async def learn(session: AsyncSession, raw_vin: str | None, model_id, year: int | None) -> None:
    """Un véhicule identifié (VIN + modèle) : une voix pour son code. Le dernier modèle connu l'emporte."""
    if not raw_vin or model_id is None:
        return
    vin = normalize(raw_vin)
    if not VIN_RE.match(vin):
        return
    seen = await session.get(VinObservation, vin)
    if seen is None:
        session.add(VinObservation(vin=vin, vehicle_model_id=model_id, year=year))
    elif seen.vehicle_model_id == model_id and seen.year == year:
        return
    else:
        seen.vehicle_model_id, seen.year = model_id, year
    await session.flush()
    await refresh_code(session, *code_of(vin))


async def refresh_code(session: AsyncSession, wmi: str, vds: str) -> None:
    """Recompte, pour un code, combien de VIN différents désignent chaque modèle."""
    prefix = wmi + vds
    rows = (await session.execute(
        select(VinObservation.vehicle_model_id, func.count(), func.min(VinObservation.year),
               func.max(VinObservation.year))
        .where(func.substr(VinObservation.vin, 1, 8) == prefix)
        .group_by(VinObservation.vehicle_model_id)
    )).all()
    stats = {r[0]: r[1:] for r in rows}
    existing = {p.vehicle_model_id: p for p in await session.scalars(
        select(VinPattern).where(VinPattern.wmi == wmi, VinPattern.vds == vds))}
    for model_id, (n, lo, hi) in stats.items():
        p = existing.get(model_id)
        if p is None:
            session.add(VinPattern(wmi=wmi, vds=vds, vehicle_model_id=model_id, vins=n, year_min=lo, year_max=hi))
        else:
            p.vins, p.year_min, p.year_max = n, lo, hi
    for model_id, p in existing.items():
        if model_id not in stats:
            p.vins, p.year_min, p.year_max = 0, None, None
    await session.flush()
