"""Redis caído y mensajes de Kafka que fallan."""
import asyncio

import pytest

from app.core import redis_client
from app.core.config import settings
from app.core.database import SessionLocal
from app.kafka import consumer
from tests.conftest import bearer, outbox, registrado


def test_sin_redis_la_api_sigue(client, monkeypatch):
    registrado()
    monkeypatch.setattr(settings, "REDIS_URL", "")
    redis_client._client = None
    assert client.get("/api/v1/users/me", headers=bearer()).status_code == 200


def test_evento_incompleto_falla_y_va_a_la_cola_de_errores(db):
    with pytest.raises(KeyError):
        asyncio.run(consumer._HANDLERS["user.registered"]({"id": 1}, SessionLocal))
    consumer._send_to_dlq("user.registered", b'{"id": 1}', KeyError("email"), SessionLocal)
    [evento] = outbox(db, "user.registered.dlq")
    assert evento["original_payload"] == {"id": 1} and evento["original_topic"] == "user.registered"
