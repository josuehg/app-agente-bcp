"""El ciclo de descuentos: del 29 al 28 (corte el dia 28), para que el descuento llegue al pago del dia 1."""
import datetime as dt
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cuadre as cu  # noqa: E402
import reportes as rp  # noqa: E402

D = dt.date


def test_el_ciclo_cerrado_termina_el_ultimo_28_ya_pasado():
    assert cu.ciclo_cerrado(D(2026, 12, 1))[:2] == (D(2026, 10, 29), D(2026, 11, 28))   # el caso del dueño: hoy 1 de dic
    assert cu.ciclo_cerrado(D(2026, 11, 29))[:2] == (D(2026, 10, 29), D(2026, 11, 28))  # el 29 ya cerro
    assert cu.ciclo_cerrado(D(2026, 11, 28))[:2] == (D(2026, 9, 29), D(2026, 10, 28))   # el 28 todavia se esta trabajando
    assert cu.ciclo_cerrado(D(2027, 1, 15))[:2] == (D(2026, 11, 29), D(2026, 12, 28))   # cruza de año


def test_febrero_cierra_el_28_aunque_sea_el_ultimo_dia_y_en_bisiesto_el_29_ya_es_del_siguiente():
    assert cu.ciclo_cerrado(D(2027, 2, 27))[:2] == (D(2026, 12, 29), D(2027, 1, 28))
    assert cu.ciclo_cerrado(D(2027, 2, 28))[:2] == (D(2027, 1, 29), D(2027, 2, 28))     # ultimo dia de febrero: se cierra
    assert cu.ciclo_cerrado(D(2027, 3, 1))[:2] == (D(2027, 1, 29), D(2027, 2, 28))
    assert cu.ciclo_en_curso(D(2027, 3, 1))[:2] == (D(2027, 3, 1), D(2027, 3, 28))      # sin 29 de febrero: empieza el 1
    assert cu.ciclo_cerrado(D(2028, 2, 28))[:2] == (D(2027, 12, 29), D(2028, 1, 28))    # bisiesto: el 28 aun no es el ultimo dia
    assert cu.ciclo_en_curso(D(2028, 2, 29))[:2] == (D(2028, 2, 29), D(2028, 3, 28))


def test_el_ciclo_en_curso_sigue_al_cerrado_sin_huecos_ni_solapes():
    d = D(2026, 1, 1)
    while d < D(2028, 4, 1):
        _, fin_cerrado, _ = cu.ciclo_cerrado(d)
        ini, fin, _ = cu.ciclo_en_curso(d)
        assert ini == fin_cerrado + dt.timedelta(days=1), d
        assert fin >= ini and (fin - ini).days <= 31, d
        assert 0 <= cu.dias_para_corte(d) <= 31, d
        d += dt.timedelta(days=1)


def test_etiqueta_legible():
    assert cu.ciclo_cerrado(D(2026, 12, 1))[2] == "29 oct – 28 nov 2026"
    assert cu.ciclo_en_curso(D(2026, 12, 1))[2] == "29 nov – 28 dic 2026"


def test_rango_periodo_ciclo_y_ciclo_actual():
    assert rp.rango_periodo("ciclo", D(2026, 12, 1)) == (D(2026, 10, 29), D(2026, 11, 28), "ciclo 29 oct – 28 nov 2026")
    d, h, et = rp.rango_periodo("ciclo_actual", D(2026, 12, 10))
    assert (d, h) == (D(2026, 11, 29), D(2026, 12, 10)) and "en curso" in et    # el ciclo en curso se ve hasta hoy
    assert "ciclo" in rp.PERIODOS_RANKING and "ciclo_actual" in rp.PERIODOS_RANKING
    assert rp.rango_periodo("mes", D(2026, 12, 10))[0] == D(2026, 12, 1)         # lo de antes no cambia
    assert rp.rango_periodo("anterior", D(2026, 12, 10))[:2] == (D(2026, 11, 1), D(2026, 11, 30))


def test_lo_del_29_al_31_cae_en_el_ciclo_siguiente():
    f = D(2026, 10, 30)                                      # una diferencia del 30 de octubre...
    ini, fin, _ = cu.ciclo_cerrado(D(2026, 12, 1))           # ...entra en 29 oct - 28 nov (se descuenta el 1 de diciembre)
    assert ini <= f <= fin
    ini2, fin2, _ = cu.ciclo_cerrado(D(2026, 11, 5))         # y NO en el que cerro el 28 de octubre (29 sep - 28 oct)
    assert not (ini2 <= f <= fin2)


