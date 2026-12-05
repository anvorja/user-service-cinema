# app/main.py
import asyncio
import logging
import time

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import BackgroundSession, engine, one_at_a_time
from app.api.routes import router
from app.core import telemetry

telemetry.setup_logging()
logger = logging.getLogger(__name__)

_consumer_task: asyncio.Task | None = None


def prepare_database() -> None:
    """Crea las tablas de cinema_users y completa el tipo userrole en bases creadas antes del rol scanner."""
    from app.models.user import User
    from app.models.outbox import OutboxEvent, upgrade_outbox
    with one_at_a_time():
        User.__table__.create(bind=engine, checkfirst=True)
        OutboxEvent.__table__.create(bind=engine, checkfirst=True)
        upgrade_outbox(engine)
        with engine.begin() as connection:
            connection.execute(text("ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'scanner'"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _consumer_task
    logger.info("User Service starting...")

    prepare_database()

    # Kafka: producer (publica user.deactivated) + consumer (recibe user.registered)
    from app.kafka.producer import run_outbox
    from app.kafka.consumer import start_consumer
    outbox_task = asyncio.create_task(run_outbox())
    _consumer_task = asyncio.create_task(start_consumer(BackgroundSession))

    yield

    if _consumer_task:
        _consumer_task.cancel()
        try:
            await _consumer_task
        except asyncio.CancelledError:
            pass
    outbox_task.cancel()
    try:
        await outbox_task
    except asyncio.CancelledError:
        pass
    logger.info("User Service shutting down")


app = FastAPI(
    title="User Service",
    description="Perfil de usuario — DB propia cinema_users",
    version=settings.VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

telemetry.setup(app, "user-service")

# Métricas de Prometheus (latencia/conteo por endpoint) en /metrics
Instrumentator().instrument(app).expose(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    # Sin credenciales: la web manda el token en Authorization, y BACKEND_CORS_ORIGINS vale "*" si no se configura.
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def logging_middleware(request: Request, call_next):
    # El id de la petición es el trace_id: va en cada línea de log y vuelve en X-Request-Id (app/core/telemetry.py).
    start = time.time()
    logger.info("%s %s", request.method, request.url.path)
    response = await call_next(request)
    logger.info("%s | %.2fs", response.status_code, time.time() - start)
    return response


app.include_router(router)


@app.get("/health", tags=["Health"])
def health_check():
    try:
        with Session(engine) as db:
            db.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception as err:
        logger.error("DB health check failed: %s", err)
        db_status = "disconnected"

    consumer_running = _consumer_task is not None and not _consumer_task.done()

    return {
        "status": "healthy" if db_status == "connected" else "degraded",
        "version": settings.VERSION,
        "database": db_status,
        "kafka_consumer": "running" if consumer_running else "stopped",
    }
