"""El perfil del usuario: lo crea el evento de auth-service y lo cambia el usuario."""
import httpx

from app.core import redis_client
from tests.conftest import bearer, outbox, registrado, token


def test_el_perfil_nace_del_evento_de_auth(client):
    registrado()
    r = client.get("/api/v1/users/me", headers=bearer())
    assert r.status_code == 200
    assert r.json()["full_name"] == "Ana Pérez" and r.json()["role"] == "customer"


def test_el_evento_repetido_no_duplica_ni_falla(client):
    registrado()
    registrado()
    assert len(client.get("/api/v1/users/internal", headers={"X-Internal-Token": "interno-de-pruebas"}).json()) == 1


def test_los_usuarios_del_escaner_tambien_llegan(client):
    # auth-service crea cuentas con rol scanner; antes el tipo userrole no lo tenía y el evento iba a la cola de errores.
    registrado(email="porteria@cinemaplus.co", role="scanner")
    assert client.get("/api/v1/users/me", headers=bearer(token("porteria@cinemaplus.co"))).json()["role"] == "scanner"


def test_cambiar_nombre_y_celular(client):
    registrado()
    r = client.put("/api/v1/users/me", headers=bearer(), json={"first_name": "Ana María", "phone": "3109876543"})
    assert r.status_code == 200
    assert r.json()["full_name"] == "Ana María Pérez" and r.json()["phone"] == "3109876543"
    assert client.put("/api/v1/users/me", headers=bearer(), json={"first_name": ""}).status_code == 422


def test_borrar_la_cuenta_la_desactiva_y_avisa_a_auth(client, db):
    registrado()
    assert client.delete("/api/v1/users/me", headers=bearer()).status_code == 204
    assert outbox(db, "user.deactivated") == [{"user_id": 1}]
    assert client.get("/api/v1/users/me", headers=bearer()).status_code == 401


def test_tokens_que_no_abren_la_api(client):
    registrado()
    assert client.get("/api/v1/users/me", headers=bearer(token(tipo="refresh"))).status_code == 401
    assert client.get("/api/v1/users/me", headers=bearer(token(minutos=-1))).status_code == 401
    assert client.get("/api/v1/users/me", headers=bearer(token("nadie@cinemaplus.co"))).status_code == 401
    # El que auth-service puso en la lista negra al cerrar sesión.
    redis_client._get_client().set(f"blacklist:{redis_client.hashlib.sha256(token().encode()).hexdigest()}", "1")
    assert client.get("/api/v1/users/me", headers=bearer()).status_code == 401


def test_cambio_de_contrasena_lo_hace_auth(client, servicios):
    registrado()
    servicios.handler = lambda req: httpx.Response(204)
    t = token()
    r = client.put("/api/v1/users/me/password", headers=bearer(t), json={"current_password": "a", "new_password": "nueva123"})
    assert r.status_code == 204
    [req] = servicios.peticiones
    assert req.url == "http://auth.pruebas/api/v1/auth/password" and req.headers["Authorization"] == f"Bearer {t}"


def test_cambio_de_contrasena_entrega_la_sesion_nueva_de_auth(client, servicios):
    """auth cierra todas las sesiones y entrega una nueva: llega tal cual a quien la cambió."""
    registrado()
    sesion = {"access_token": "nuevo-a", "refresh_token": "nuevo-r", "token_type": "bearer"}
    servicios.handler = lambda req: httpx.Response(200, json=sesion)
    r = client.put("/api/v1/users/me/password", headers=bearer(), json={"current_password": "a", "new_password": "nueva123"})
    assert r.status_code == 200 and r.json() == sesion


def test_cambio_de_contrasena_con_auth_caido_o_rechazando(client, servicios):
    registrado()
    datos = {"current_password": "a", "new_password": "nueva123"}
    servicios.handler = lambda req: httpx.Response(400, json={"detail": "Contraseña actual incorrecta"})
    r = client.put("/api/v1/users/me/password", headers=bearer(), json=datos)
    assert r.status_code == 400 and r.json()["detail"] == "Contraseña actual incorrecta"

    def caido(req):
        raise httpx.ConnectError("sin red", request=req)
    servicios.handler = caido
    assert client.put("/api/v1/users/me/password", headers=bearer(), json=datos).status_code == 502


def test_mis_compras_las_trae_booking(client, servicios):
    registrado()
    compra = {
        "id": 7, "movie_id": 3, "movie": {"id": 3, "title": "Dune"}, "quantity": 1, "total_amount": 20000,
        "status": "confirmed", "tickets": [], "created_at": "2026-12-01T20:00:00Z",
    }
    servicios.handler = lambda req: httpx.Response(200, json=[compra])
    r = client.get("/api/v1/users/me/purchases?status=confirmed", headers=bearer())
    assert r.status_code == 200 and r.json()[0]["movie"]["title"] == "Dune"
    [req] = servicios.peticiones
    assert req.url.path == "/api/v1/purchases/internal/users/1/purchases"
    assert req.url.params["status"] == "confirmed" and req.headers["X-Internal-Token"] == "interno-de-pruebas"


def test_mis_compras_con_booking_caido(client, servicios):
    registrado()

    def caido(req):
        raise httpx.ConnectError("sin red", request=req)
    servicios.handler = caido
    assert client.get("/api/v1/users/me/purchases", headers=bearer()).status_code == 502
    servicios.handler = lambda req: httpx.Response(500)
    assert client.get("/api/v1/users/me/purchases", headers=bearer()).status_code == 502


def _sin(campo):
    """Un token bien firmado al que le falta un claim."""
    from datetime import datetime, timedelta, timezone
    from tests import claves
    claims = {"sub": "ana@cinemaplus.co", "type": "access", "iss": claves.ISSUER,
              "exp": datetime.now(timezone.utc) + timedelta(minutes=30)}
    del claims[campo]
    return claves.firmar(claims)


def test_token_sin_tipo_vencimiento_o_emisor_no_abre_la_api(client):
    for campo in ("type", "exp", "iss"):
        assert client.get("/api/v1/users/me", headers=bearer(_sin(campo))).status_code == 401, campo
