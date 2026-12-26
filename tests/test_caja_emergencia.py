"""
Caja de emergencia: monto fijo aparte de la caja, que siempre debe estar completo. Se activa por local, se cuenta en cada
Apertura y Cierre, y su diferencia no toca el cuadre. Sin credenciales ni conexion.
"""

import datetime as dt
from pathlib import Path

import gspread
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import cuadre
import reportes
import sheets_utils as sh
from test_mudanza_equipos import Hoja, _limpiar, _registro

RAIZ = Path(__file__).resolve().parent.parent
COLON, OTRO = "Colon-H0715", "Fau-H4900"


class HojaConfig(Hoja):
    def col_values(self, col):
        return [f[col - 1] for f in self.filas]

    def batch_update(self, cambios, raw):
        for c in cambios:
            fila, col = gspread.utils.a1_to_rowcol(c["range"])
            self.filas[fila - 1][col - 1] = str(c["values"][0][0])

    def batch_get(self, rangos):
        return [[[self.filas[f - 1][c - 1]]] for f, c in map(gspread.utils.a1_to_rowcol, rangos)]


@pytest.fixture
def hojas(monkeypatch):
    h = {
        sh.NOMBRE_HOJA_CONFIG: HojaConfig(sh.COLUMNAS_CONFIG, [
            {"local": COLON, "fondo_minimo": 5000, "pin": "1", "caja_emergencia": 1000},
            {"local": OTRO, "fondo_minimo": 5000, "pin": "2"}]),
        sh.NOMBRE_HOJA_REGISTROS: Hoja(sh.COLUMNAS_REGISTROS, [_registro("viejo", OTRO, "Apertura", "06:00", 5000)]),
    }
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda nombre, columnas: h.setdefault(nombre, Hoja(columnas)))
    monkeypatch.setattr(sh, "_avisar_diferencia", lambda *a: None)
    avisos = []
    monkeypatch.setattr(sh, "_avisar_emergencia", avisos.append)
    h["avisos"] = avisos
    _limpiar()
    yield h
    _limpiar()


def _colon(i, tipo, hora, contada, detalle="", monto=5000):
    return {**_registro(i, COLON, tipo, hora, monto), "emergencia_contada": contada, "emergencia_detalle": detalle}


def test_reglas():
    assert cuadre.diferencia_emergencia(1000, 1000) == 0
    assert cuadre.diferencia_emergencia(800, 1000) == -200
    assert cuadre.diferencia_emergencia(0, 1000) == -1000
    assert cuadre.diferencia_emergencia("", 1000) is None and cuadre.diferencia_emergencia(500, 0) is None
    assert cuadre.validar_emergencia(None, 0, "") == [] and cuadre.validar_emergencia(1000, 1000, "") == []
    assert cuadre.validar_emergencia(None, 1000, "") and cuadre.validar_emergencia(999.9, 1000, "")
    assert cuadre.validar_emergencia(800, 1000, "se usó para dar vuelto") == []


def test_no_se_guarda_sin_contarla_ni_sin_explicar(hojas):
    for contada in ("", 800):
        with pytest.raises(sh.JustificacionRequerida):
            sh.guardar_registro(_colon("a", "Apertura", "07:00", contada))
    assert len(hojas[sh.NOMBRE_HOJA_REGISTROS].filas) == 2


def test_va_aparte_no_cambia_el_total_ni_el_cuadre(hojas):
    sh.guardar_registro(_colon("a", "Apertura", "07:00", 1000))
    sh.guardar_registro(_colon("c", "Cierre", "13:00", 800, "se usaron 200 para dar vuelto"))
    df = sh.get_registros_df()
    c = df[df["id"] == "c"].iloc[0]
    assert (c["total"], c["emergencia_contada"], c["emergencia_debe"]) == (5000, 800, 1000)
    assert list(sh.calcular_cortes(df[df["local"] == COLON], ["local", "fecha", "turno"])["diferencia"]) == [0]
    assert list(sh.conteos_emergencia(df)["dif_emergencia"]) == [-200, 0]
    texto = reportes.reporte_fondo(df, sh.get_config_df(), sh.hoy_local())
    assert texto.count("🧰") == 1 and "FALTAN" in texto


