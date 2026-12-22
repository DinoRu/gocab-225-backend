"""Ajoute au référentiel les principales marques et modèles de véhicules chinois.

Usage (dans le conteneur API) :
    docker compose exec api python -m scripts.seed_vehicles_cn            # ajoute (idempotent)
    docker compose exec api python -m scripts.seed_vehicles_cn --dry-run  # affiche sans écrire

Rien n'est supprimé ni renommé. Une marque / un modèle déjà présent est reconnu sans tenir
compte de la casse, des espaces ni des tirets (« TIGGO2 » = « Tiggo 2 ») : il est conservé tel quel.
La liste est indicative (modèles courants sur le marché africain) et peut être complétée
depuis les pages Marques / Modèles.
"""
import argparse
import asyncio
import re

from sqlalchemy import select

from app.database.session import async_session_factory
from app.models.vehicle_brand import VehicleBrand
from app.models.vehicle_model import VehicleModel

VEHICLES: dict[str, list[str]] = {
    # Groupe FAW
    "BESTUNE": ["B30", "B50", "B70", "T33", "T55", "T77", "T99", "NAT", "E01"],
    "FAW": ["V80", "Jiefang J6", "Jiefang J7", "Tiger V"],
    "HONGQI": ["H5", "H9", "HS5", "HS7", "E-HS9"],
    # Groupe Chery
    "CHERY": [
        "QQ", "Arrizo 5", "Arrizo 6", "Arrizo 8", "Tiggo 2", "Tiggo 3", "Tiggo 4",
        "Tiggo 7", "Tiggo 8", "Tiggo 8 Pro", "Tiggo 9",
    ],
    "JETOUR": ["X70", "X90", "Dashing", "T2"],
    "EXEED": ["TXL", "LX", "VX", "RX"],
    "OMODA": ["C5", "E5"],
    "JAECOO": ["J7", "J8"],
    # Geely
    "GEELY": [
        "Emgrand", "Emgrand GS", "GX3 Pro", "Coolray", "Azkarra", "Okavango", "Tugella",
        "Monjaro", "Starray",
    ],
    # Changan
    "CHANGAN": [
        "Alsvin", "Eado", "CS15", "CS35 Plus", "CS55 Plus", "CS75 Plus", "CS85", "CS95",
        "UNI-K", "UNI-T", "Hunter",
    ],
    # Great Wall Motors
    "GREAT WALL": ["Wingle 5", "Wingle 7", "Steed", "Poer"],
    "HAVAL": ["H2", "H6", "H9", "Jolion", "Dargo", "M6"],
    # JAC
    "JAC": ["J4", "J7", "S2", "S3", "S4", "S7", "T6", "T8", "Sunray", "N-Series"],
    # BYD
    "BYD": ["F3", "Dolphin", "Seal", "Atto 3", "Song Plus", "Yuan Plus", "Tang", "Han", "Shark"],
    # Dongfeng
    "DONGFENG": ["Rich 6", "AX7", "Mage", "T5 EVO", "Captain-T"],
    "DFSK": ["Glory 500", "Glory 580", "Fengon 5", "C31", "C32", "K01"],
    # SAIC
    "MG": ["MG3", "MG5", "MG ZS", "MG HS", "MG4", "RX5", "GT"],
    "MAXUS": ["T60", "T90", "D60", "G10", "V80"],
    "WULING": ["Hongguang", "Hongguang Mini EV", "Almaz", "Confero"],
    # GAC
    "GAC": ["GS3", "GS4", "GS8", "GA4", "GA6", "Emkoo", "Empow"],
    # BAIC
    "BAIC": ["X35", "X55", "BJ40", "BJ60", "D20"],
    # Utilitaires et poids lourds
    "FOTON": ["Tunland", "View", "Gratour", "Sauvana", "Aumark", "Auman"],
    "JMC": ["Vigus", "Boarding", "Carrying", "Grand Avenue"],
    "SINOTRUK": ["HOWO A7", "HOWO T5G", "HOWO TX", "Sitrak C7H"],
    "SHACMAN": ["X3000", "F3000", "H3000", "L3000"],
    # Autres
    "KAIYI": ["X3", "X3 Pro", "Showjet"],
    "LIFAN": ["320", "520", "620", "X50", "X60"],
    "BRILLIANCE": ["H230", "H330", "V5"],
}


def norm(name: str) -> str:
    return re.sub(r"[\s\-_.]+", "", name).lower()


async def seed(dry_run: bool) -> None:
    async with async_session_factory() as session:
        brands = {norm(b.name): b for b in await session.scalars(select(VehicleBrand)) if b.name}
        existing_models: dict = {}
        for m in await session.scalars(select(VehicleModel)):
            existing_models.setdefault(m.brand_id, set()).add(norm(m.name))

        new_brands = new_models = 0
        for brand_name, models in VEHICLES.items():
            brand = brands.get(norm(brand_name))
            if brand is None:
                brand = VehicleBrand(name=brand_name)
                session.add(brand)
                await session.flush()
                brands[norm(brand_name)] = brand
                new_brands += 1
                print(f"+ marque  {brand_name}")
            known = existing_models.setdefault(brand.id, set())
            for model_name in models:
                if norm(model_name) in known:
                    continue
                session.add(VehicleModel(brand_id=brand.id, name=model_name))
                known.add(norm(model_name))
                new_models += 1
                print(f"  + modèle {brand.name} {model_name}")

        if dry_run:
            await session.rollback()
            print(f"\n[simulation] {new_brands} marque(s) et {new_models} modèle(s) seraient ajoutés.")
        else:
            await session.commit()
            print(f"\n{new_brands} marque(s) et {new_models} modèle(s) ajoutés.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="affiche sans rien écrire")
    asyncio.run(seed(parser.parse_args().dry_run))


if __name__ == "__main__":
    main()
