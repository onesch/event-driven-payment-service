from fastapi import APIRouter, Depends, FastAPI

from src.client_service.dependencies.auth import get_current_client
from src.payment_service.api.v1.payment import router as payment_v1_router


def create_app() -> FastAPI:
    """
    Function for create FastAPI app instance.

    Returns:
        FastAPI: Configured FastAPI app instance.
    """
    app = FastAPI()

    # Public: used by health probes and as a local webhook receiver.
    @app.get("/health")
    @app.post("/health")
    async def health():
        return {"status": "ok"}

    # Routers: everything under /api/v1 requires a client's API key.
    api_v1_router = APIRouter(
        prefix="/api/v1",
        dependencies=[Depends(get_current_client)],
    )
    api_v1_router.include_router(payment_v1_router)
    app.include_router(api_v1_router)

    return app

app = create_app()
