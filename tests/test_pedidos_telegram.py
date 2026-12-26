"""
Tomar o rechazar una solicitud de dinero o una incidencia desde Telegram. Sin credenciales ni conexion.
"""

import datetime as dt
import json

import gspread
import pytest

import bot_telegram as bot
import sheets_utils as sh

JEFE, INVITADO = {"id": 777, "first_name": "Josué"}, {"id": 555, "first_name": "Visita"}
OTRA = {"id": 888, "first_name": "Rosa"}
AHORA = dt.datetime(2026, 12, 26, 10, 30)


class Hoja:
    def __init__(self, columnas):
        self.filas = [list(columnas)]

    def append_row(self, fila, **_):
        self.filas.append([str(v) for v in fila])

    def get_all_records(self, **_):
        return [dict(zip(self.filas[0], f)) for f in self.filas[1:]]

    def col_values(self, col):
        return [f[col - 1] for f in self.filas]

    def batch_update(self, cambios, raw):
        for c in cambios:
            f, k = gspread.utils.a1_to_rowcol(c["range"])
            self.filas[f - 1][k - 1] = str(c["values"][0][0])

    def batch_get(self, rangos):
        return [[[self.filas[f - 1][k - 1]]] for f, k in map(gspread.utils.a1_to_rowcol, rangos)]


@pytest.fixture
def mundo(monkeypatch):
    hojas, enviados, llamadas = {}, [], []
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda n, c: hojas.setdefault(n, Hoja(c)))
    monkeypatch.setattr(sh, "get_locales", lambda: ["Colon-H0715"])
    monkeypatch.setattr(sh, "_secreto", lambda _, env: {"TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": "-1",
                                                       "TELEGRAM_AUTORIZADORES": "777,888"}.get(env, ""))
    monkeypatch.setattr(sh, "_enviar_telegram", lambda t, chat, texto, botones=None: enviados.append((texto, botones)) or True)
    monkeypatch.setattr(bot, "llamar", lambda t, metodo, datos=None, **k: llamadas.append((metodo, datos)) or ({}, ""))
    sh.get_solicitudes_df.clear(), sh.get_incidencias_df.clear()
    yield hojas, enviados, llamadas
    sh.get_solicitudes_df.clear(), sh.get_incidencias_df.clear()


def _crear(clase):
    if clase == "s":
        sh.guardar_solicitud({"local": "Colon-H0715", "tipo": "Falta efectivo", "monto": 500, "solicitado_por": "Ana"})
    else:
        sh.guardar_incidencia({"local": "Colon-H0715", "tipo": sh.TIPOS_INCIDENCIA[0], "gravedad": "No puedo operar",
                               "reportado_por": "Ana", "descripcion": "sin internet"})


def _fila(hojas, clase):
    return hojas[sh.NOMBRE_HOJA_SOLICITUDES if clase == "s" else sh.NOMBRE_HOJA_INCIDENCIAS].get_all_records()[-1]


def _tocar(data, texto, usuario=JEFE):
    bot.atender_boton("T", {"callback_query": {"id": "cb", "from": usuario, "data": data,
                                              "message": {"message_id": 4, "chat": {"id": -1}, "text": texto}}})


def _botones(teclado):
    return [b for fila in teclado["inline_keyboard"] for b in fila]


@pytest.mark.parametrize("clase", ["s", "i"])
def test_el_aviso_sale_con_los_dos_botones(mundo, clase):
    _crear(clase)
    (_, teclado), = mundo[1]
    assert [b["text"] for b in _botones(teclado)] == ["🙋 Tomar", "❌ Rechazar"]


def test_sin_autorizadores_el_aviso_sale_sin_botones(mundo, monkeypatch):
    monkeypatch.setattr(sh, "telegram_autorizadores", lambda: [])
    _crear("s")
    assert mundo[1][0][1] is None


@pytest.mark.parametrize("clase", ["s", "i"])
def test_tomar_de_punta_a_punta(mundo, clase):
    hojas, enviados, llamadas = mundo
    _crear(clase)
    texto, teclado = enviados[0]
    _tocar(_botones(teclado)[0]["callback_data"], texto)
    fila = _fila(hojas, clase)
    if clase == "s":  # tomarla no salta la verificacion en camara
        assert (fila["estado"], fila["tomada_por"], fila["ts_proceso"]) == ("Solicitada", "Josué (Telegram)", "")
    else:
        assert (fila["estado"], fila["gestionado_por"]) == ("En gestión", "Josué (Telegram)")
    edicion = llamadas[-1][1]
    assert "La atiende Josué" in edicion["text"] and texto in edicion["text"]
    assert [b["text"] for b in _botones(json.loads(edicion["reply_markup"]))] == ["❌ Rechazar"]
    # otra persona la toca despues, en su propia copia del aviso: no se la quita
    _tocar(_botones(teclado)[0]["callback_data"], texto, OTRA)
    assert "Ya la tomó Josué" in llamadas[-2][1]["text"] and _fila(hojas, clase) == fila


