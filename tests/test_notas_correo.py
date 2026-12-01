"""
Carga automatica de las notas NPS que manda BCP por correo.

- El script de Apps Script (apps_script/notas_nps_correo.js) se prueba con Node: sus funciones puras y, completo, contra
  un Google simulado (tests/apps_script_simulado.js). Si Node no esta instalado, esas pruebas se saltan.
- El aviso del bot (reportes.texto_notas_correo y Programador._notas_correo) se prueba aqui, en Python.

Los correos de ejemplo siguen la plantilla real de BCP, pero con nombres y numeros inventados.
"""

import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

RAIZ = Path(__file__).resolve().parent.parent
SCRIPT = RAIZ / "apps_script" / "notas_nps_correo.js"
SIMULADO = RAIZ / "tests" / "apps_script_simulado.js"
NODE = shutil.which("node")
con_node = pytest.mark.skipif(NODE is None, reason="Node no está instalado")


def _js(fn, *args):
    """Llama a una funcion del script con Node y devuelve su resultado."""
    codigo = (
        "const m=require(process.argv[1]);const a=JSON.parse(require('fs').readFileSync(0,'utf8'));"
        "console.log(JSON.stringify(m[a.fn](...a.args)))"
    )
    r = subprocess.run([NODE, "-e", codigo, str(SCRIPT)], input=json.dumps({"fn": fn, "args": list(args)}),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _simular(**escenario):
    escenario.setdefault("corridas", 1)
    r = subprocess.run([NODE, str(SIMULADO)], input=json.dumps(escenario), capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _cuerpo(terminal, mes_final, final, mes_parcial, parcial, fecha, nombre="BOTICA EJEMPLO"):
    return (
        f"Estimado socio agente BCP {nombre} terminal {terminal} por medio del presente correo aprovecho para darle sus "
        f"resultados en NPS - Satisfacción al {fecha} .Su nota de NPS al mes de {mes_final} fue {final}:\n\n"
        f"  * Nota NPS - Satisfacción a {mes_parcial} es {parcial}. Sus encuestas a la fecha:\n"
        "  * DETRACTORES 0 .\n  * NEUTROS 1 .\n  * PROMOTORES 7 .\n  * TOTAL ENCUESTAS 8.\n\n"
        "VENTA DE SEGUROS NOVIEMBRE 0 .\n\nEMISION DE REMESAS NOVIEMBRE 0.\n\n"
        "Por último y más importante, si su NPS, es menor a 45, se estará aplicando las penalidades.\n"
        "Atentamente\nEjecutivo Comercial\n"
    )


NOV26 = {"y": 2026, "m": 11, "d": 26}


def _ms(*fecha_hora):
    return int(dt.datetime(*fecha_hora, tzinfo=dt.timezone.utc).timestamp() * 1000)


# ---------------------------------------------------------------------
# Lectura de un correo
# ---------------------------------------------------------------------
@con_node
def test_lee_la_final_del_mes_cerrado_y_la_parcial_del_mes_en_curso():
    r = _js("leerCorreo", _cuerpo("H000715", "OCTUBRE", "90", "NOVIEMBRE", "66.666666667", "11/26/2026"), NOV26)
    assert r["terminal"] == "0715" and r["terminalCompleto"] == "H000715"
    assert r["notas"] == [
        {"tipo": "Final", "mes": "2026-10", "nota": 90, "fecha_corte": ""},
        {"tipo": "Parcial", "mes": "2026-11", "nota": 66.6, "fecha_corte": "26/11"},  # cortada a 1 decimal, nunca redondeada hacia arriba
    ]


@con_node
def test_cada_variante_de_la_plantilla_de_bcp_se_lee_igual():
    # correo del 1 de octubre: BCP todavia informaba AGOSTO como el ultimo mes cerrado, y escribe "SETIEMBRE"
    r = _js("leerCorreo", _cuerpo("H993582", "AGOSTO", "57.1 ", "SETIEMBRE", "33.3", "10/1/2026"), {"y": 2026, "m": 10, "d": 1})
    assert [(n["tipo"], n["mes"], n["nota"], n["fecha_corte"]) for n in r["notas"]] == [
        ("Final", "2026-08", 57.1, ""), ("Parcial", "2026-09", 33.3, "01/10")]
    # correo de agosto: "fue 70:" pegado, y "es 100 ." con espacio antes del punto
    r = _js("leerCorreo", _cuerpo("H996325", "JULIO", "70", "AGOSTO", "100 ", "8/20/2026"), {"y": 2026, "m": 8, "d": 20})
    assert [(n["tipo"], n["mes"], n["nota"]) for n in r["notas"]] == [("Final", "2026-07", 70), ("Parcial", "2026-08", 100)]
    # el guion largo y los acentos en HTML no rompen la lectura
    cuerpo = _cuerpo("H984863", "OCTUBRE", "84,6", "NOVIEMBRE", "100", "11/26/2026").replace("NPS - Satisfacción a", "NPS – Satisfacción a")
    assert [n["nota"] for n in _js("leerCorreo", cuerpo, NOV26)["notas"]] == [84.6, 100]


@con_node
def test_un_mes_posterior_al_del_correo_es_del_anio_anterior():
    r = _js("leerCorreo", _cuerpo("H000715", "NOVIEMBRE", "80", "ENERO", "50", "1/5/2027"), {"y": 2027, "m": 1, "d": 5})
    assert [(n["mes"], n["fecha_corte"]) for n in r["notas"]] == [("2026-11", ""), ("2027-01", "05/01")]


@con_node
def test_si_algun_dia_bcp_cambia_a_dia_mes_se_elige_la_fecha_mas_cercana_al_correo():
    # "5/1/2027" en un correo del 5 de enero: no puede ser el 1 de mayo
    assert _js("fechaDeCorte", "resultados en NPS - Satisfacción al 5/1/2027 .", {"y": 2027, "m": 1, "d": 5}) == {"y": 2027, "m": 1, "d": 5}
    assert _js("fechaDeCorte", "resultados en NPS - Satisfacción al 11/26/2026 .", NOV26) == {"y": 2026, "m": 11, "d": 26}
    # una fecha que no se parece a la del correo se descarta y manda la del correo
    assert _js("fechaDeCorte", "resultados en NPS - Satisfacción al 3/3/2020 .", NOV26) == NOV26
    assert _js("fechaDeCorte", "sin fecha", NOV26) == NOV26


@con_node
def test_lo_que_no_es_un_correo_de_notas_se_ignora():
    assert _js("leerCorreo", "Estimado socio, adjunto la comisión del mes de octubre: S/ 1,234.50", NOV26) is None
    assert _js("leerCorreo", "Nota NPS - Satisfacción a NOVIEMBRE es 50.", NOV26) is None  # sin terminal: no se sabe de quien es
    # una nota fuera de 0 a 100 o un mes que no existe no se carga
    absurdo = _cuerpo("H000715", "OCTUBRE", "150", "NOVIEMBRE", "70", "11/26/2026")
    assert [n["tipo"] for n in _js("leerCorreo", absurdo, NOV26)["notas"]] == ["Parcial"]
    assert _js("leerCorreo", _cuerpo("H000715", "OCTOBRE", "90", "NOVEMBER", "70", "11/26/2026"), NOV26) is None


@con_node
def test_los_decimales_se_cortan_y_no_se_redondean():
    assert [_js("truncar1", x) for x in (66.666666667, 54.96, 57.3, 84.6, 87.5, 100, 33.333333333)] == [66.6, 54.9, 57.3, 84.6, 87.5, 100, 33.3]


# ---------------------------------------------------------------------
# Asignar el local y decidir que escribir
# ---------------------------------------------------------------------
@con_node
def test_el_local_se_reconoce_por_los_4_ultimos_digitos_del_terminal():
    locales = ["Colon-H0715", " Fer217-H0716 ", "ZolA-H3582", "ZolB-H4863"]
    assert _js("localDeTerminal", "0715", locales) == "Colon-H0715"
    assert _js("localDeTerminal", "0716", locales) == "Fer217-H0716"
    assert _js("localDeTerminal", "9999", locales) is None
    assert _js("localDeTerminal", "0715", locales + ["Otro-H0715"]) is None  # dos locales con el mismo terminal: no se adivina


@con_node
def test_si_llegan_dos_correos_para_lo_mismo_manda_el_mas_reciente():
    def lectura(final):
        return {"terminal": "0715", "terminalCompleto": "H000715",
                "notas": [{"tipo": "Final", "mes": "2026-10", "nota": final, "fecha_corte": ""}]}
    r = _js("reunir", [{"correoMs": 2000, "lectura": lectura(80)}, {"correoMs": 1000, "lectura": lectura(70)}])
    assert len(r) == 1 and r[0]["nota"] == 80
    a = _js("asignar", r, ["Colon-H0715"])
    assert a["conLocal"][0]["local"] == "Colon-H0715" and a["sinLocal"] == []
    assert _js("asignar", r, ["ZolA-H3582"])["sinLocal"][0]["terminalCompleto"] == "H000715"


AHORA = "2026-11-27T09:00:00"


def _nueva(local="Colon-H0715", tipo="Final", mes="2026-10", nota=100.0, fecha=""):
    return {"local": local, "tipo": tipo, "mes": mes, "nota": nota, "fecha_corte": fecha}


@con_node
def test_plan_agrega_lo_nuevo_y_no_toca_lo_que_ya_esta_igual():
    p = _js("plan", [], [_nueva(), _nueva(tipo="Parcial", mes="2026-11", nota=87.5, fecha="26/11")], AHORA)
    assert p["appends"] == [
        ["2026-10", "Colon-H0715", 100, "Correo BCP", AHORA, "Final", ""],
        ["2026-11", "Colon-H0715", 87.5, "Correo BCP", AHORA, "Parcial", "26/11"],
    ]
    existentes = [["2026-10", "Colon-H0715", 100, "Correo BCP", "2026-11-20T10:00:00", "Final", ""],
                  ["2026-11", "Colon-H0715", "87.5", "Correo BCP", "2026-11-20T10:00:00", "Parcial", "26/11"]]
    p = _js("plan", existentes, [_nueva(), _nueva(tipo="Parcial", mes="2026-11", nota=87.5, fecha="26/11")], AHORA)
    assert p["appends"] == [] and p["updates"] == [] and p["sinCambio"] == 2


@con_node
def test_plan_una_final_y_una_parcial_del_mismo_mes_son_filas_distintas_y_el_tipo_vacio_cuenta_como_final():
    existentes = [["2026-10", "Colon-H0715", 100, "Josué", "2026-11-01T10:00:00", "", ""]]  # cargada a mano, sin tipo = Final
    p = _js("plan", existentes, [_nueva(), _nueva(tipo="Parcial", mes="2026-10", nota=40, fecha="15/10")], AHORA)
    assert p["sinCambio"] == 1 and len(p["appends"]) == 1 and p["appends"][0][5] == "Parcial"


@con_node
def test_plan_si_bcp_cambia_la_nota_manda_bcp_pero_queda_anotado_quien_la_habia_cargado():
    existentes = [["2026-10", "Colon-H0715", 90, "Josué", "2026-11-01T10:00:00", "Final", ""],
                  ["2026-11", "Colon-H0715", 66.6, "Correo BCP", "2026-11-20T10:00:00", "Parcial", "19/11"]]
    p = _js("plan", existentes, [_nueva(nota=100), _nueva(tipo="Parcial", mes="2026-11", nota=87.5, fecha="26/11")], AHORA)
    assert p["updates"] == [
        {"fila": 2, "valores": ["2026-10", "Colon-H0715", 100, "Correo BCP (antes 90, cargó Josué)", AHORA, "Final", ""]},
        {"fila": 3, "valores": ["2026-11", "Colon-H0715", 87.5, "Correo BCP", AHORA, "Parcial", "26/11"]},
    ]
    assert [(c["tipo"], c["antes"], c["nota"]) for c in p["cambios"]] == [("Final", 90, 100), ("Parcial", 66.6, 87.5)]


@con_node
def test_plan_si_solo_cambia_la_fecha_de_corte_no_se_toca_la_hora_para_que_el_bot_no_avise_de_nuevo():
    existentes = [["2026-11", "Colon-H0715", 66.6, "Correo BCP", "2026-11-20T10:00:00", "Parcial", "19/11"]]
    p = _js("plan", existentes, [_nueva(tipo="Parcial", mes="2026-11", nota=66.6, fecha="26/11")], AHORA)
    assert p["updates"] == [{"fila": 2, "valores": ["2026-11", "Colon-H0715", 66.6, "Correo BCP", "2026-11-20T10:00:00", "Parcial", "26/11"]}]
    assert p["cambios"] == []


@con_node
def test_plan_reconoce_el_mes_aunque_google_lo_haya_convertido_en_fecha():
    codigo = (
        "const m=require(process.argv[1]);"
        "const p=m.plan([[new Date(2026,9,1),'Colon-H0715',100,'Correo BCP','x','Final','']],"
        "[{local:'Colon-H0715',tipo:'Final',mes:'2026-10',nota:100,fecha_corte:''}],'ahora');"
        "console.log(JSON.stringify([p.sinCambio,p.appends.length]))"
    )
    r = subprocess.run([NODE, "-e", codigo, str(SCRIPT)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert json.loads(r.stdout) == [1, 0]


# ---------------------------------------------------------------------
# El cuerpo del correo y el remitente
# ---------------------------------------------------------------------
@con_node
def test_el_html_se_pasa_a_texto_y_se_lee_igual():
    html = ("<div><p>Estimado socio agente BCP terminal H000715 resultados en NPS - Satisfacci&oacute;n al 11/26/2026 .</p>"
            "<p>Su nota de NPS al mes de OCTUBRE fue&nbsp;100:</p><ul><li>Nota NPS - Satisfacci&oacute;n a NOVIEMBRE es <b>87.5</b>.</li></ul></div>")
    texto = _js("htmlATexto", html)
    assert "<" not in texto and "Satisfacción" in texto
    assert [n["nota"] for n in _js("leerCorreo", texto, NOV26)["notas"]] == [100, 87.5]


@con_node
def test_solo_se_aceptan_los_remitentes_de_la_lista():
    r = ["rudychaveza@bcp.com.pe"]
    assert _js("remitenteValido", "Rudy Chávez <RudyChaveza@bcp.com.pe>", r) is True
    assert _js("remitenteValido", "rudychaveza@bcp.com.pe", r) is True
    assert _js("remitenteValido", "Rudy Chávez <rudychaveza@bcp.com.pe.falso.com>", r) is False
    assert _js("remitenteValido", "Rudy Chávez <otro@bcp.com.pe>", r) is False
    assert _js("remitenteValido", "rudychaveza@bcp.com.pe <atacante@gmail.com>", r) is False  # el nombre visible no cuenta


# ---------------------------------------------------------------------
# El correo mensual de comisiones de la ejecutiva de Faucett (trae la nota FINAL del mes)
# ---------------------------------------------------------------------
def _comision(terminal="H994900", mes="OCTUBRE", nota="94.117647058823536", total="s/2000.5"):
    return (
        f"AREQUIPA, 05 DE NOVIEMBRE DEL 2026\n\nEstimado Socio Agente BCP BOTICA EJEMPLO - Terminal N° {terminal}\n"
        f"Por medio del presente correo lo saludamos; le damos sus resultados correspondientes al mes de {mes} 2026.\n\n"
        f"Recuerde que la meta mínima de NPS (encuestas) es 75%.\nRESULTADO NPS {mes} 2026\n {nota}\n\n"
        "LLEGASTE A LA META, FELICITACIONES\nSocio, recuerde que, si su promedio de NPS es menor al 45%, se aplicarán descuentos.\n\n"
        f"RESUMEN {mes} 2026\nTOTAL TRANSACCIONES POS\n 9100\nVENTA DE SEGUROS S/5.99\ns/0\nTVS COMISIÓN\ns/0\nDEVOLUCIÓN NPS\ns/0\n"
        f"NPS - 2 SOLES {mes}\ns/0\nDESCUENTO NPS (ENCUESTAS)\ns/0\nTOTAL COMISIÓN {mes} 2026 (EMISIÓN DE COMPROBANTE)\n{total}\n"
        "Fecha Máxima de entrega MIERCOLES 11/11/2026.\nCAMPAÑAS NOVIEMBRE 2026\nMarion Estremadoyro\nEjecutiva comercial Agente BCP\n"
    )


@con_node
def test_del_correo_de_comisiones_solo_se_lee_la_nota_final_y_se_ignoran_los_montos():
    r = _js("leerCorreo", _comision(), NOV26)
    assert r["terminal"] == "4900" and r["terminalCompleto"] == "H994900"
    assert r["notas"] == [{"tipo": "Final", "mes": "2026-10", "nota": 94.1, "fecha_corte": ""}]  # cortada a 1 decimal; el mes y el anio vienen en la frase
    # sin la frase "RESULTADO NPS ..." no hay nota, por mas numeros y montos que traiga el correo
    sin_nota = _comision().replace("RESULTADO NPS OCTUBRE 2026\n 94.117647058823536", "RESULTADO DEL MES")
    assert _js("leerCorreo", sin_nota, NOV26) is None
    # una nota fuera de rango o un mes inventado no se carga
    assert _js("leerCorreo", _comision(nota="940"), NOV26) is None
    assert _js("leerCorreo", _comision(mes="OCTOBRE"), NOV26) is None


@con_node
def test_las_dos_ejecutivas_son_remitentes_validos_pero_nadie_mas():
    r = ["rudychaveza@bcp.com.pe", "mestremadoyro@bcp.com.pe"]
    assert _js("remitenteValido", "Marion Estremadoyro Pacon <mestremadoyro@bcp.com.pe>", r) is True
    assert _js("remitenteValido", "Marion <mestremadoyro@bcp.com.pe.falso.net>", r) is False


# ---------------------------------------------------------------------
# El script completo contra un Google simulado
# ---------------------------------------------------------------------
LOCALES = ["Colon-H0715", "Fer217-H0716", "ZolA-H3582"]
RUDY = "Rudy Chávez <rudychaveza@bcp.com.pe>"


def _msg(id_, terminal, mes_final, final, mes_parcial, parcial, fecha, internal, de=RUDY, **extra):
    return {"id": id_, "from": de, "internalDate": internal, "cuerpo": _cuerpo(terminal, mes_final, final, mes_parcial, parcial, fecha), **extra}


@con_node
def test_script_completo_crea_la_hoja_carga_las_notas_y_la_segunda_corrida_no_duplica_nada():
    t = _ms(2026, 11, 26, 17, 1)
    mensajes = [
        _msg("m1", "H000715", "OCTUBRE", "90", "NOVIEMBRE", "66.666666667", "11/26/2026", t),
        _msg("m2", "H000716", "OCTUBRE", "100", "NOVIEMBRE", "33.333333333", "11/26/2026", t + 1000),
        _msg("m3", "H999999", "OCTUBRE", "80", "NOVIEMBRE", "70", "11/26/2026", t + 2000),                 # terminal que no es de ningun local
        _msg("m4", "H000715", "OCTUBRE", "50", "NOVIEMBRE", "10", "11/19/2026", t - 7 * 86400000),          # mas antiguo: manda el del 26
        _msg("m5", "H000715", "OCTUBRE", "1", "NOVIEMBRE", "1", "11/26/2026", t + 3000, de="Rudy <atacante@gmail.com>"),  # remitente falso
        {"id": "m6", "from": RUDY, "internalDate": t, "cuerpo": "Adjunto la comisión Agente BCP del mes de octubre: S/ 1,200.00"},  # no es de notas
    ]
    r = _simular(locales=LOCALES, notas=None, sinLocal=None, mensajes=mensajes, corridas=2)
    assert r["error"] is None
    assert r["notas"][0] == ["mes", "local", "nota", "cargado_por", "timestamp", "tipo", "fecha_corte"]
    filas = {(f[0], f[1], f[5]): (f[2], f[3], f[6]) for f in r["notas"][1:]}
    assert filas == {
        ("2026-10", "Colon-H0715", "Final"): (90, "Correo BCP", ""),
        ("2026-11", "Colon-H0715", "Parcial"): (66.6, "Correo BCP", "26/11"),
        ("2026-10", "Fer217-H0716", "Final"): (100, "Correo BCP", ""),
        ("2026-11", "Fer217-H0716", "Parcial"): (33.3, "Correo BCP", "26/11"),
    }
    assert "FECHA" not in json.dumps(r["notas"]), "Sheets convirtio un mes o una fecha de corte en fecha (falto el formato de texto)"
    assert len(r["notas"]) == 5  # encabezado + 4: la 2.a corrida no duplico nada
    assert "Notas nuevas: 4" in r["logs"][0] and "Terminales sin local: 2" in r["logs"][0]
    assert "Notas nuevas: 0" in r["logs"][1] and "Sin cambios: 4" in r["logs"][1] and "Terminales sin local: 0" in r["logs"][1]
    assert [(f[1], f[3]) for f in r["sinLocal"][1:]] == [("H999999", "Final"), ("H999999", "Parcial")]
    assert r["pedidos"] > 0 and r["autorizacionEnTodos"]
    assert "from:(rudychaveza@bcp.com.pe OR mestremadoyro@bcp.com.pe)" in r["consulta"] and "newer_than:45d" in r["consulta"]


@con_node
def test_script_completo_carga_la_final_de_faucett_desde_el_correo_de_comisiones():
    marion = "Marion Estremadoyro Pacon <mestremadoyro@bcp.com.pe>"
    mensajes = [
        {"id": "c1", "from": marion, "internalDate": _ms(2026, 11, 6, 0, 29), "cuerpo": _comision()},
        _msg("m1", "H000715", "OCTUBRE", "90", "NOVIEMBRE", "70", "11/26/2026", _ms(2026, 11, 26, 17)),
        # el mismo correo de comisiones, pero enviado por otra persona: no se acepta
        {"id": "c2", "from": "Otro <alguien@bcp.com.pe>", "internalDate": _ms(2026, 11, 7), "cuerpo": _comision(nota="10")},
    ]
    r = _simular(locales=LOCALES + ["Faucett A50-H4900"], notas=None, sinLocal=None, mensajes=mensajes)
    assert r["error"] is None
    filas = {(f[0], f[1], f[5]): f[2] for f in r["notas"][1:]}
    assert filas[("2026-10", "Faucett A50-H4900", "Final")] == 94.1
    assert filas[("2026-10", "Colon-H0715", "Final")] == 90 and len(filas) == 3
    # si el local de Faucett no esta en Config con ese codigo, la nota queda en NotasSinLocal y no se pierde
    r = _simular(locales=LOCALES, notas=None, sinLocal=None, mensajes=mensajes[:1])
    assert len(r["notas"]) == 1 and [f[1] for f in r["sinLocal"][1:]] == ["H994900"]


def _hilo_reenviado(*bloques):
    """Lo que Gmail arma con 'Reenviar todo': los correos del hilo uno tras otro, cada uno con su encabezado."""
    cabecera = ("---------- Forwarded message ---------\nDe: Rudy Chávez <rudychaveza@bcp.com.pe>\nDate: jue, 26 nov 2026\n"
                "Subject: Satisfacción cliente NPS - Venta de seguros y Remesas\nTo: <josuehuertasg@gmail.com>\n\n")
    return "Estas son las notas que me mandaron.\n\n" + "\n\n".join(cabecera + b for b in bloques)


def _estilo_gmail(cuerpo):
    """Como queda un correo reenviado: Gmail convierte las negritas en asteriscos (sacado de un reenvio real)."""
    return (cuerpo.replace("al mes de OCTUBRE fue", "al mes de *OCTUBRE *fue")
                  .replace("  * Nota NPS - Satisfacción a NOVIEMBRE es 70.", "   - *Nota NPS – Satisfacción a NOVIEMBRE es 70*.")
                  .replace("  * DETRACTORES 0 .", "   - *DETRACTORES 0 .*")
                  .replace("Atentamente\nEjecutivo Comercial", "*Atentamente*\n*Ejecutivo Comercial*"))


@con_node
def test_las_negritas_que_gmail_convierte_en_asteriscos_al_reenviar_no_rompen_la_lectura():
    cuerpo = _estilo_gmail(_cuerpo("H000715", "OCTUBRE", "90", "NOVIEMBRE", "70", "11/26/2026"))
    assert "mes de *OCTUBRE *fue 90" in cuerpo and "es 70*." in cuerpo  # el formato real del reenvio
    r = _js("leerCorreo", cuerpo, NOV26)
    assert [(n["tipo"], n["mes"], n["nota"]) for n in r["notas"]] == [("Final", "2026-10", 90), ("Parcial", "2026-11", 70)]


@con_node
def test_un_hilo_reenviado_con_varios_terminales_se_lee_terminal_por_terminal():
    hilo = _hilo_reenviado(
        _cuerpo("H000715", "OCTUBRE", "90", "NOVIEMBRE", "66.666666667", "11/26/2026"),
        _cuerpo("H000716", "OCTUBRE", "100", "NOVIEMBRE", "33.333333333", "11/26/2026"),
        _cuerpo("H993582", "OCTUBRE", "84.6", "NOVIEMBRE", "100", "11/26/2026"),
    ) + "\n\n" + _comision()
    lecturas = _js("leerCorreos", hilo, {"y": 2026, "m": 12, "d": 1})
    assert [l["terminal"] for l in lecturas] == ["0715", "0716", "3582", "4900"]
    por_terminal = {l["terminal"]: [(n["tipo"], n["mes"], n["nota"], n["fecha_corte"]) for n in l["notas"]] for l in lecturas}
    assert por_terminal["0715"] == [("Final", "2026-10", 90, ""), ("Parcial", "2026-11", 66.6, "26/11")]  # cada nota con SU terminal
    assert por_terminal["0716"] == [("Final", "2026-10", 100, ""), ("Parcial", "2026-11", 33.3, "26/11")]
    assert por_terminal["3582"] == [("Final", "2026-10", 84.6, ""), ("Parcial", "2026-11", 100, "26/11")]
    assert por_terminal["4900"] == [("Final", "2026-10", 94.1, "")]
    assert len(_js("leerCorreos", _cuerpo("H000715", "OCTUBRE", "90", "NOVIEMBRE", "70", "11/26/2026"), NOV26)) == 1  # un correo normal: uno solo
    assert _js("leerCorreos", "Hola, ¿cómo estás? Nada de notas por aquí.", NOV26) == []


@con_node
def test_script_completo_con_los_correos_reenviados_a_mano_solo_si_se_agrega_tu_direccion_como_remitente():
    reenviado = {"id": "f1", "from": "Josue Huertas <josuehuertasg@gmail.com>", "internalDate": _ms(2026, 12, 1, 18, 0),
                 "cuerpo": _hilo_reenviado(
                     _estilo_gmail(_cuerpo("H000715", "OCTUBRE", "90", "NOVIEMBRE", "66.666666667", "11/26/2026")),
                     _estilo_gmail(_cuerpo("H000716", "OCTUBRE", "100", "NOVIEMBRE", "33.333333333", "11/26/2026")))}
    por_defecto = _simular(locales=LOCALES, notas=[], sinLocal=None, mensajes=[reenviado])
    assert len(por_defecto["notas"]) == 1 and "Notas nuevas: 0" in por_defecto["logs"][0]   # un reenvio manual NO entra por defecto
    r = _simular(locales=LOCALES, notas=[], sinLocal=None, mensajes=[reenviado],
                 remitentes=["rudychaveza@bcp.com.pe", "josuehuertasg@gmail.com"])
    filas = {(f[0], f[1], f[5]): (f[2], f[6]) for f in r["notas"][1:]}
    assert filas == {
        ("2026-10", "Colon-H0715", "Final"): (90, ""), ("2026-11", "Colon-H0715", "Parcial"): (66.6, "26/11"),
        ("2026-10", "Fer217-H0716", "Final"): (100, ""), ("2026-11", "Fer217-H0716", "Parcial"): (33.3, "26/11"),
    }


@con_node
def test_script_completo_actualiza_lo_que_cambio_y_respeta_lo_demas():
    t = _ms(2026, 11, 26, 17, 1)
    notas = [
        ["2026-10", "Colon-H0715", "90", "Josué", "2026-11-01T10:00:00", "Final", ""],               # a mano; BCP dice 90 (sin cambio)
        ["2026-11", "Colon-H0715", "50", "Correo BCP", "2026-11-19T10:00:00", "Parcial", "19/11"],   # BCP ahora dice 66.6
        ["2026-11", "Fer217-H0716", "33.3", "Correo BCP", "2026-11-19T10:00:00", "Parcial", "19/11"],  # misma nota, otra fecha
        ["2026-09", "Zol A-H3582", "77", "Josué", "2026-10-05T10:00:00", "Final", ""],               # no la toca nadie
    ]
    mensajes = [
        _msg("m1", "H000715", "OCTUBRE", "90", "NOVIEMBRE", "66.666666667", "11/26/2026", t),
        _msg("m2", "H000716", "OCTUBRE", "100", "NOVIEMBRE", "33.333333333", "11/26/2026", t),
    ]
    r = _simular(locales=LOCALES, notas=notas, sinLocal=None, mensajes=mensajes)
    por = {(f[0], f[1], f[5]): f for f in r["notas"][1:]}
    assert por[("2026-10", "Colon-H0715", "Final")][3] == "Josué"                                    # igual: no se pisa
    colon_p = por[("2026-11", "Colon-H0715", "Parcial")]
    assert (colon_p[2], colon_p[3], colon_p[6]) == (66.6, "Correo BCP", "26/11") and colon_p[4].startswith("2026-")
    assert colon_p[4] != "2026-11-19T10:00:00"                                                          # cambio de nota: hora nueva (el bot avisa)
    fer_p = por[("2026-11", "Fer217-H0716", "Parcial")]
    assert (fer_p[2], fer_p[4], fer_p[6]) == (33.3, "2026-11-19T10:00:00", "26/11")                     # solo fecha: la hora NO cambia
    assert por[("2026-10", "Fer217-H0716", "Final")][2] == 100                                          # lo nuevo se agrega
    assert por[("2026-09", "Zol A-H3582", "Final")][2] == "77"                                          # lo que no viene en el correo, intacto
    assert len(r["notas"]) == 1 + 5


@con_node
def test_script_completo_lee_correos_solo_html_y_si_gmail_niega_el_permiso_no_escribe_ni_muestra_la_clave():
    html = ("<p>Estimado socio agente BCP terminal H000715 resultados en NPS - Satisfacci&oacute;n al 11/26/2026 .Su nota de NPS al "
            "mes de OCTUBRE fue 100:</p><p>Nota NPS - Satisfacci&oacute;n a NOVIEMBRE es 87.5. Sus encuestas</p>")
    r = _simular(locales=LOCALES, notas=None, sinLocal=None,
                 mensajes=[{"id": "h1", "from": RUDY, "internalDate": _ms(2026, 11, 26, 17), "html": html}])
    assert r["error"] is None and sorted(f[2] for f in r["notas"][1:]) == [87.5, 100]
    r = _simular(locales=LOCALES, notas=[], sinLocal=None, accesoDenegado=True,
                 mensajes=[_msg("m1", "H000715", "OCTUBRE", "90", "NOVIEMBRE", "70", "11/26/2026", _ms(2026, 11, 26))])
    assert "403" in r["error"] and "TOKEN-FALSO" not in r["error"] and len(r["notas"]) == 1
    assert "Gmail API has not been used" in r["error"] and "Servicios" in r["error"]  # dice el motivo real y como arreglarlo


@con_node
def test_script_completo_sin_hoja_config_avisa_y_el_disparador_queda_cada_6_horas():
    r = _simular(locales=[], notas=[], sinLocal=None, mensajes=[])
    assert "Config" in r["error"]
    r = _simular(locales=LOCALES, notas=[], sinLocal=None, mensajes=[], instalar=True)
    assert "trigger cargarNotasDelCorreo cada 6 h" in r["logs"]


def test_el_manifiesto_pide_solo_lectura_de_gmail_y_solo_la_hoja_actual():
    m = json.loads((RAIZ / "apps_script" / "appsscript.json").read_text(encoding="utf-8"))
    assert m["timeZone"] == "America/Lima"
    assert "https://www.googleapis.com/auth/gmail.readonly" in m["oauthScopes"]
    assert "https://www.googleapis.com/auth/spreadsheets.currentonly" in m["oauthScopes"]
    assert not any(s.endswith("/gmail.modify") or s.endswith("/gmail.send") or s == "https://mail.google.com/" for s in m["oauthScopes"])
    assert "https://www.googleapis.com/auth/spreadsheets" not in m["oauthScopes"]  # no a todas tus hojas de calculo


# ---------------------------------------------------------------------
# El aviso del bot
# ---------------------------------------------------------------------
def _notas(*filas):
    cols = ["mes", "local", "nota", "cargado_por", "timestamp", "tipo", "fecha_corte"]
    return pd.DataFrame([dict(zip(cols, f)) for f in filas], columns=cols)


def _sin_local(*filas):
    cols = ["timestamp", "terminal", "mes", "tipo", "nota", "fecha_corte"]
    return pd.DataFrame([dict(zip(cols, f)) for f in filas], columns=cols)


def test_el_aviso_de_notas_nuevas_es_claro_y_marca_lo_que_esta_en_riesgo():
    import reportes as rp

    nuevas = _notas(
        ["2026-10", "Colon-H0715", 100.0, "Correo BCP", "t", "Final", ""],
        ["2026-11", "Colon-H0715", 87.5, "Correo BCP", "t", "Parcial", "26/11"],
        ["2026-10", "ZolB-H4863", 40.0, "Correo BCP", "t", "Final", ""],
        ["2026-11", "Fer217-H0716", 33.3, "Correo BCP", "t", "Parcial", "26/11"],
    )
    txt = rp.texto_notas_correo(nuevas)
    assert txt.split("\n") == [
        "📬 <b>Notas NPS cargadas del correo de BCP</b>",
        "", "🏪 <b>Colon-H0715</b>",
        "   ✅ Final octubre 2026: 100 · aprobada",
        "   📈 Parcial noviembre 2026 (al 26/11): 87.5 · en camino",
        "", "🏪 <b>Fer217-H0716</b>",
        "   ⚠️ Parcial noviembre 2026 (al 26/11): 33.3 · <b>EN RIESGO</b>",
        "", "🏪 <b>ZolB-H4863</b>",
        "   ❌ Final octubre 2026: 40 · <b>NO aprobada</b>",
    ]
    con_sin = rp.texto_notas_correo(nuevas.iloc[0:0], _sin_local(["t", "H123456", "2026-10", "Final", "90", ""]))
    assert "No pude asignar a ningún local" in con_sin and "📟 Terminal H123456" in con_sin


def _programador(monkeypatch, notas, sin_local):
    import bot_telegram as bot

    datos = {"get_notas_df": notas, "get_notas_sin_local_df": sin_local}
    monkeypatch.setattr(bot, "_fresco", lambda lector: datos[lector.__name__])
    enviados, guardado = [], []
    monkeypatch.setattr(bot, "enviar_a_todos", lambda token, texto: enviados.append(texto))
    monkeypatch.setattr(bot.sh, "guardar_estado_bot", lambda clave, valor, unico=True: guardado.append((clave, valor)))
    prog = bot.Programador("TOKEN")
    prog.estado = {}
    return prog, datos, enviados, guardado


def test_el_bot_avisa_solo_las_notas_nuevas_del_correo_una_vez(monkeypatch):
    notas = _notas(
        ["2026-10", "Colon-H0715", 100.0, "Josué", "2026-11-01T09:00:00", "Final", ""],               # cargada a mano: no se avisa
        ["2026-10", "Colon-H0715", 100.0, "Correo BCP", "2026-11-27T09:00:00", "Final", ""],
        ["2026-11", "Colon-H0715", 87.5, "Correo BCP", "2026-11-27T09:00:00", "Parcial", "26/11"],
    )
    prog, datos, enviados, guardado = _programador(monkeypatch, notas, _sin_local())
    ahora = dt.datetime(2026, 11, 27, 9, 30)
    prog._notas_correo(ahora)
    assert len(enviados) == 1 and "Final octubre 2026: 100" in enviados[0] and "Josué" not in enviados[0]
    assert guardado == [("ultima_nota_correo", "2026-11-27T09:00:00")]
    # sin cambios: no repite (ni siquiera lee antes de tiempo)
    prog._notas_correo(ahora)
    prog.proxima_revision_notas = 0
    prog._notas_correo(ahora)
    assert len(enviados) == 1
    # una nota nueva con hora posterior: solo avisa esa
    datos["get_notas_df"] = pd.concat([notas, _notas(["2026-11", "ZolA-H3582", 66.6, "Correo BCP", "2026-12-03T10:00:00", "Parcial", "03/12"])], ignore_index=True)
    prog.proxima_revision_notas = 0
    prog._notas_correo(ahora)
    assert len(enviados) == 2 and "ZolA-H3582" in enviados[1] and "Colon" not in enviados[1]
    assert guardado[-1] == ("ultima_nota_correo", "2026-12-03T10:00:00")


def test_el_bot_avisa_los_terminales_sin_local_y_no_hace_nada_si_no_hay_notas_del_correo(monkeypatch):
    prog, datos, enviados, guardado = _programador(monkeypatch, _notas(), _sin_local(["2026-12-03T10:00:00", "H123456", "2026-11", "Parcial", "70", "03/12"]))
    prog._notas_correo(dt.datetime(2026, 12, 3, 10, 30))
    assert len(enviados) == 1 and "Terminal H123456" in enviados[0] and guardado == [("ultima_nota_correo", "2026-12-03T10:00:00")]
    prog2, _, enviados2, guardado2 = _programador(monkeypatch, _notas(["2026-10", "Colon-H0715", 100.0, "Josué", "t", "Final", ""]), _sin_local())
    prog2._notas_correo(dt.datetime(2026, 12, 3, 10, 30))
    assert enviados2 == [] and guardado2 == []


def test_el_bot_no_se_cae_si_google_falla_y_lo_incluye_en_sus_tareas(monkeypatch):
    import bot_telegram as bot

    prog, datos, enviados, _ = _programador(monkeypatch, _notas(), _sin_local())

    def roto(lector):
        raise RuntimeError("Google ocupado")

    monkeypatch.setattr(bot, "_fresco", roto)
    prog._notas_correo(dt.datetime(2026, 12, 3, 10, 30))   # no lanza error
    assert enviados == []
    llamado = []
    for tarea in ("_resumen", "_liquidacion", "_liquidacion_final", "_turnos", "_incidencias", "_pdf_diferencias"):
        monkeypatch.setattr(prog, tarea, lambda ahora: None)
    monkeypatch.setattr(bot.sh, "telegram_chat_ids", lambda: ["111"])
    monkeypatch.setattr(prog, "_notas_correo", lambda ahora: llamado.append(ahora))
    prog.tick(dt.datetime(2026, 12, 3, 10, 30))
    assert llamado == [dt.datetime(2026, 12, 3, 10, 30)]
