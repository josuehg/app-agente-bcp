"""
Lectura nocturna de Odoo: totales, permisos y clave vencida. Montos inventados, sin conexion.
"""

import datetime as dt
import io
import json
import urllib.error

import pytest

import bot_telegram as bot
import impuestos_mes as im
import odoo_avance as oa
import sheets_utils as sh
from tests.test_impuestos_mes import avance  # noqa: F401
from tests.test_pagos import CAJA, GRUPO, mundo  # noqa: F401


def _odoo(venta=100000.0, devol=-1000.0, compra=-60000.0, nc=500.0, notas=5000.0, pedidos=None):
    def consulta(modelo, dominio, grupos, sumas):
        if pedidos is not None:
            pedidos.append((modelo, dominio))
        if modelo == "pos.order":
            return [{"amount_total:sum": notas}]
        datos = {"out_invoice": venta, "out_refund": devol, "in_invoice": compra, "in_refund": nc}
        return [{"move_type": t, "amount_total_signed:sum": v} for t, v in datos.items() if v]
    return consulta


def test_suma_comprobantes_y_notas_de_venta_y_resta_devoluciones():
    pedidos = []
    assert oa.leer_mes(_odoo(pedidos=pedidos), dt.date(2027, 1, 22)) == {
        "mes": "2027-01", "al_dia": "2027-01-22", "ventas": "104000.00", "compras": "59500.00"}
    assert ["date_order", ">=", "2027-01-01 05:00:00"] in pedidos[1][1] and ["date_order", "<", "2027-01-23 05:00:00"] in pedidos[1][1]
    assert ["account_move", "=", False] in pedidos[1][1]


@pytest.mark.parametrize("falta", [{"compra": 0, "nc": 0}, {"venta": 0}])
def test_un_permiso_que_oculta_datos_no_se_guarda(falta):
    with pytest.raises(oa.DatosIncompletos):
        oa.leer_mes(_odoo(**falta), dt.date(2027, 1, 22))
    assert oa.leer_mes(_odoo(**falta), dt.date(2027, 1, 2))  # los primeros dias puede ser verdad


def test_fechas():
    assert oa.fecha_completa(dt.datetime(2027, 1, 22, 23, 5)) == dt.date(2027, 1, 22)
    assert oa.fecha_completa(dt.datetime(2027, 1, 1, 8)) == dt.date(2026, 12, 31)
    assert oa.cortes(dt.date(2027, 1, 10)) == [dt.date(2026, 12, 31), dt.date(2027, 1, 10)]
    assert oa.cortes(dt.date(2027, 1, 22)) == [dt.date(2027, 1, 22)]


@pytest.mark.parametrize("codigo,error", [(401, oa.ClaveRechazada), (403, oa.ClaveRechazada), (500, urllib.error.HTTPError)])
def test_errores_de_odoo(monkeypatch, codigo, error):
    class Abridor:
        def open(self, pedido, timeout):
            raise urllib.error.HTTPError(pedido.full_url, codigo, "x", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr(oa.urllib.request, "build_opener", lambda *_: Abridor())
    with pytest.raises(error):
        oa.consultar("https://odoo.test", "CLAVE", "", "pos.order", [], [], [])


def test_la_clave_va_solo_por_https_y_en_la_cabecera(monkeypatch):
    vistos = []

    class Abridor:
        def open(self, pedido, timeout):
            vistos.append(pedido)
            return io.BytesIO(b"[]")
    monkeypatch.setattr(oa.urllib.request, "build_opener", lambda *_: Abridor())
    assert oa.consultar("https://odoo.test/", "CLAVE", "", "pos.order", [], [], ["amount_total:sum"]) == []
    assert vistos[0].full_url == "https://odoo.test/json/2/pos.order/formatted_read_group"
    assert vistos[0].get_header("Authorization") == "bearer CLAVE" and "CLAVE" not in json.dumps(vistos[0].data.decode())
    with pytest.raises(ValueError):
        oa.consultar("http://odoo.test", "CLAVE", "", "pos.order", [], [], [])


@pytest.fixture
def nocturno(avance, monkeypatch):  # noqa: F811
    estado, enviados, consulta = [], [], [_odoo()]
    monkeypatch.setattr(sh, "odoo_configurado", lambda: True)
    monkeypatch.setattr(oa, "consultar", lambda url, clave, base, *a: consulta[0](*a))
    monkeypatch.setattr(sh, "guardar_estado_bot", lambda c, v, unico=True: estado.append((c, v)))
    monkeypatch.setattr(bot, "enviar", lambda t, chat, texto: enviados.append((chat, texto)))
    p = bot.Programador("T")
    p.estado = {}

    def pasa(*cuando):
        p.proximo_intento_odoo = 0
        p._avance_odoo(dt.datetime(2027, 1, *cuando))
    return avance, estado, enviados, consulta, pasa


def test_lee_una_vez_por_dia_y_en_silencio(nocturno):
    hoja, estado, enviados, _, pasa = nocturno
    pasa(22, 9)
    pasa(22, 15)
    assert estado == [("avance_odoo", "2027-01-21")] and not enviados
    pasa(22, 23)
    assert estado[-1] == ("avance_odoo", "2027-01-22") and len(hoja.filas) == 2
    assert "Impuestos de enero 2027" in bot.procesar_mensaje(GRUPO, "/avance", [CAJA], False)


def test_los_primeros_dias_tambien_actualiza_el_mes_anterior(nocturno, monkeypatch):
    hoja, _, _, _, pasa = nocturno
    pasa(10, 9)
    assert [f[0] for f in hoja.filas[1:]] == ["2026-12", "2027-01"]
    monkeypatch.setattr(sh, "hoy_local", lambda: dt.date(2027, 1, 10))
    texto = bot.procesar_mensaje(GRUPO, "/avance", [CAJA], False)
    assert texto.index("diciembre 2026") < texto.index("enero 2027")
    assert len(bot.procesar_mensaje(GRUPO, "/reporte", [CAJA], False).texto.split("🧮")) == 3


def test_clave_vencida_avisa_una_vez_al_dia_solo_al_grupo_de_pagos(nocturno):
    hoja, estado, enviados, consulta, pasa = nocturno

    def rechaza(*_):
        raise oa.ClaveRechazada
    consulta[0] = rechaza
    pasa(22, 2)
    assert not enviados  # de madrugada no molesta
    pasa(22, 9)
    pasa(22, 10)
    assert [c for c, _ in enviados] == [GRUPO] and "no aceptó la clave" in enviados[0][1]
    assert len(hoja.filas) == 1 and ("avance_odoo", "2027-01-21") not in estado
    consulta[0] = _odoo()
    pasa(22, 11)
    assert ("avance_odoo", "2027-01-21") in estado


def test_despues_del_dia_20_solo_el_mes_en_curso():
    filas = [{"mes": m, "al_dia": d, "ventas": "1", "compras": "1"} for m, d in (("2026-12", "2026-12-31"), ("2027-01", "2027-01-09"))]
    assert len(im.vigentes(filas, dt.date(2027, 1, 10))) == 2 and len(im.vigentes(filas, dt.date(2027, 1, 21))) == 1