def test_el_local_que_no_la_maneja_sigue_igual(hojas):
    sh.guardar_registro({**_registro("n", OTRO, "Cierre", "13:00", 5000), "emergencia_contada": 50})
    guardado = hojas[sh.NOMBRE_HOJA_REGISTROS].get_all_records()[-1]
    assert guardado["emergencia_contada"] == guardado["emergencia_debe"] == ""


def test_el_aviso_solo_sale_si_no_esta_completa(monkeypatch):
    enviados = []

    class Hilo:
        def __init__(self, target, args, daemon):
            self.args = args

        def start(self):
            enviados.append(self.args[2])

    monkeypatch.setattr(sh.threading, "Thread", Hilo)
    monkeypatch.setattr(sh, "_secreto", lambda *a: "token")
    monkeypatch.setattr(sh, "telegram_chat_ids", lambda: ["1"])
    base = {"local": COLON, "tipo": "Cierre", "turno": "Tarde", "nombre": "Ana", "emergencia_debe": 1000}
    sh._avisar_emergencia({**base, "emergencia_contada": 1000})
    sh._avisar_emergencia({**base, "emergencia_contada": "", "emergencia_debe": ""})
    assert enviados == []
    sh._avisar_emergencia({**base, "emergencia_contada": 800, "emergencia_detalle": "vuelto <x>"})
    assert "FALTAN S/ 200.00" in enviados[0] and "<b>" not in enviados[0]  # se manda como texto simple


def _resumen():
    fuente = (RAIZ / "pages" / "7_Dashboard.py").read_text(encoding="utf8")
    bloque = fuente[fuente.index("    _con_emergencia = config_df["):fuente.index("    # Turnos que debieron cerrar")]
    return AppTest.from_string(
        "import datetime as dt\nimport pandas as pd\nimport streamlit as st\nimport sheets_utils as sh\n"
        "df, config_df = sh.get_registros_df(), sh.get_config_df()\nlocales_sel = list(config_df['local'])\n"
        "desde = hasta = sh.hoy_local()\nif True:\n" + bloque, default_timeout=30).run()


def test_resumen_y_check_por_local(hojas):
    app = _resumen()
    assert not app.exception and any("Todavía nadie la contó" in m.value for m in app.info)
    assert [c.value for c in app.checkbox] == [True, False]
    sh.guardar_registro(_colon("a", "Apertura", "07:00", 800, "se usaron 200 para dar vuelto"))
    app = _resumen()
    assert not app.exception and any("FALTAN S/ 200.00" in m.value for m in app.error)
    app.checkbox[1].check()
    app.number_input[1].set_value(500)
    app.button[0].click()
    app.run()
    assert not app.exception
    sh.get_config_df.clear()
    assert (sh.get_caja_emergencia(COLON), sh.get_caja_emergencia(OTRO)) == (1000, 500)


@pytest.mark.parametrize("local, pide", [(COLON, True), (OTRO, False)])
def test_el_formulario_la_pide_solo_donde_corresponde(hojas, monkeypatch, local, pide):
    monkeypatch.setattr(st, "page_link", lambda *a, **k: None)
    app = AppTest.from_file(str(RAIZ / "pages" / "1_Registro.py"), default_timeout=30)
    app.session_state["local_autenticado"] = local
    app.run()
    assert not app.exception
    campos = [n for n in app.number_input if "caja de emergencia" in n.label]
    assert bool(campos) == pide
    if pide:
        campos[0].set_value(700).run()
        assert any("faltan S/ 300.00" in e.value for e in app.error)
        next(b for b in app.button if b.label == "Guardar registro").click().run()
        assert not app.exception and any("explica qué pasó (mínimo" in e.value for e in app.error)
