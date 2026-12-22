"""Importe des photos de modèles de véhicules depuis un manifeste JSON.

Usage (dans le conteneur API) :
    docker compose exec api python -m scripts.import_model_photos /chemin/manifest.json
    docker compose exec api python -m scripts.import_model_photos manifest.json --replace

Le manifeste est une liste d'objets :
    {"model_id": "<uuid>", "file": "<chemin de l'image>", "credit": "...", "source_url": "..."}
`file` est relatif au dossier du manifeste. Par défaut, un modèle qui a déjà une photo
est laissé tel quel (une photo envoyée depuis la page Modèles n'est jamais écrasée) ;
--replace remplace la photo existante.
"""
import argparse
import asyncio
import io
import json
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile

from app.database.session import async_session_factory
from app.models.vehicle_model import VehicleModel
from app.services.vehicle_media import VehicleMediaService


async def main(manifest: Path, replace: bool) -> None:
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    done = skipped = failed = 0
    async with async_session_factory() as session:
        service = VehicleMediaService(session)
        for e in entries:
            model = await session.get(VehicleModel, UUID(e["model_id"]))
            if model is None:
                print(f"! modèle introuvable : {e['model_id']}")
                failed += 1
                continue
            if model.photo_id and not replace:
                skipped += 1
                continue
            path = manifest.parent / e["file"]
            try:
                data = path.read_bytes()
                await service.set_model_photo(
                    model.id,
                    UploadFile(io.BytesIO(data), filename=path.name),
                    credit=(e.get("credit") or None),
                    source_url=(e.get("source_url") or None),
                )
                done += 1
                print(f"✓ {model.name}")
            except Exception as exc:  # une image illisible ne bloque pas les autres
                await session.rollback()
                failed += 1
                print(f"! {model.name} : {exc}")
    print(f"Terminé : {done} importée(s), {skipped} déjà illustrée(s), {failed} en erreur.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--replace", action="store_true", help="remplace les photos existantes")
    args = parser.parse_args()
    asyncio.run(main(args.manifest, args.replace))
