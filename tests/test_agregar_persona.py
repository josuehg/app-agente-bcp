"""
Personal: al agregar a alguien se relee la hoja, para no dar por guardado a quien no quedo.
Sin credenciales ni conexion: la hoja es simulada.
"""

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import sheets_utils as sh

RAIZ = Path(__file__).resolve().parent.parent
LEONARDO = {"nombre": "Leonardo Paz", "local": "Fau-H4900", "alias": "", "activo": "Sí"}


class Hoja:
    def __init__(self):
        self.filas = [list(sh.COLUMNAS_PERSONAL), ["Ruth Pari", "ZolB-H4863", "Ruth", "Sí", "31", "1"]]
        self.pierde = False

    def append_row(self, fila, table_range=None):
        assert table_range == "A1"
        if not self.pierde:
            self.filas.append([str(v) for v in fila])

    def get_all_values(self):
        return [list(f) for f in self.filas]

    def get_all_records(self):
        return [dict(zip(self.filas[0], f)) for f in self.filas[1:]]


@pytest.fixture
def hoja(monkeypatch):
    h = Hoja()
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda *a: h)
    sh.get_personal_df.clear()
    yield h
    sh.get_personal_df.clear()


def test_devuelve_la_fila_donde_quedo(hoja):
    assert sh.guardar_persona(LEONARDO) == 3
    assert "Leonardo Paz" in set(sh.get_personal_df()["nombre"])


def test_si_no_quedo_en_la_hoja_avisa(hoja):
    hoja.pierde = True
    with pytest.raises(RuntimeError):
        sh.guardar_persona(LEONARDO)


@pytest.fixture
def pantalla(hoja, monkeypatch):
    class Vacia:
        def __call__(self):
            return pd.DataFrame()

        def clear(self):
            pass

    monkeypatch.setattr(sh, "get_encuestas_df", Vacia())
    monkeypatch.setattr(sh, "get_ajustes_df", Vacia())
    monkeypatch.setattr(sh, "sincronizar_calendario", lambda: None)
    fuente = (RAIZ / "pages" / "7_Dashboard.py").read_text(encoding="utf8")
    bloque = fuente[fuente.index("with tab_personal:"):fuente.index("with tab_operaciones:")]
    app = AppTest.from_string(
        "import datetime as dt\nimport pandas as pd\nimport streamlit as st\nimport cuadre\nimport reportes as rp\n"
        "import sheets_utils as sh\n"
        "df = pd.DataFrame([{'id': '1', 'nombre_original': 'Ruth', 'nombre': 'Ruth Pari', 'local': 'ZolB-H4863', 'local_original': 'ZolB-H4863',"
        " 'fecha': dt.date(2026, 12, 20), 'turno': 'Tarde'}])\n"
        "desde, hasta = dt.date(2026, 12, 1), dt.date(2026, 12, 26)\n"
        "config_df = pd.DataFrame({'local': ['ZolB-H4863', 'Fau-H4900']})\n"
        "tab_personal = st.container()\n" + bloque, default_timeout=30).run()
    assert not app.exception
    next(t for t in app.text_input if "persona nueva" in t.label).set_value("Leonardo Paz")
    return app


def _agregar(app):
    next(b for b in app.button if b.label == "Agregar persona").click()
    app.run()
    assert not app.exception
    return app


def test_el_mensaje_de_guardado_queda_a_la_vista(pantalla):
    app = _agregar(pantalla)
    assert any("Leonardo Paz quedó guardado" in m.value and "fila 3" in m.value for m in app.success)


def test_si_no_se_guardo_sale_el_error_y_no_el_exito(pantalla, hoja):
    hoja.pierde = True
    app = _agregar(pantalla)
    assert any("No se pudo confirmar que Leonardo Paz" in m.value for m in app.error)
    assert not any("quedó guardado en" in m.value for m in app.success)
