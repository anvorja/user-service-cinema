"""Cómo se leen los orígenes permitidos (CORS) desde el entorno: coma, JSON o lista."""
import pytest

from app.core.config import Settings


@pytest.mark.parametrize("valor, esperado", [
    ("http://a.co, http://b.co", ["http://a.co", "http://b.co"]),
    ('["http://a.co", "http://b.co"]', ["http://a.co", "http://b.co"]),
    (["http://a.co"], ["http://a.co"]),
    ("[no es json", ["[no es json"]),
    ("", []),
])
def test_origenes_cors(valor, esperado):
    assert Settings.assemble_cors_origins(valor) == esperado


def test_origenes_cors_de_otro_tipo_no_se_aceptan():
    with pytest.raises(ValueError):
        Settings.assemble_cors_origins(42)
