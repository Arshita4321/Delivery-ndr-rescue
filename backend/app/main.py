import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.conversations import router as conversations_router
from app.api.evaluation import router as evaluation_router
from app.api.shipments import router as shipments_router
from app.config import get_settings
from app.models.database import init_db
from app.services.agent import NDRAgent
from app.services.scheduler import worker_loop
from app.services.tms import TMSClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def create_app() -> FastAPI:
    get_settings.cache_clear()
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine, session_factory = init_db(settings.database_url)
        tms_client = TMSClient(
            settings.tms_base_url,
            settings.tms_api_key,
            rate_limit_per_min=settings.tms_rate_limit_per_min,
            timeout_seconds=settings.tms_timeout_seconds,
        )
        agent = NDRAgent(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            input_cost_per_1m_inr=settings.llm_input_cost_per_1m_inr,
            output_cost_per_1m_inr=settings.llm_output_cost_per_1m_inr,
        )
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.tms_client = tms_client
        app.state.agent = agent

        stop_event = asyncio.Event()
        worker_task = None
        if settings.enable_background_worker:
            worker_task = asyncio.create_task(
                worker_loop(
                    session_factory,
                    tms_client,
                    poll_interval_seconds=settings.poll_interval_seconds,
                    stop_event=stop_event,
                )
            )
        try:
            yield
        finally:
            stop_event.set()
            if worker_task:
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass
            await tms_client.aclose()
            engine.dispose()

    app = FastAPI(title="Dellivery NDR Rescue API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(shipments_router)
    app.include_router(conversations_router)
    app.include_router(evaluation_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
