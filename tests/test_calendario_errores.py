import urllib.error

import pytest

import calendario as ca
import sheets_utils as sh

CLAVE = "sb_secret_de_mentira"


def _sincronizar(monkeypatch, url, falla=None):
    def leer(u, k):
        raise falla

    monkeypatch.setattr(sh, "_acceso_calendario", lambda: (url, CLAVE))
    monkeypatch.setattr(ca, "leer_gastos", leer)
    sh.sincronizar_calendario.clear()
    try:
        return sh.sincronizar_calendario()["error"]
    finally:
        sh.sincronizar_calendario.clear()


def test_variables_intercambiadas_se_explican_sin_mostrar_la_clave(monkeypatch):
    error = _sincronizar(monkeypatch, CLAVE, AssertionError("no debe consultar"))
    assert "CALENDARIO_SUPABASE_URL" in error and CLAVE not in error


@pytest.mark.parametrize("falla", [
    ValueError(f"Invalid header value {CLAVE}"),
    urllib.error.HTTPError(f"https://x/{CLAVE}", 401, CLAVE, {}, None),
])
def test_ningun_error_muestra_la_clave(monkeypatch, falla):
    error = _sincronizar(monkeypatch, "https://x.supabase.co", falla)
    assert error and CLAVE not in error
