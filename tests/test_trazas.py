"""La traza de una petición sigue por HTTP y Kafka: el id vuelve al cliente, va a los otros servicios y sale con el
evento; el consumidor la continúa."""
import asyncio
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from sqlalchemy import text

from app.core import telemetry
from app.core.config import settings
from app.core.database import engine
from app.kafka import producer
from app.models.outbox import OutboxEvent, upgrade_outbox
from tests.conftest import INTERNO, bearer, registrado, token

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACEPARENT = f"00-{TRACE_ID}-00f067aa0ba902b7-01"


class _Producer:
    def __init__(self):
        self.sent = []

    async def send_and_wait(self, topic, value, key=None, headers=None):
        self.sent.append((topic, dict(headers or [])))


def _fake_producer(monkeypatch):
    fake = _Producer()

    async def _get_producer():
        return fake
    monkeypatch.setattr(producer, "_get_producer", _get_producer)
    return fake


def test_la_respuesta_trae_el_id_de_la_peticion(client):
    request_id = client.get("/api/v1/users/me", headers=bearer()).headers[telemetry.REQUEST_ID_HEADER]
    assert len(request_id) == 32 and int(request_id, 16)


def test_la_traza_sigue_en_el_evento_y_sale_a_kafka(client, db, monkeypatch):
    registrado()
    r = client.patch("/api/v1/users/internal/1/toggle", headers={**INTERNO, "traceparent": TRACEPARENT})
    assert r.headers[telemetry.REQUEST_ID_HEADER] == TRACE_ID
    event = db.query(OutboxEvent).filter(OutboxEvent.topic == "user.deactivated").one()
    assert TRACE_ID in event.trace_context["traceparent"]

    fake = _fake_producer(monkeypatch)
    asyncio.run(producer._publish_pending())

    topic, headers = fake.sent[0]
    assert topic == "user.deactivated" and TRACE_ID in headers["traceparent"].decode()


def test_la_traza_sigue_en_la_llamada_a_otro_servicio(client, monkeypatch):
    """Con un servidor de verdad: la instrumentación de httpx va en su transporte, que un MockTransport reemplaza."""
    recibidos = {}

    class Auth(BaseHTTPRequestHandler):
        def do_PUT(self):
            recibidos.update(self.headers)
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    servidor = HTTPServer(("127.0.0.1", 0), Auth)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "AUTH_SERVICE_URL", f"http://127.0.0.1:{servidor.server_port}")
    registrado()
    try:
        r = client.put("/api/v1/users/me/password", headers={**bearer(token()), "traceparent": TRACEPARENT},
                       json={"current_password": "a", "new_password": "nueva123"})
    finally:
        servidor.shutdown()
    assert r.status_code == 204
    assert TRACE_ID in recibidos["traceparent"]


def test_un_evento_sin_traza_sale_sin_encabezados(db, monkeypatch):
    db.add(OutboxEvent(topic="user.deactivated", payload={"user_id": 1}))
    db.commit()
    fake = _fake_producer(monkeypatch)
    asyncio.run(producer._publish_pending())
    assert fake.sent == [("user.deactivated", {})]


def test_el_consumidor_continua_la_traza_y_la_pone_en_los_logs(caplog):
    caplog.handler.addFilter(telemetry._TraceIdFilter())
    with caplog.at_level(logging.INFO), telemetry.consuming("user.registered", [("traceparent", TRACEPARENT.encode())]):
        assert telemetry.current_trace_id() == TRACE_ID
        logging.getLogger("prueba").info("procesando")
    assert caplog.records[-1].trace_id == TRACE_ID


def test_agrega_la_columna_a_una_outbox_que_ya_existia(db):
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE user_outbox DROP COLUMN trace_context"))
    upgrade_outbox(engine)
    upgrade_outbox(engine)  # Cada arranque la vuelve a pedir: no debe fallar si ya está.
    db.add(OutboxEvent(topic="user.deactivated", payload={"user_id": 1}, trace_context={"traceparent": TRACEPARENT}))
    db.commit()
