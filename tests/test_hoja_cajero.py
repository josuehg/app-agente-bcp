"""La hoja de control de un cajero para firmar (informe_cajero.py) y el comando /hoja del bot."""
import datetime as dt
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import informe_cajero as ic  # noqa: E402
from tests import test_informe as ti  # noqa: E402

D1, D2 = dt.date(2026, 10, 1), dt.date(2026, 10, 31)


def _hoja(persona, ajustes=None):
    return ic.hoja_cajero(ti._registros(), ti._ajustes() if ajustes is None else ajustes, persona, D1, D2)


def test_la_hoja_junta_el_corte_y_la_entrega_de_quien_abrio_y_cerro():
    t = _hoja("Pedro")
    assert list(t.columns) == ic.COLUMNAS_HOJA and len(t) == 1
    r = t.iloc[0]
    assert (r["fecha"], r["local"], r["turno"], r["rol"]) == (dt.date(2026, 10, 17), "Colon", "Tarde", "Abrió y cerró")
    assert (r["apertura"], r["cierre"], r["diferencia"], r["entrega"], r["operaciones"]) == (3500.0, 3480.0, -20.0, -80.0, 30.0)
    # sin decidir: el corte de -20 queda Pendiente y la entrega de -80 (S/ 40 o mas) En observacion, que manda en el turno
    assert r["estado"] == ic.OBSERVACION and r["dif_estado"] == ic.PENDIENTE and r["ent_estado"] == ic.OBSERVACION


def test_lo_autorizado_se_marca_y_lo_que_cuadra_dice_cuadra():
    t = _hoja("Pedro", ti._ajustes(ti.AJ_CORTE))                 # el corte autorizado, la entrega no
    assert t.iloc[0]["dif_estado"] == ic.AUTORIZADA and t.iloc[0]["estado"] == ic.OBSERVACION
    t = _hoja("Pedro", ti._ajustes(ti.AJ_CORTE, ti.AJ_ENTREGA))
    assert t.iloc[0]["estado"] == ic.AUTORIZADA
    assert _hoja("Luis").iloc[0]["estado"] == ic.CUADRA and _hoja("Luis").iloc[0]["diferencia"] == 0.0


def test_a_cada_uno_lo_suyo_el_corte_a_quien_abrio_y_la_entrega_a_quien_cerro():
    ana = _hoja("Ana")                                           # abrio el 18; la entrega del dia 17 no es suya
    assert len(ana) == 1 and ana.iloc[0]["diferencia"] == 3.0 and pd.isna(ana.iloc[0]["entrega"])
    assert _hoja("Nadie").empty and ic.hoja_cajero(pd.DataFrame(), None, "Ana", D1, D2).empty
    assert ic.hoja_cajero(ti._registros(), None, "Ana", dt.date(2025, 1, 1), dt.date(2025, 1, 31)).empty   # sin turnos en el periodo


def test_cuando_cierra_otro_se_dice_y_la_diferencia_no_es_suya():
    reg = ti._registros()
    reg.loc[reg["id"] == "c3", "nombre"] = "Rosa"                # Luis abrio en Zol A y Rosa cerro
    luis = ic.hoja_cajero(reg, None, "Luis", D1, D2)
    rosa = ic.hoja_cajero(reg, None, "rosa", D1, D2)             # sin importar mayusculas
    assert luis.iloc[0]["rol"] == "Abrió; cerró Rosa" and rosa.iloc[0]["rol"] == "Cerró (abrió Luis)"
    assert pd.isna(rosa.iloc[0]["diferencia"]) and pd.isna(rosa.iloc[0]["operaciones"])


