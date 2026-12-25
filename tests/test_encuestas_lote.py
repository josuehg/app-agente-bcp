"""
Incentivos: filtrar las encuestas habilitadas para pago y cambiar varias a la vez.
Sin credenciales ni conexion: la hoja es simulada.
"""

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import gspread
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import sheets_utils as sh

RAIZ = Path(__file__).resolve().parent.parent


class Hoja:
    def __init__(self, ids):
        self.celdas = {(1, 1): "id"}
        self.celdas.update({(n, 1): i for n, i in enumerate(ids, start=2)})
        self.lecturas = self.escrituras = 0
        self.pierde = False

    def col_values(self, col):
        self.lecturas += 1
        return [self.celdas.get((f, col), "") for f in range(1, max(f for f, _ in self.celdas) + 1)]

    def batch_update(self, cambios, raw):
        self.escrituras += 1
        if not self.pierde:
            for c in cambios:
                self.celdas[gspread.utils.a1_to_rowcol(c["range"])] = c["values"][0][0]

    def batch_get(self, rangos):
        return [[[self.celdas.get(gspread.utils.a1_to_rowcol(r), "")]] for r in rangos]

    def valor(self, fila, columna):
        return self.celdas.get((fila, sh.COLUMNAS_ENCUESTAS.index(columna) + 1))


@pytest.fixture
def hoja(monkeypatch):
    h = Hoja(["a", "b", "c"])
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda *a: h)
    return h


def test_cambia_varias_con_una_lectura_y_una_escritura(hoja):
    assert sh.actualizar_encuestas(["a", "c", "a"], "Pagada", "Yape") == 2
    assert (hoja.valor(2, "estado_pago"), hoja.valor(4, "estado_pago")) == ("Pagada", "Pagada")
    assert hoja.valor(4, "medio_pago") == "Yape"
    assert hoja.valor(3, "estado_pago") is None
    assert (hoja.lecturas, hoja.escrituras) == (1, 1)


def test_si_falta_una_no_cambia_ninguna(hoja):
    with pytest.raises(ValueError):
        sh.actualizar_encuestas(["a", "zz"], "Pagada")
    assert hoja.escrituras == 0


def test_si_la_hoja_no_guardo_avisa(hoja):
    hoja.pierde = True
    with pytest.raises(RuntimeError):
        sh.actualizar_encuestas(["a"], "Pagada")


# ---- la pantalla
def _encuestas():
    def e(i, fecha, local, nombre, pago):
        return {"id": i, "timestamp": pd.Timestamp(fecha), "fecha": dt.date.fromisoformat(fecha), "local": local,
                "nombre": nombre, "nombre_original": nombre, "nota": 10, "incentivo": 10.0, "estado_pago": pago,
                "captura_correo": "", "captura_mensaje_exito": "", "observaciones": "", "medio_pago": "Yape"}
    return pd.DataFrame([
        e("ok1", "2026-10-05", "Colon-H0715", "Ana", "Pendiente"),
        e("ok2", "2026-11-06", "Colon-H0715", "Luis", "Pendiente"),
        e("baja", "2026-11-07", "Fer217-H0716", "Rosa", "Pendiente"),
        e("espera", "2026-12-01", "Colon-H0715", "Ana", "Pendiente"),
        e("pagada", "2026-10-02", "Colon-H0715", "Ana", "Pagada"),
    ])


@pytest.fixture
def pantalla(monkeypatch):
    notas = pd.DataFrame(
        [["2026-10", "Colon-H0715", 100.0, "x", "", "Final", ""], ["2026-11", "Colon-H0715", 88.8, "x", "", "Final", ""],
         ["2026-11", "Fer217-H0716", 33.3, "x", "", "Final", ""], ["2026-12", "Colon-H0715", 75.0, "x", "", "Parcial", "24/12"]],
        columns=sh.COLUMNAS_NOTAS,
    )
    # Solo el bloque de Incentivos: el resto del Dashboard no participa.
    fuente = (RAIZ / "pages" / "7_Dashboard.py").read_text(encoding="utf8")
    bloque = fuente[fuente.index("with tab_incentivos:"):fuente.index("with tab_personal:")]
    guion = ("import hashlib\nimport pandas as pd\nimport streamlit as st\nimport sheets_utils as sh\n"
             "config_df = pd.DataFrame({'local': ['Colon-H0715', 'Fer217-H0716']})\n"
             "tab_incentivos = st.container()\n" + bloque)
    estado = SimpleNamespace(filas=[], tabla=None, guardado=[])
    real = st.dataframe

    def tabla(datos, **kw):
        if str(kw.get("key", "")).startswith("enc_sel_"):
            estado.tabla = datos
            real(datos, **kw)
            return SimpleNamespace(selection=SimpleNamespace(rows=estado.filas))
        return real(datos, **kw)

    monkeypatch.setattr(st, "dataframe", tabla)
    monkeypatch.setattr(sh, "get_encuestas_df", _encuestas)
    monkeypatch.setattr(sh, "get_notas_df", lambda: notas)
    monkeypatch.setattr(sh, "get_notas_sin_local_df", lambda: pd.DataFrame())
    monkeypatch.setattr(sh, "descargar_imagen_drive", lambda *_: None)
    monkeypatch.setattr(sh, "actualizar_encuestas", lambda ids, **kw: estado.guardado.append((ids, kw)) or len(ids))
    estado.app = AppTest.from_string(guion, default_timeout=30)
    return estado


def _boton(app):
    return next(b for b in app.button if b.key == "enc_lote_guardar")


def test_por_defecto_solo_salen_las_habilitadas_y_se_pagan_juntas(pantalla):
    pantalla.filas = [0, 1]
    app = pantalla.app.run()
    assert not app.exception
    assert list(pantalla.tabla["Nombre"]) == ["Luis", "Ana"]
    assert len(app.expander) == 2
    _boton(app).click()
    app.run()
    assert not app.exception
    assert pantalla.guardado == [(["ok2", "ok1"], {"estado_pago": "Pagada", "medio_pago": None})]


def test_no_deja_pagar_en_lote_si_alguna_no_esta_habilitada(pantalla):
    pantalla.filas = [0, 1, 2, 3, 4]
    app = pantalla.app.run()
    app.radio(key="enc_vista").set_value("Todas").run()
    assert not app.exception
    assert _boton(app).disabled
    assert any("Fer217-H0716 2026-11" in e.value and "Colon-H0715 2026-12" in e.value for e in app.error)
    app.selectbox(key="enc_lote_estado").set_value("No válido").run()
    assert not _boton(app).disabled


def test_filtros_por_mes_y_sin_seleccion_no_hay_boton(pantalla):
    app = pantalla.app.run()
    app.selectbox(key="enc_f_mes").set_value("2026-10").run()
    assert list(pantalla.tabla["Nombre"]) == ["Ana"]
    assert not [b for b in app.button if b.key == "enc_lote_guardar"]
