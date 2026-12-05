"""Rutas /internal que usa admin-service."""
from tests.conftest import INTERNO, outbox, registrado


def test_sin_token_interno_no_se_entra(client):
    registrado()
    assert client.get("/api/v1/users/internal").status_code == 401
    assert client.get("/api/v1/users/internal", headers={"X-Internal-Token": "otro"}).status_code == 401


def test_lista_busca_y_oculta_inactivos(client):
    registrado(1, "ana@cinemaplus.co")
    registrado(2, "luis@cinemaplus.co")
    client.patch("/api/v1/users/internal/2/toggle", headers=INTERNO)
    assert [u["id"] for u in client.get("/api/v1/users/internal", headers=INTERNO).json()] == [1]
    todos = client.get("/api/v1/users/internal?include_inactive=true", headers=INTERNO).json()
    assert sorted(u["id"] for u in todos) == [1, 2]
    luis = client.get("/api/v1/users/internal?include_inactive=true&search=LUIS", headers=INTERNO).json()
    assert [u["email"] for u in luis] == ["luis@cinemaplus.co"]


def test_lookup_y_por_id(client):
    registrado()
    assert client.get("/api/v1/users/internal/lookup?email=ana@cinemaplus.co", headers=INTERNO).json()["id"] == 1
    assert client.get("/api/v1/users/internal/lookup?email=x@cinemaplus.co", headers=INTERNO).status_code == 404
    assert client.get("/api/v1/users/internal/1", headers=INTERNO).json()["email"] == "ana@cinemaplus.co"
    assert client.get("/api/v1/users/internal/99", headers=INTERNO).status_code == 404


def test_toggle_desactiva_reactiva_y_avisa(client, db):
    registrado()
    assert client.patch("/api/v1/users/internal/1/toggle", headers=INTERNO).json()["is_active"] is False
    assert client.patch("/api/v1/users/internal/1/toggle", headers=INTERNO).json()["is_active"] is True
    assert outbox(db, "user.deactivated") == [{"user_id": 1}]
    assert outbox(db, "user.reactivated") == [{"user_id": 1}]
    assert client.patch("/api/v1/users/internal/99/toggle", headers=INTERNO).status_code == 404
