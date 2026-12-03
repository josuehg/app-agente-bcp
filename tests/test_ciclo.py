"""El ciclo de descuentos: del 29 al 28 (corte el dia 28), para que el descuento llegue al pago del dia 1."""
import datetime as dt
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cuadre as cu  # noqa: E402
import reportes as rp  # noqa: E402

D = dt.date


def test_el_ciclo_con_corte_28_termina_el_ultimo_28_ya_pasado():
    assert cu.ciclo_cerrado(D(2026, 12, 1), 28)[:2] == (D(2026, 10, 29), D(2026, 11, 28))   # el caso del dueño: hoy 1 de dic
    assert cu.ciclo_cerrado(D(2026, 11, 29), 28)[:2] == (D(2026, 10, 29), D(2026, 11, 28))  # el 29 ya cerro
    assert cu.ciclo_cerrado(D(2026, 11, 28), 28)[:2] == (D(2026, 9, 29), D(2026, 10, 28))   # el 28 todavia se esta trabajando
    assert cu.ciclo_cerrado(D(2027, 1, 15), 28)[:2] == (D(2026, 11, 29), D(2026, 12, 28))   # cruza de año


def test_febrero_cierra_el_28_aunque_sea_el_ultimo_dia_y_en_bisiesto_el_29_ya_es_del_siguiente():
    assert cu.ciclo_cerrado(D(2027, 2, 27), 28)[:2] == (D(2026, 12, 29), D(2027, 1, 28))
    assert cu.ciclo_cerrado(D(2027, 2, 28), 28)[:2] == (D(2027, 1, 29), D(2027, 2, 28))     # ultimo dia de febrero: se cierra
    assert cu.ciclo_cerrado(D(2027, 3, 1), 28)[:2] == (D(2027, 1, 29), D(2027, 2, 28))
    assert cu.ciclo_en_curso(D(2027, 3, 1), 28)[:2] == (D(2027, 3, 1), D(2027, 3, 28))      # sin 29 de febrero: empieza el 1
    assert cu.ciclo_cerrado(D(2028, 2, 28), 28)[:2] == (D(2027, 12, 29), D(2028, 1, 28))    # bisiesto: el 28 aun no es el ultimo dia
    assert cu.ciclo_en_curso(D(2028, 2, 29), 28)[:2] == (D(2028, 2, 29), D(2028, 3, 28))


def test_el_ciclo_en_curso_sigue_al_cerrado_sin_huecos_ni_solapes():
    d = D(2026, 1, 1)
    while d < D(2028, 4, 1):
        _, fin_cerrado, _ = cu.ciclo_cerrado(d, 28)
        ini, fin, _ = cu.ciclo_en_curso(d, 28)
        assert ini == fin_cerrado + dt.timedelta(days=1), d
        assert fin >= ini and (fin - ini).days <= 31, d
        assert 0 <= cu.dias_para_corte(d, 28) <= 31, d
        d += dt.timedelta(days=1)


def test_etiqueta_legible():
    assert cu.ciclo_cerrado(D(2026, 12, 1), 28)[2] == "29 oct – 28 nov 2026"
    assert cu.ciclo_en_curso(D(2026, 12, 1), 28)[2] == "29 nov – 28 dic 2026"


def test_rango_periodo_ciclo_y_ciclo_actual():
    # sin ciclo propio, el ciclo es el mes calendario (ya no hay un corte unico el 28)
    assert rp.rango_periodo("ciclo", D(2026, 12, 1)) == (D(2026, 11, 1), D(2026, 11, 30), "ciclo 1 nov – 30 nov 2026")
    d, h, et = rp.rango_periodo("ciclo_actual", D(2026, 12, 10))
    assert (d, h) == (D(2026, 12, 1), D(2026, 12, 10)) and "en curso" in et    # el ciclo en curso se ve hasta hoy
    assert "ciclo" in rp.PERIODOS_RANKING and "ciclo_actual" in rp.PERIODOS_RANKING
    assert rp.rango_periodo("mes", D(2026, 12, 10))[0] == D(2026, 12, 1)         # lo de antes no cambia
    assert rp.rango_periodo("anterior", D(2026, 12, 10))[:2] == (D(2026, 11, 1), D(2026, 11, 30))