def test_lo_rechazado_sale_como_rechazada_en_la_hoja_y_en_las_entregas():
    reg = ti._registros()
    from cuadre import calcular_cortes
    cortes = calcular_cortes(reg[reg["fecha"] >= D1], ["local", "fecha", "turno"])
    suyo = str(cortes[cortes["nombre"] == "Pedro"]["id_cierre"].iloc[0])
    rech = {("Corte", suyo), ("Entrega de caja", suyo)}
    t = ic.hoja_cajero(reg, None, "Pedro", D1, D2, rech)
    assert (t.iloc[0]["estado"], t.iloc[0]["dif_estado"], t.iloc[0]["ent_estado"]) == (ic.RECHAZADA,) * 3
    assert ic.totales_hoja(t)["rechazadas"] == 2
    e = ic.entregas_cajero(reg, None, "Pedro", D1, D2, rech)
    assert list(e["estado"]) == [ic.RECHAZADA]
    assert ic.generar_hoja_pdf(t, "Pedro", D1, D2, "Mes", dt.datetime(2026, 10, 18), e).startswith(b"%PDF")


def test_totales_y_texto_de_la_hoja():
    t = ic.totales_hoja(_hoja("Pedro", ti._ajustes(ti.AJ_CORTE)))
    assert t == {"dias": 1, "turnos": 1, "operaciones": 30, "observacion": 1, "rechazadas": 0, "pendientes": 1, "faltantes": 80.0, "sobrantes": 0.0,
                 "autorizadas": 1, "monto_autorizado": -20.0}
    txt = ic.texto_hoja("Pedro", "Mes actual", _hoja("Pedro", ti._ajustes(ti.AJ_CORTE)))
    assert "Hoja de control de caja</b> — Pedro" in txt and "🔴 Diferencias sin autorizar: 1" in txt and "Faltantes: S/ 80.00" in txt and "En observación: 1" in txt
    assert "No tiene turnos" in ic.texto_hoja("Nadie", "x", _hoja("Nadie"))
    assert "Sin diferencias pendientes" in ic.texto_hoja("Luis", "x", _hoja("Luis"))


def test_buscar_cajero_sin_acentos_ni_mayusculas_y_nombres_unicos():
    nombres = ic.nombres_de(pd.DataFrame({"nombre": ["Ana León", "ana leon", "Ana Pérez", "", None, "Luis"]}))
    assert nombres == ["Ana León", "Ana Pérez", "Luis"]
    assert ic.buscar_cajero("leon", nombres) == ["Ana León"] and ic.buscar_cajero("ANA", nombres) == ["Ana León", "Ana Pérez"]
    assert ic.buscar_cajero("ana pérez", nombres) == ["Ana Pérez"] and ic.buscar_cajero("", nombres) == [] and ic.buscar_cajero("zzz", nombres) == []


