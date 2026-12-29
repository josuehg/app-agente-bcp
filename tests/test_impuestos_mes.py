"""
Estimado de IGV y renta del mes y comando /avance. Montos inventados, sin conexion.
"""

import datetime as dt

import pytest

import bot_telegram as bot
import impuestos_mes as im
import pagos
import sheets_utils as sh
from informe_pagos import generar_pdf
from tests.test_pagos import CAJA, GRUPO, Hoja, mundo  # noqa: F401

DIA = dt.date(2027, 1, 22)


class HojaAvance(Hoja):
    def __init__(self):
        self.filas, self.falla = [list(im.COLUMNAS)], False

    def append_row(self, fila, **_):
        self.filas.append([str(v) for v in fila])


@pytest.fixture
def avance(mundo, monkeypatch):  # noqa: F811
    hoja = HojaAvance()
    monkeypatch.setattr(sh, "_hoja_avance", lambda crear=False: hoja)
    return hoja


def test_calculo():
    r = im.calcular(118000, 59000)
    assert (round(r["igv"], 2), round(r["renta"], 2), round(r["falta_comprar"], 2)) == (9000, 1000, 59000)
    assert round(im.calcular(118000, 118000)["igv"], 2) == 0
    a_favor = im.calcular(59000, 118000)
    assert round(a_favor["igv"], 2) == -9000 and round(a_favor["total"], 2) == 500 and a_favor["falta_comprar"] == 0
    con_saldo = im.calcular(118000, 59000, 2000, 5000)
    assert round(con_saldo["igv"], 2) == 7000 and con_saldo["renta"] == 0


def test_cierre_y_escenarios():
    e = im.estimar({"dia": dt.date(2027, 1, 10), "ventas": 40000.0, "compras": 20000.0, "saldo_igv": None, "saldo_renta": None})
    assert round(e["ventas_cierre"], 2) == 124000 and not e["cerrado"]
    assert round(e["escenarios"][-1]["igv"], 2) == 0 and round(e["escenarios"][-1]["compra"], 2) == 104000
    sale = [s["sale"] for s in e["escenarios"]]
    assert sale == sorted(sale)  # comprar mas siempre hace salir mas dinero


@pytest.mark.parametrize("texto,mes,dia", [
    ("50000 30000", "2027-01", "2027-01-22"), ("S/ 50,000.00 S/ 30,000", "2027-01", "2027-01-22"),
    ("50000 30000 diciembre", "2026-12", "2026-12-31"),
])
def test_leer_avance(texto, mes, dia):
    assert im.leer_avance(texto, DIA) == {"mes": mes, "al_dia": dia, "ventas": "50000.00", "compras": "30000.00"}


@pytest.mark.parametrize("texto", ["", "50000", "50000 30000 20000", "50000 mucho", "enero"])
def test_lo_que_no_se_entiende_no_se_adivina(texto):
    assert im.leer_avance(texto, DIA) is None


def test_comando_guarda_y_corrige_sin_borrar_saldos(avance):
    assert "Aún no hay avance" in bot.procesar_mensaje(GRUPO, "/avance", [CAJA], False)
    assert "Impuestos de enero 2027" in bot.procesar_mensaje(GRUPO, "/avance 118000 59000", [CAJA], False)
    avance.filas[1][im.COLUMNAS.index("saldo_igv")] = "1000"
    texto = bot.procesar_mensaje(GRUPO, "/avance 118000 60180", [CAJA], False)
    assert len(avance.filas) == 2 and "IGV: <b>S/ 7,820.00</b>" in texto and "favor de renta" in texto
    assert bot.procesar_mensaje(GRUPO, "/avance", [CAJA], False) == texto


def test_comando_rechaza_lo_dudoso_y_otros_grupos(avance):
    assert "No guardé nada" in bot.procesar_mensaje(GRUPO, "/avance 50000", [CAJA], False)
    assert "No guardé nada" in bot.procesar_mensaje(GRUPO, "/avance 50000 30000 mayo", [CAJA], False)
    assert "solo funciona en el grupo de pagos" in bot.procesar_mensaje(CAJA, "/avance 1 1", [CAJA], False)
    assert len(avance.filas) == 1


def test_el_reporte_trae_el_estimado_y_sale_aunque_falle(avance, monkeypatch):
    solo = bot.procesar_mensaje(GRUPO, "/reporte", [CAJA], False)
    bot.procesar_mensaje(GRUPO, "/avance 118000 59000", [CAJA], False)
    con = bot.procesar_mensaje(GRUPO, "/reporte", [CAJA], False)
    assert len(con.contenido) > len(solo.contenido)

    def falla():
        raise RuntimeError
    monkeypatch.setattr(sh, "get_avances", falla)
    assert bot.procesar_mensaje(GRUPO, "/reporte", [CAJA], False).contenido.startswith(b"%PDF")


def test_mes_cerrado_y_saldo_a_favor_en_pdf():
    a = im.ultimo([{"mes": "2026-12", "al_dia": "2026-12-31", "ventas": "1000", "compras": "9000"}], DIA)
    assert generar_pdf(pagos.preparar([]), dt.datetime(2027, 1, 10, 9), [a]).startswith(b"%PDF")
    assert "saldo a favor" in im.texto(a) and "Si compras más" not in im.texto(a)
    assert im.ultimo([{"mes": "2026-11", "al_dia": "2026-11-30", "ventas": "1", "compras": "1"}], DIA) is None


@pytest.mark.parametrize("mes,ultimo_dia", [  # cronograma 2026 de SUNAT; luego, la misma regla con Semana Santa
    ((2026, 4), (2026, 5, 19)), ((2026, 5), (2026, 6, 16)), ((2026, 6), (2026, 7, 16)), ((2026, 11), (2026, 12, 18)),
    ((2026, 12), (2027, 1, 19)), ((2027, 2), (2027, 3, 16)),
])
def test_ultimo_dia_de_pago(mes, ultimo_dia):
    assert im.vence(dt.date(*mes, 15)) == dt.date(*ultimo_dia)


def test_semana_santa():
    assert im._pascua(2026) == dt.date(2026, 4, 5) and im._pascua(2027) == dt.date(2027, 3, 28)


def test_los_pagos_que_se_generan_llevan_fecha():
    texto = im.texto(im.ultimo([{"mes": "2026-12", "al_dia": "2026-12-31", "ventas": "118000", "compras": "59000"}], DIA))
    assert "IGV de diciembre 2026: S/ 9,000" in texto and "Total: <b>S/ 10,000</b>" in texto and "martes 19/01/2027" in texto