def test_lo_del_29_al_31_cae_en_el_ciclo_siguiente():
    f = D(2026, 10, 30)                                      # una diferencia del 30 de octubre...
    ini, fin, _ = cu.ciclo_cerrado(D(2026, 12, 1), 28)           # ...entra en 29 oct - 28 nov (se descuenta el 1 de diciembre)
    assert ini <= f <= fin
    ini2, fin2, _ = cu.ciclo_cerrado(D(2026, 11, 5), 28)         # y NO en el que cerro el 28 de octubre (29 sep - 28 oct)
    assert not (ini2 <= f <= fin2)


# ---------------------------------------------------------------------
# La vista simple de pagos del ciclo
# ---------------------------------------------------------------------
def _p28():
    """Personal con TODOS configurados con corte 28 y pago el 1 (como era el ciclo unico de antes)."""
    from tests import test_reportes as tr

    p = tr._personal()
    p["dia_corte"], p["dia_pago"] = "28", "1"
    extra = pd.DataFrame([{"nombre": n, "local": "Colon-H0715", "alias": "", "activo": "si", "dia_corte": "28", "dia_pago": "1"}
                          for n in ("Ana", "Luis", "Pedro")])
    return pd.concat([p, extra], ignore_index=True)


def _pagos(hoy=D(2026, 10, 18), ciclo="en_curso", ajustes=None):
    from tests import test_reportes as tr

    return rp.resumen_pago_ciclo(
        tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes() if ajustes is None else ajustes,
        _p28(), hoy, ciclo,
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

    txt = rp.reporte_liquidacion(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), _p28(),
                                 D(2026, 11, 2), "ciclo")
    assert "Liquidación FINAL por trabajador" in txt and "ciclo 29 sep – 28 oct 2026" in txt
    txt2 = rp.reporte_liquidacion(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), _p28(),
                                  D(2026, 10, 18), "ciclo_actual")
    assert "FINAL" not in txt2 and "ciclo en curso" in txt2


def _prog(monkeypatch):
    from tests import test_informe as ti

    prog, enviados, guardado = ti._programador(monkeypatch)
    pedidos = []
    import bot_telegram as bot

    monkeypatch.setenv("LIQUIDACION_DIA", "auto")   # apagada de fabrica; estas pruebas la prenden
    monkeypatch.delenv("LIQUIDACION_FINAL_DIA", raising=False)
    monkeypatch.setattr(bot, "_personal_df", lambda: None)             # sin ciclos propios, salvo que la prueba los ponga
    monkeypatch.setattr(bot, "generar_respuesta", lambda comando, arg: pedidos.append((comando, arg)) or "texto")
    monkeypatch.setattr(bot, "enviar_a_todos", lambda token, texto: enviados.append(texto))
    return prog, pedidos, enviados


def test_la_liquidacion_sale_la_vispera_del_pago_con_el_ciclo_cerrado(monkeypatch):
    prog, pedidos, _ = _prog(monkeypatch)
    prog._liquidacion(dt.datetime(2026, 11, 28, 22, 0))
    assert pedidos == []                                            # el ciclo recien cierra el 28
    prog._liquidacion(dt.datetime(2026, 11, 30, 21, 29))           # la vispera del pago del 1, antes de las 21:30
    assert pedidos == []
    prog._liquidacion(dt.datetime(2026, 11, 30, 21, 30))
    assert pedidos == [("liquidacion", "ciclo")]
    prog._liquidacion(dt.datetime(2026, 12, 1, 9, 0))              # ya salio: no se repite
    assert len(pedidos) == 1
    prog, pedidos, _ = _prog(monkeypatch)
    prog._liquidacion(dt.datetime(2026, 12, 1, 9, 0))              # el bot estaba apagado: sale al volver, hasta el dia del pago
    assert pedidos == [("liquidacion", "ciclo")]
    prog, pedidos, _ = _prog(monkeypatch)
    prog._liquidacion(dt.datetime(2026, 12, 2, 9, 0))              # pero ya no despues del pago
    assert pedidos == []
    monkeypatch.setenv("LIQUIDACION_DIA", "off")
    prog._liquidacion(dt.datetime(2026, 11, 30, 22, 0))
    assert pedidos == []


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