@pytest.mark.parametrize("clase", ["s", "i"])
def test_rechazar_pide_motivo_y_la_cancela(mundo, clase):
    hojas, enviados, llamadas = mundo
    _crear(clase)
    texto, teclado = enviados[0]
    _tocar(_botones(teclado)[1]["callback_data"], texto)
    assert _fila(hojas, clase)["estado"] in ("Solicitada", "Reportada")
    pregunta = llamadas[-1][1]
    motivos = _botones(json.loads(pregunta["reply_markup"]))
    assert all(len(b["callback_data"].encode()) <= 64 for b in motivos)
    _tocar(motivos[-1]["callback_data"], pregunta["text"])  # Volver
    assert llamadas[-1][1]["text"] == texto and json.loads(llamadas[-1][1]["reply_markup"]) == teclado
    _tocar(motivos[0]["callback_data"], pregunta["text"])
    fila = _fila(hojas, clase)
    assert fila["estado"] == "Cancelada" and motivos[0]["text"] in fila["observaciones_admin" if clase == "s" else "bitacora"]
    assert json.loads(llamadas[-1][1]["reply_markup"]) == bot.QUITAR_BOTONES
    _tocar(_botones(teclado)[0]["callback_data"], texto)  # ya cerrada: no se reabre
    assert _fila(hojas, clase) == fila and "Cancelada" in llamadas[-1][1]["text"]


def test_una_solicitud_en_proceso_no_se_rechaza_desde_telegram(mundo):
    hojas, enviados, _ = mundo
    _crear("s")
    texto, teclado = enviados[0]
    sh.solicitud_en_proceso(_fila(hojas, "s")["id"], "Luis")
    _tocar(_botones(teclado)[1]["callback_data"].replace("nop|", "mnp|0|"), texto)
    assert _fila(hojas, "s")["estado"] == "En proceso"


@pytest.mark.parametrize("clase", ["s", "i"])
def test_quien_no_esta_autorizado_no_cambia_nada(mundo, clase):
    hojas, enviados, llamadas = mundo
    _crear(clase)
    antes = _fila(hojas, clase)
    for b in _botones(enviados[0][1]):
        _tocar(b["callback_data"], enviados[0][0], INVITADO)
    assert _fila(hojas, clase) == antes
    assert {m for m, _ in llamadas} == {"answerCallbackQuery"} and "No tienes permiso" in llamadas[0][1]["text"]


def test_si_google_falla_avisa_y_no_edita_el_mensaje(mundo, monkeypatch):
    _, enviados, llamadas = mundo
    _crear("s")

    def falla(*a, **k):
        raise RuntimeError("ocupado")

    monkeypatch.setattr(sh, "actualizar_solicitud", falla)
    _tocar(_botones(enviados[0][1])[0]["callback_data"], enviados[0][0])
    assert [m for m, _ in llamadas] == ["answerCallbackQuery"] and "No se pudo guardar" in llamadas[0][1]["text"]


@pytest.mark.parametrize("pagina, clase", [("8_Solicitudes.py", "s"), ("9_Soporte.py", "i")])
def test_el_local_ve_quien_la_atiende_y_por_que_se_rechazo(mundo, monkeypatch, pagina, clase):
    from pathlib import Path

    import streamlit as st
    from streamlit.testing.v1 import AppTest

    hojas, enviados, _ = mundo
    monkeypatch.setattr(st, "page_link", lambda *a, **k: None)
    monkeypatch.setattr(sh, "mostrar_nota_nps", lambda *a: None)
    monkeypatch.setattr(sh, "personal_activo", lambda l: (["Ana"], []))
    monkeypatch.setattr(sh, "get_soporte_contacto", lambda: "")

    def abrir():
        app = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "pages" / pagina), default_timeout=30)
        app.session_state["local_autenticado"] = "Colon-H0715"
        app.run()
        assert not app.exception
        return app

    _crear(clase)
    texto, teclado = enviados[0]
    _tocar(_botones(teclado)[0]["callback_data"], texto)
    vistos = " ".join(m.value for m in abrir().markdown)
    assert ("La está atendiendo Josué" if clase == "s" else "En gestión") in vistos
    _tocar(_botones(teclado)[1]["callback_data"].replace("nop|", "mnp|0|"), texto)
    tabla = abrir().dataframe[-1].value
    assert bot.MOTIVOS_RECHAZO[clase][0] in tabla.to_string()
