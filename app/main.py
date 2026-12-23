import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.exceptions import register_exception_handlers

# Les routers seront ajoutés étape par étape (marques, modèles, etc.)
from app.api.router.router import api_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Échéances automatiques des commandes (paiement non reçu, retrait non effectué).
    from app.services.pickup_flow import sweeper_loop
    # Pièces suivies par les clients : retour en stock, baisse de prix.
    from app.services.watch import watch_loop
    tasks = [asyncio.create_task(sweeper_loop()), asyncio.create_task(watch_loop())]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


def create_app() -> FastAPI:
    # Notifications push de l'application mobile (envoyées après le commit des transactions).
    from app.services import push
    push.install()

    app = FastAPI(
        lifespan=lifespan,
        title=settings.PROJECT_NAME,
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        docs_url="/docs",
    )
    
    origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
    print(f"DEBUG CORS origins chargées : {origins!r}") 
    app.add_middleware(
        CORSMiddleware,
        allow_origins= origins or ["http://localhost:3000"],  # + l'URL de prod
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    @app.get("/health", tags=["health"])
    async def health():
        return {"status": "ok"}

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    return app


app = create_app()