# ---------------------------------------------------------------------
# El ciclo PROPIO de cada trabajador (hoja Personal: dia_corte y dia_pago)
# ---------------------------------------------------------------------
def test_ciclo_con_cualquier_dia_de_corte():
    assert cu.ciclo_cerrado(D(2026, 12, 1), 15)[:2] == (D(2026, 10, 16), D(2026, 11, 15))
    assert cu.ciclo_en_curso(D(2026, 12, 1), 15)[:2] == (D(2026, 11, 16), D(2026, 12, 15))
    # corte 31 = fin de mes: el ciclo es el mes calendario (en febrero, hasta el 28)
    assert cu.ciclo_cerrado(D(2026, 12, 1), 31)[:2] == (D(2026, 11, 1), D(2026, 11, 30))
    assert cu.ciclo_en_curso(D(2026, 12, 1), 31)[:2] == (D(2026, 12, 1), D(2026, 12, 31))
    assert cu.ciclo_cerrado(D(2027, 3, 1), 31)[:2] == (D(2027, 2, 1), D(2027, 2, 28))
    for corte in (1, 5, 15, 20, 28, 30, 31):                          # sin huecos ni solapes para ningun corte
        d = D(2026, 12, 20)
        for _ in range(400):
            d += dt.timedelta(days=1)
            _, fin_c, _ = cu.ciclo_cerrado(d, corte)
            ini, fin, _ = cu.ciclo_en_curso(d, corte)
            assert ini == fin_c + dt.timedelta(days=1) and fin >= ini and fin >= d - dt.timedelta(days=1), (corte, d)


def test_el_dia_de_pago_y_los_valores_que_faltan():
    assert cu.normalizar_ciclo() == (31, 1) and cu.normalizar_ciclo("", "") == (31, 1)   # sin nada: mes calendario
    assert cu.normalizar_ciclo(None, 15) == (12, 15)          # solo se sabe cuando cobra: corte 3 dias antes
    assert cu.normalizar_ciclo(None, 31) == (28, 31) and cu.normalizar_ciclo(None, 1) == (31, 1)
    assert cu.normalizar_ciclo(15, None) == (15, 18) and cu.normalizar_ciclo(31, None) == (31, 1)
    assert cu.normalizar_ciclo("fin de mes", 5) == (31, 5) and cu.normalizar_ciclo("x", "99") == (31, 1)
    assert cu.fecha_pago(D(2026, 11, 28), 1) == D(2026, 12, 1)
    assert cu.fecha_pago(D(2026, 11, 15), 20) == D(2026, 11, 20)
    assert cu.fecha_pago(D(2026, 11, 28), 31) == D(2026, 11, 30)    # 31 en un mes de 30 dias: el ultimo dia
    assert cu.fecha_pago(D(2027, 1, 28), 31) == D(2027, 1, 31)
    m = cu.momentos_del_ciclo(D(2026, 12, 1), 28, 1)
    assert (m["fin"], m["dia_pago"], m["vispera"]) == (D(2026, 11, 28), D(2026, 12, 1), D(2026, 11, 30))


def _personal_con_ciclos(**ciclos):
    from tests import test_reportes as tr

    p = _p28()
    for nombre, (corte, pago) in ciclos.items():
        fila = {"nombre": nombre, "local": "Colon-H0715", "alias": "", "activo": "si", "dia_corte": corte, "dia_pago": pago}
        p = pd.concat([p[p["nombre"] != nombre], pd.DataFrame([fila])], ignore_index=True)
    return p