def test_el_pdf_sale_con_firmas_aunque_no_haya_turnos_y_no_lleva_motivos():
    pdf = ic.generar_hoja_pdf(_hoja("Pedro"), "Pedro", D1, D2, "Mes actual", dt.datetime(2026, 10, 18, 9, 0))
    assert pdf.startswith(b"%PDF")
    vacio = ic.generar_hoja_pdf(_hoja("Nadie"), "Nadie", D1, D2, "Mes actual", dt.datetime(2026, 10, 18, 9, 0))
    assert vacio.startswith(b"%PDF")
    # un mes entero de turnos: varias hojas y las firmas siguen saliendo (no revienta)
    muchas = pd.DataFrame({
        "fecha": [dt.date(2026, 10, 1) + dt.timedelta(days=i // 2) for i in range(70)], "local": "Colon", "turno": ["Mañana", "Tarde"] * 35,
        "rol": "Abrió y cerró", "hora_apertura": "08:00", "apertura": 3000.0, "hora_cierre": "14:00", "cierre": 3000.0, "diferencia": 0.0,
        "entrega": float("nan"), "operaciones": 40.0, "estado": ic.CUADRA, "dif_estado": "", "ent_estado": "",
    })
    assert ic.generar_hoja_pdf(muchas, "Ana", D1, D2, "Mes", dt.datetime(2026, 10, 31)).count(b"/Type /Page\n") >= 2


def test_hoja_en_el_bot_por_nombre_con_periodo_y_mensajes_de_error(monkeypatch):
    bot = ti._bot_con_datos(monkeypatch)
    datos = [ti._registros(), ti._ajustes()]
    monkeypatch.setattr(bot, "_fresco", lambda *lectores: datos[: len(lectores)])
    doc = bot.procesar_mensaje(111, "/hoja pedro", ["111"])
    assert isinstance(doc, bot.Documento) and doc.contenido.startswith(b"%PDF") and doc.nombre == "hoja_pedro_20261001_20261018.pdf"
    assert "Hoja de control de caja</b> — Pedro" in doc.texto and "Mes actual" in doc.texto
    ant = bot.procesar_mensaje(111, "/hoja anterior PEDRO", ["111"])
    assert ant.nombre == "hoja_pedro_20260901_20260930.pdf" and "No tiene turnos" in ant.texto
    assert "Escribe el nombre" in bot.procesar_mensaje(111, "/hoja", ["111"])
    assert "No encontré a nadie" in bot.procesar_mensaje(111, "/hoja zzz", ["111"])
    assert isinstance(bot.procesar_mensaje(111, "/hoja ana", ["111"]), bot.Documento)         # una parte del nombre basta
    datos[0] = pd.concat([ti._registros(), ti._registros().assign(nombre="Ana Torres", id=lambda d: d["id"] + "x")])
    assert "Encontré varios" in bot.procesar_mensaje(111, "/hoja an", ["111"])              # dos nombres parecidos: pide el nombre completo
    assert "hoja" in [c for c, _ in bot.COMANDOS_MENU]
    import reportes as rp
    assert "/hoja" in rp.AYUDA


# ---------------------------------------------------------------------
# Entregas de caja (del Cierre de un turno a la siguiente Apertura)
# ---------------------------------------------------------------------
def _entregas(persona, ajustes=None):
    return ic.entregas_cajero(ti._registros(), ti._ajustes() if ajustes is None else ajustes, persona, D1, D2)


def test_la_entrega_con_diferencia_sale_para_quien_cerro_y_para_quien_recibio():
    pedro, ana = _entregas("Pedro"), _entregas("Ana")
    assert list(pedro.columns) == ic.COLUMNAS_ENTREGAS and len(pedro) == 1 and len(ana) == 1
    p = pedro.iloc[0]
    assert (p["fecha_cierre"], p["local"], p["nombre_cierre"], p["nombre_apertura"], p["diferencia"]) == (dt.date(2026, 10, 17), "Colon", "Pedro", "Ana", -80.0)
    assert (p["cierre"], p["apertura"], p["a_cargo"], p["rol"], p["estado"]) == (3480.0, 3400.0, "Pedro", "Cerró: a su cargo", ic.OBSERVACION)
    assert ana.iloc[0]["rol"] == "Recibió la caja: a cargo de Pedro" and ana.iloc[0]["a_cargo"] == "Pedro"   # se le muestra, pero no es suyo
    assert _entregas("Luis").empty and _entregas("Nadie").empty


def test_la_entrega_autorizada_se_marca_y_solo_salen_las_de_mas_de_un_sol_y_del_periodo():
    assert _entregas("Pedro", ti._ajustes(ti.AJ_ENTREGA)).iloc[0]["estado"] == ic.AUTORIZADA
    assert ic.entregas_cajero(ti._registros(), None, "Pedro", dt.date(2026, 10, 18), D2).empty        # el cierre fue el 17
    assert ic.entregas_cajero(pd.DataFrame(), None, "Pedro", D1, D2).empty


def test_texto_y_pdf_incluyen_las_entregas_con_diferencia():
    t, e = _hoja("Pedro"), _entregas("Pedro")
    assert "Entregas de caja con diferencia" in ic.texto_hoja("Pedro", "Mes", t, e) and "Entregas de caja" not in ic.texto_hoja("Pedro", "Mes", t)
    assert ic.generar_hoja_pdf(t, "Pedro", D1, D2, "Mes", dt.datetime(2026, 10, 18), e).startswith(b"%PDF")
    # quien solo recibio la caja (sin turnos propios en el periodo) igual obtiene su hoja con la entrega
    sin_turnos = ic.hoja_cajero(ti._registros(), None, "Ana", dt.date(2026, 10, 1), dt.date(2026, 10, 17))
    assert sin_turnos.empty and "No tiene turnos" not in ic.texto_hoja("Ana", "x", sin_turnos, _entregas("Ana"))
    assert ic.generar_hoja_pdf(sin_turnos, "Ana", D1, D2, "Mes", dt.datetime(2026, 10, 18), _entregas("Ana")).startswith(b"%PDF")


def test_el_bot_manda_la_hoja_con_las_entregas(monkeypatch):
    bot = ti._bot_con_datos(monkeypatch)
    datos = [ti._registros(), ti._ajustes()]
    monkeypatch.setattr(bot, "_fresco", lambda *lectores: datos[: len(lectores)])
    doc = bot.procesar_mensaje(111, "/hoja ana", ["111"])
    assert "Entregas de caja con diferencia" in doc.texto           # Ana recibio la caja con -80
    assert "Entregas de caja con diferencia" not in bot.procesar_mensaje(111, "/hoja luis", ["111"]).texto


def _turnos_falsos(n, nombre="Maria"):
    return pd.DataFrame({
        "fecha": [dt.date(2026, 11, 1) + dt.timedelta(days=i) for i in range(n)], "local": "ZolB-H4863", "turno": "Tarde",
        "rol": "Abrió y cerró", "hora_apertura": "14:24", "apertura": 5504.02, "hora_cierre": "20:40", "cierre": 5504.11, "diferencia": 0.09,
        "entrega": -0.2, "operaciones": 282.0, "estado": ic.CUADRA, "dif_estado": "", "ent_estado": "",
    })


def _entregas_falsas(n):
    return pd.DataFrame([{
        "fecha_cierre": dt.date(2026, 11, 1 + i), "local": "ZolB-H4863", "turno_cierre": "Mañana", "hora_cierre": "16:12", "nombre_cierre": nombre,
        "cierre": 5555.13, "fecha_apertura": dt.date(2026, 11, 2 + i), "turno_apertura": "Mañana", "hora_apertura": "07:24", "nombre_apertura": "Noemi",
        "apertura": 5505.13, "diferencia": -50.0, "a_cargo": nombre, "rol": "Cerró: a su cargo", "estado": ic.AUTORIZADA,
    } for i, nombre in enumerate(["Maria"] * n)], columns=ic.COLUMNAS_ENTREGAS)


def _paginas(pdf: bytes) -> int:
    return pdf.count(b"/Type /Page\n")


def test_un_mes_normal_cabe_en_una_sola_hoja_con_las_firmas():
    # el caso real: 22 turnos y 2 entregas con diferencia: antes las firmas caian a una segunda hoja
    pdf = ic.generar_hoja_pdf(_turnos_falsos(22), "Maria Cari", D1, D2, "Mes anterior", dt.datetime(2026, 12, 1, 23, 31), _entregas_falsas(2))
    assert _paginas(pdf) == 1
    assert _paginas(ic.generar_hoja_pdf(_turnos_falsos(26), "Maria Cari", D1, D2, "Mes", dt.datetime(2026, 12, 1), _entregas_falsas(3))) == 1
    assert _paginas(ic.generar_hoja_pdf(_turnos_falsos(5), "Maria Cari", D1, D2, "Mes", dt.datetime(2026, 12, 1), _entregas_falsas(0))) == 1


def test_un_mes_muy_largo_pasa_a_varias_hojas_y_las_firmas_no_quedan_solas_arriba_de_nada():
    pdf = ic.generar_hoja_pdf(_turnos_falsos(60), "Maria Cari", D1, D2, "Mes", dt.datetime(2026, 12, 1), _entregas_falsas(2))
    assert _paginas(pdf) >= 2 and pdf.startswith(b"%PDF")