# ---------------------------------------------------------------------
# La vista simple de pagos del ciclo
# ---------------------------------------------------------------------
def _pagos(hoy=D(2026, 10, 18), ciclo="en_curso", ajustes=None):
    from tests import test_reportes as tr

    return rp.resumen_pago_ciclo(
        tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes() if ajustes is None else ajustes,
        tr._personal(), hoy, ciclo,
    )


def test_pagos_del_ciclo_junta_descuento_e_incentivo_por_trabajador():
    tabla, info = _pagos()
    t = tabla.set_index("Trabajador")
    assert list(tabla.columns) == rp.COLUMNAS_PAGO_CICLO
    assert round(t.loc["Ana", "A descontar (S/)"], 2) == 19.38 and t.loc["Ana", "Incentivo a pagar (S/)"] == 20.0
    assert t.loc["Ana", "Estado"] == "⏳ 1 sin conformidad" and t.loc["Maria", "Estado"] == "✅ Sin diferencias"
    assert info["etiqueta"] == "29 sep – 28 oct 2026" and not info["cerrado"] and info["dias_para_corte"] == 10
    assert (info["desde"], info["hasta"]) == (D(2026, 9, 29), D(2026, 10, 18))
    assert info["mes_incentivos"] == (D(2026, 10, 1), D(2026, 10, 18)) and info["dia_pago"] == D(2026, 11, 1)
    assert round(info["total_descuento"], 2) == round(tabla["A descontar (S/)"].sum(), 2) and info["pendientes"] >= 1


def test_pagos_del_ciclo_cerrado_usa_el_mes_calendario_para_incentivos():
    # el 1 de noviembre: ciclo cerrado = 29 sep - 28 oct; los incentivos son los de octubre completo
    tabla, info = _pagos(hoy=D(2026, 11, 1), ciclo="cerrado")
    assert info["cerrado"] and info["hasta"] == D(2026, 10, 28) and info["mes_incentivos"] == (D(2026, 10, 1), D(2026, 10, 31))
    assert info["dia_pago"] == D(2026, 11, 1)
    assert tabla.set_index("Trabajador").loc["Ana", "Incentivo a pagar (S/)"] == 20.0


def test_pagos_del_ciclo_sin_registros_no_se_cae():
    tabla, info = rp.resumen_pago_ciclo(pd.DataFrame(), None, None, None, None, None, D(2026, 10, 18))
    assert tabla.empty and info["total_descuento"] == 0.0


def test_el_bot_acepta_ciclo_como_periodo_de_la_liquidacion(monkeypatch):
    from tests import test_reportes as tr

    txt = rp.reporte_liquidacion(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), tr._personal(),
                                 D(2026, 11, 2), "ciclo")
    assert "Liquidación FINAL por trabajador" in txt and "ciclo 29 sep – 28 oct 2026" in txt
    txt2 = rp.reporte_liquidacion(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), tr._personal(),
                                  D(2026, 10, 18), "ciclo_actual")
    assert "FINAL" not in txt2 and "ciclo en curso" in txt2


def _prog(monkeypatch):
    from tests import test_informe as ti

    prog, enviados, guardado = ti._programador(monkeypatch)
    pedidos = []
    import bot_telegram as bot

    monkeypatch.delenv("LIQUIDACION_DIA", raising=False)
    monkeypatch.delenv("LIQUIDACION_FINAL_DIA", raising=False)
    monkeypatch.setattr(bot, "generar_respuesta", lambda comando, arg: pedidos.append((comando, arg)) or "texto")
    monkeypatch.setattr(bot, "enviar_a_todos", lambda token, texto: enviados.append(texto))
    return prog, pedidos, enviados


def test_la_liquidacion_del_ultimo_dia_es_la_del_ciclo_cerrado_y_no_antes_del_29(monkeypatch):
    prog, pedidos, _ = _prog(monkeypatch)
    prog._liquidacion(dt.datetime(2026, 11, 28, 22, 0))
    assert pedidos == []                                            # el ciclo recien cierra el 28
    prog._liquidacion(dt.datetime(2026, 11, 30, 21, 30))           # el ultimo dia
    assert pedidos == [("liquidacion", "ciclo")]
    monkeypatch.setenv("LIQUIDACION_DIA", "25")                    # aunque la pongan el 25, espera al 29
    prog, pedidos, _ = _prog(monkeypatch)
    monkeypatch.setenv("LIQUIDACION_DIA", "25")
    prog._liquidacion(dt.datetime(2026, 10, 27, 22, 0))
    assert pedidos == []
    prog._liquidacion(dt.datetime(2026, 10, 29, 22, 0))
    assert pedidos == [("liquidacion", "ciclo")]