def test_cada_trabajador_se_liquida_con_su_ciclo_y_su_dia_de_pago():
    from tests import test_reportes as tr

    personal = _personal_con_ciclos(Ana=("15", "20"))               # Ana: corte el 15, paga el 20; los demas, 28 y 1
    tabla, info = rp.resumen_pago_ciclo(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), personal,
                                        D(2026, 10, 18), "en_curso")
    t = tabla.set_index("Trabajador")
    assert t.loc["Ana", "Ciclo"] == "16 oct – 15 nov" and t.loc["Ana", "Se paga"] == "20/11"
    assert t.loc["Maria", "Ciclo"] == "29 sep – 28 oct" and t.loc["Maria", "Se paga"] == "01/11"
    assert round(t.loc["Ana", "A descontar (S/)"], 2) == 19.38           # el faltante del 18/10 cae en SU ciclo en curso
    assert [g["nombre_ciclo"] for g in info["grupos"]] == ["corte el 15, paga el 20", "corte el 28, paga el 1"]
    assert info["grupos"][0]["dia_pago"] == D(2026, 11, 20) and info["grupos"][1]["dia_pago"] == D(2026, 11, 1)
    assert round(info["total_descuento"], 2) == round(tabla["A descontar (S/)"].sum(), 2)
    assert list(tabla.columns) == rp.COLUMNAS_PAGO_CICLO
    # con el ciclo ya cerrado, el faltante del 18/10 todavia no entra en el de Ana (16 sep - 15 oct)
    cerrado, info2 = rp.resumen_pago_ciclo(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), personal,
                                           D(2026, 10, 18), "cerrado")
    c = cerrado.set_index("Trabajador")
    assert c.loc["Ana", "A descontar (S/)"] == 0.0 and c.loc["Ana", "Ciclo"] == "16 sep – 15 oct"
    assert info2["grupos"][0]["etiqueta"] == "16 sep – 15 oct 2026"


def test_sin_ciclo_configurado_se_liquida_por_mes_calendario():
    from tests import test_reportes as tr

    tabla, info = rp.resumen_pago_ciclo(tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), tr._personal(),
                                        D(2026, 10, 18), "en_curso")
    assert len(info["grupos"]) == 1 and set(tabla["Ciclo"]) == {"1 oct – 31 oct"} and set(tabla["Se paga"]) == {"01/11"}
    assert rp.grupos_de_ciclo(None) == [(31, 1)] and rp.ciclos_por_persona(None) == {}
    assert info["grupos"][0]["nombre_ciclo"] == "corte fin de mes, paga el 1"
    # el aviso de quienes todavia no tienen su ciclo
    assert rp.sin_ciclo_configurado(tr._personal()) == ["Maria"]                      # Rosa esta inactiva
    assert rp.sin_ciclo_configurado(_personal_con_ciclos(Ana=("15", "20"))) == []
    assert rp.sin_ciclo_configurado(None) == []


def test_la_liquidacion_del_bot_separa_un_bloque_por_ciclo():
    from tests import test_reportes as tr

    personal = _personal_con_ciclos(Ana=("15", "20"))
    args = (tr._registros(), tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), personal, D(2026, 10, 18))
    txt = rp.reporte_liquidacion(*args, "ciclo_actual")
    assert txt.count("Liquidación por trabajador") == 2 and "corte el 28, paga el 1 · se paga el 01/11" in txt
    assert "corte el 15, paga el 20 · se paga el 20/11" in txt and "ciclo en curso 16 oct – 15 nov 2026" in txt
    solo_ana = rp.reporte_liquidacion(*args, "ciclo_actual", "", None, (15, 20))
    assert "<b>Ana</b>" in solo_ana and "Luis" not in solo_ana and "Liquidación por trabajador" in solo_ana
    # filtrando por un nombre, solo sale el bloque de su ciclo
    assert rp.reporte_liquidacion(*args, "ciclo_actual", "ana").count("Liquidación por trabajador") == 1
    assert rp.reporte_liquidacion(*args, "mes").count("Liquidación por trabajador") == 1     # el mes calendario no cambia


