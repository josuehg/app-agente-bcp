"""/pendientes: las diferencias que siguen abiertas, cada una como la alerta original y con sus botones."""
import datetime as dt
import json
import os
import sys
import time

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import test_informe as ti  # noqa: E402


def _bot(monkeypatch, ajustes=None, auditoria=None, autorizadores="777", registros=None):
    bot = ti._bot_con_datos(monkeypatch)
    datos = [ti._registros() if registros is None else registros, ti._ajustes() if ajustes is None else ajustes,
             pd.DataFrame() if auditoria is None else auditoria]
    monkeypatch.setattr(bot, "_fresco", lambda *lectores: datos[: len(lectores)])
    monkeypatch.setenv("TELEGRAM_AUTORIZADORES", autorizadores)
    monkeypatch.setattr(bot.sh, "umbral_alerta_diferencia", lambda: 6.0)
    return bot


def _datos_de(botones):
    return [b["callback_data"] for b in botones["inline_keyboard"][0]]


def test_lista_las_diferencias_abiertas_con_sus_botones_la_mas_reciente_primero(monkeypatch):
    bot = _bot(monkeypatch)
    r = bot.procesar_mensaje(111, "/pendientes", ["111"])
    assert isinstance(r, bot.Tarjetas) and "Diferencias abiertas: 2" in r.encabezado      # el +3 no llega a S/ 6
    entrega, corte = r.items
    assert entrega[0].startswith("🟠 Diferencia ENTRE CIERRE Y APERTURA") and "Faltante S/ 80.00" in entrega[0]
    assert _datos_de(entrega[1]) == ["aut|e|c1", "rec|e|c1"]
    assert corte[0].startswith("🔴 Diferencia en el CIERRE") and "Faltante S/ 20.00" in corte[0] and "faltaron 20" in corte[0]
    assert _datos_de(corte[1]) == ["aut|c|c1", "rec|c|c1"]


def test_lo_autorizado_o_rechazado_ya_no_sale(monkeypatch):
    bot = _bot(monkeypatch, ajustes=ti._ajustes(ti.AJ_CORTE))
    r = bot.procesar_mensaje(111, "/pendientes", ["111"])
    assert len(r.items) == 1 and _datos_de(r.items[0][1]) == ["aut|e|c1", "rec|e|c1"]
    rechazo = pd.DataFrame([{"timestamp": pd.Timestamp("2026-10-18 20:00"), "accion": bot.sh.ACCION_RECHAZO,
                             "tipo": "Entrega de caja", "id_cierre": "c1"}])
    bot = _bot(monkeypatch, ajustes=ti._ajustes(ti.AJ_CORTE), auditoria=rechazo)
    vacio = bot.procesar_mensaje(111, "/pendientes", ["111"])
    assert isinstance(vacio, str) and "No hay diferencias abiertas" in vacio


def test_filtra_por_local_o_cajero_y_por_dias(monkeypatch):
    bot = _bot(monkeypatch)
    assert len(bot.procesar_mensaje(111, "/pendientes colon", ["111"]).items) == 2
    assert len(bot.procesar_mensaje(111, "/pendientes pedro", ["111"]).items) == 2
    assert "No hay diferencias abiertas" in bot.procesar_mensaje(111, "/pendientes luis", ["111"])
    assert "No hay diferencias abiertas" in bot.procesar_mensaje(111, "/pendientes 1", ["111"])   # hoy 18: lo del 17 queda fuera


def test_sin_autorizadores_sale_sin_botones_y_lo_dice(monkeypatch):
    bot = _bot(monkeypatch, autorizadores="")
    r = bot.procesar_mensaje(111, "/pendientes", ["111"])
    assert all(botones is None for _, botones in r.items) and "TELEGRAM_AUTORIZADORES" in r.encabezado


def test_parte_explicada_dice_cuanto_falta(monkeypatch):
    bot = _bot(monkeypatch, ajustes=ti._ajustes(("x9", "Colon", dt.date(2026, 10, 17), -5.0, "algo", "Josué", "Tarde", "", "")))
    r = bot.procesar_mensaje(111, "/pendientes", ["111"])
    assert "falta S/ 15.00" in r.items[1][0]


def test_atender_manda_un_mensaje_por_diferencia_en_texto_plano_con_botones(monkeypatch):
    bot = _bot(monkeypatch)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "111")
    textos, llamadas = [], []
    monkeypatch.setattr(bot, "enviar", lambda token, chat, texto: textos.append(texto))
    monkeypatch.setattr(bot, "llamar", lambda token, metodo, datos: llamadas.append((metodo, datos)) or ({}, None))
    bot.atender("t", {"update_id": 1, "message": {"date": time.time(), "chat": {"id": 111, "type": "private"}, "text": "/pendientes"}})
    assert len(textos) == 1 and "Diferencias abiertas: 2" in textos[0]
    assert [m for m, _ in llamadas] == ["sendMessage", "sendMessage"]
    assert all("parse_mode" not in d and json.loads(d["reply_markup"])["inline_keyboard"] for _, d in llamadas)


def test_la_ayuda_y_el_menu_incluyen_pendientes():
    import bot_telegram as bot
    import reportes as rp

    assert "/pendientes" in rp.AYUDA and "pendientes" in [c for c, _ in bot.COMANDOS_MENU]