def test_la_segunda_liquidacion_del_dia_3_ya_no_sale_sola_y_si_se_prende_es_la_del_ciclo(monkeypatch):
    import bot_telegram as bot

    prog, pedidos, _ = _prog(monkeypatch)
    prog._liquidacion_final(dt.datetime(2026, 12, 3, 12, 0))
    assert pedidos == [] and bot.dia_liquidacion_final() is None   # apagada por defecto: el descuento ya se aplico el dia 1
    monkeypatch.setenv("LIQUIDACION_FINAL_DIA", "3")
    from tests import test_reportes as tr

    monkeypatch.setattr(bot, "_fresco", lambda *l: tr._registros())
    prog._liquidacion_final(dt.datetime(2026, 10, 3, 12, 0))      # el ciclo cerrado (29 ago - 28 sep) no tiene datos de prueba
    assert pedidos == []


def test_el_resumen_del_dia_ya_no_sale_solo_salvo_que_se_prenda_la_hora(monkeypatch):
    prog, _, _ = _prog(monkeypatch)
    import bot_telegram as bot

    monkeypatch.delenv("RESUMEN_DIARIO_HORA", raising=False)
    llamadas = []
    monkeypatch.setattr(bot, "generar_respuesta", lambda c, a: llamadas.append(c) or "texto")
    assert bot.hora_resumen() is None
    prog._resumen(dt.datetime(2026, 12, 1, 23, 0))
    assert llamadas == []                                   # a las 22:00 y despues: no manda nada
    monkeypatch.setenv("RESUMEN_DIARIO_HORA", "22:00")      # quien lo quiera de vuelta pone la hora
    assert bot.hora_resumen() == 22 * 60
    prog._resumen(dt.datetime(2026, 12, 1, 22, 0))
    assert llamadas == ["resumen"]
    # y a pedido siempre funciona
    assert bot.COMANDOS_MENU and "resumen" in [c for c, _ in bot.COMANDOS_MENU]


# ---------------------------------------------------------------------
# Solicitudes y soporte: aviso al crearse y recordatorio cada 24 h sin cambiar de estado
# ---------------------------------------------------------------------
def test_los_cambios_de_estado_no_avisan_por_telegram_salvo_que_se_prenda(monkeypatch):
    import sheets_utils as sh

    enviados = []
    monkeypatch.setattr(sh, "notificar_telegram_en_segundo_plano", lambda t: enviados.append(t))
    monkeypatch.setattr(sh, "notificar_telegram", lambda t: enviados.append(t) or True)
    monkeypatch.setattr(sh, "actualizar_solicitud", lambda *a, **k: None)
    monkeypatch.delenv("AVISAR_CAMBIOS_ESTADO", raising=False)
    assert sh.avisar_cambios_de_estado() is False
    assert sh.solicitud_cancelada("s1", "ya no", local="Colon", tipo="Falta efectivo") is False and enviados == []
    monkeypatch.setenv("AVISAR_CAMBIOS_ESTADO", "si")
    assert sh.avisar_cambios_de_estado() is True
    assert sh.solicitud_cancelada("s1", "ya no", local="Colon", tipo="Falta efectivo") is True and len(enviados) == 1


def test_el_bot_recuerda_incidencias_y_solicitudes_a_las_24_h_y_anota_el_aviso(monkeypatch):
    from tests.test_cuadre import _incidencias, _solicitudes_df
    import bot_telegram as bot

    prog, _, _ = _prog(monkeypatch)
    enviados, anotados = [], []
    monkeypatch.setattr(bot, "enviar_a_todos", lambda token, texto: enviados.append(texto))
    monkeypatch.setattr(bot.sh, "incidencia_avisada", lambda i: anotados.append(("inc", i)))
    monkeypatch.setattr(bot.sh, "solicitud_avisada", lambda i: anotados.append(("sol", i)))
    monkeypatch.setattr(bot, "_fresco", lambda lector: _incidencias({"id": "i1"}) if lector == bot.sh.get_incidencias_df else _solicitudes_df({"id": "s1"}))
    monkeypatch.setenv("INCIDENCIAS_SILENCIO", "off")
    prog._incidencias(dt.datetime(2026, 10, 18, 20, 0))
    prog._solicitudes(dt.datetime(2026, 10, 18, 20, 0))
    assert enviados == [] and anotados == []                       # el mismo dia: nada (el primer aviso salio al crearse)
    prog.proxima_revision_incidencias = prog.proxima_revision_solicitudes = 0.0
    prog._incidencias(dt.datetime(2026, 10, 19, 9, 0))
    prog._solicitudes(dt.datetime(2026, 10, 19, 9, 0))
    assert anotados == [("inc", "i1"), ("sol", "s1")]
    assert "Nadie ha tomado este caso" in enviados[0] and "Nadie la ha atendido" in enviados[1]