def test_el_scheduler_manda_cada_ciclo_en_su_fecha(monkeypatch):
    import bot_telegram as bot

    prog, pedidos, _ = _prog(monkeypatch)
    monkeypatch.setattr(bot, "_personal_df", lambda: _personal_con_ciclos(Ana=("15", "20")))
    guardado = []
    monkeypatch.setattr(bot.sh, "guardar_estado_bot", lambda clave, valor, unico=True: guardado.append((clave, valor)))
    prog._liquidacion(dt.datetime(2026, 11, 19, 21, 29))
    assert pedidos == []
    prog._liquidacion(dt.datetime(2026, 11, 19, 21, 30))             # la vispera del pago del 20 de Ana
    assert pedidos == [("liquidacion", "ciclo @15-20")] and guardado == [("ultima_liquidacion_c15p20", "2026-11")]
    prog._liquidacion(dt.datetime(2026, 11, 19, 22, 0))
    assert len(pedidos) == 1                                          # no se repite
    prog._liquidacion(dt.datetime(2026, 11, 30, 21, 30))             # y la vispera del 1 es la de los demas
    assert pedidos[-1] == ("liquidacion", "ciclo @28-1") and guardado[-1] == ("ultima_liquidacion_c28p1", "2026-11")


def test_el_pdf_de_un_ciclo_propio_sale_el_dia_siguiente_al_corte_con_su_gente(monkeypatch):
    from tests import test_informe as ti

    prog, enviados, guardado = ti._programador(monkeypatch)
    import bot_telegram as bot

    monkeypatch.setattr(bot, "_personal_df", lambda: _personal_con_ciclos(Ana=("15", "20")))
    prog._pdf_diferencias(dt.datetime(2026, 10, 15, 12, 0))
    assert enviados == []                                             # el corte de Ana es el 15: el PDF sale el 16
    prog._pdf_diferencias(dt.datetime(2026, 10, 16, 10, 0))
    assert [n for _, n in enviados] == ["diferencias_20260916_20261015.pdf"] * 2
    assert guardado == [("ultimo_pdf_dif_c15p20", "2026-10")]
    prog._pdf_diferencias(dt.datetime(2026, 10, 29, 10, 0))          # y el de los del corte 28, el 29
    assert guardado[-1] == ("ultimo_pdf_dif_c28p1", "2026-10") and enviados[-1][1] == "diferencias_20260929_20261028.pdf"


def test_la_hoja_del_cajero_usa_el_ciclo_de_esa_persona(monkeypatch):
    from tests import test_informe as ti

    bot = ti._bot_con_datos(monkeypatch)
    datos = [ti._registros(), ti._ajustes()]
    monkeypatch.setattr(bot, "_fresco", lambda *lectores: datos[: len(lectores)])
    monkeypatch.setattr(bot, "_personal_df", lambda: _personal_con_ciclos(Ana=("15", "20")))
    doc = bot._hoja_cajero("ana ciclo", ti.HOY)
    assert doc.nombre.endswith("_20260916_20261015.pdf") and "16 sep – 15 oct 2026" in doc.texto
    otro = bot._hoja_cajero("luis ciclo", ti.HOY)                      # sin ciclo propio: el de siempre
    assert otro.nombre.endswith("_20260829_20260928.pdf")


def test_actualizar_persona_no_borra_el_ciclo(monkeypatch):
    import sheets_utils as sh

    escrito = {}

    class Hoja:
        def get_all_values(self):
            return [sh.COLUMNAS_PERSONAL, ["Ana", "Colon", "ana l", "si", "15", "20"]]

        def update(self, values, range_name):
            escrito["valores"], escrito["rango"] = values, range_name

    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda nombre, columnas: Hoja())
    for f in (sh.get_personal_df, sh.get_registros_df, sh.get_ajustes_df, sh.get_encuestas_df):
        monkeypatch.setattr(f, "clear", lambda: None, raising=False)
    sh.actualizar_persona("Ana", "Colon", {"nombre": "Ana", "local": "Colon", "alias": "ana l|ana", "activo": "si"})
    assert escrito["valores"] == [["Ana", "Colon", "ana l|ana", "si", "15", "20"]] and escrito["rango"] == "A2:F2"
    sh.guardar_ciclo_persona("Ana", "Colon", 31, "")
    assert escrito["valores"] == [["Ana", "Colon", "ana l", "si", 31, ""]]
