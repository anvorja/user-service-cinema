"""
Las pruebas usan un Postgres y un Redis desechables: cada corrida empieza con el esquema vacío y cada prueba vacía las
tablas y Redis. Se fijan aquí, encima de cualquier variable o .env, para no tocar nunca la base de desarrollo.
En CI son los contenedores del job; en local, los del README (sección Pruebas).
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://ci:ci@localhost:5432/ci")
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ["JWT_SECRET"] = "secreto-de-pruebas-de-32-caracteres-minimo"
os.environ["INTERNAL_SERVICE_TOKEN"] = "interno-de-pruebas"
os.environ["AUTH_SERVICE_URL"] = "http://auth.pruebas"
os.environ["BOOKING_SERVICE_URL"] = "http://booking.pruebas"
os.environ["KAFKA_ENABLED"] = "false"

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import jwt  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.api import routes  # noqa: E402
from app.core import redis_client  # noqa: E402
from app.core.database import SessionLocal, engine  # noqa: E402
from app.kafka import consumer  # noqa: E402
from app.main import app, prepare_database  # noqa: E402
from app.models.outbox import OutboxEvent  # noqa: E402

INTERNO = {"X-Internal-Token": "interno-de-pruebas"}


@pytest.fixture(scope="session", autouse=True)
def _esquema():
    assert engine.url.database == "ci" or "test" in engine.url.database, "Las pruebas solo corren en una base de pruebas"
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    prepare_database()


@pytest.fixture(autouse=True)
def _limpio():
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, user_outbox RESTART IDENTITY CASCADE"))
    redis_client._client = None
    redis_client._get_client().flushdb()
    yield
    redis_client._client = None


@pytest.fixture
def client():
    # Sin «with»: no arranca el lifespan (Kafka y outbox), solo la API.
    return TestClient(app)


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def servicios(monkeypatch):
    """Responde por auth-service y booking-service: cada prueba pone su función en servicios.handler."""
    class Servicios:
        handler = None
        peticiones: list[httpx.Request] = []

    def transporte(request):
        Servicios.peticiones.append(request)
        return Servicios.handler(request)

    real = httpx.Client
    monkeypatch.setattr(routes.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(transporte), **kw))
    return Servicios


def registrado(user_id=1, email="ana@cinemaplus.co", role="customer"):
    """El usuario llega como lo publica auth-service en user.registered."""
    asyncio.run(consumer._HANDLERS["user.registered"]({
        "id": user_id, "email": email, "first_name": "Ana", "last_name": "Pérez", "phone": "3001234567", "role": role,
    }, SessionLocal))


def token(email="ana@cinemaplus.co", tipo="access", minutos=30):
    exp = datetime.now(timezone.utc) + timedelta(minutes=minutos)
    return jwt.encode({"sub": email, "type": tipo, "exp": exp}, "secreto-de-pruebas-de-32-caracteres-minimo", algorithm="HS256")


def bearer(valor=None):
    return {"Authorization": f"Bearer {valor or token()}"}


def outbox(db, topic):
    return [e.payload for e in db.query(OutboxEvent).filter(OutboxEvent.topic == topic).order_by(OutboxEvent.id)]
