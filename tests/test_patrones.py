"""
Patrones de diferencias (/patrones) y cruce con las solicitudes de efectivo o saldo al justificar.
No necesitan credenciales ni conexion.
"""

import datetime as dt

import pandas as pd

import reportes as rp
from cuadre import patrones_en_items, solicitudes_en_ventana

HOY = dt.date(2026, 12, 5)


def _items(*filas):
    return pd.DataFrame(filas, columns=["persona", "local", "diferencia"])


def test_patrones_cuenta_faltantes_sobrantes_y_montos_repetidos_y_ignora_a_quien_tiene_pocas():
    items = _items(
        ("Ana", "Colon", -20.0), ("Ana", "Colon", -20.0), ("Ana", "Colon", -20.0), ("Ana", "Colon", -5.0),
        ("Luis", "Zol A", -10.0), ("Luis", "Zol A", 10.0), ("Luis", "Zol A", -3.0),
        ("Maria", "Colon", -50.0), ("Maria", "Colon", -50.0),            # solo 2: no llega al minimo
    )
    p = patrones_en_items(items)
    assert [x["persona"] for x in p] == ["Ana", "Luis"]                  # Ana primero (4 diferencias)
    ana, luis = p
    assert ana["n"] == 4 and ana["faltantes"] == 65.0 and ana["sobrantes"] == 0.0 and ana["solo_faltantes"] is True
    assert ana["repetido"] == (20.0, 3) and ana["local"] == "Colon"
    assert luis["n"] == 3 and luis["solo_faltantes"] is False and luis["repetido"] == (10.0, 2)   # -10 y +10 cuentan como el mismo monto
    assert patrones_en_items(items, minimo=2)[-1]["persona"] == "Maria"
    assert patrones_en_items(pd.DataFrame()) == [] and patrones_en_items(None) == []
    assert patrones_en_items(_items(("Ana", "Colon", -20.0), ("Ana", "Colon", -7.0), ("Ana", "Colon", -3.0)))[0]["repetido"] is None


def _r(id_, local, fecha, turno, tipo, nombre, hora, total):
    return {
        "id": id_, "local": local, "fecha": fecha, "turno": turno, "tipo": tipo, "nombre": nombre,
        "timestamp": pd.Timestamp(f"{fecha} {hora}"), "efectivo": total, "tarjeta": 0.0, "total": total,
        "num_operaciones": 30.0 if tipo == "Cierre" else float("nan"), "observaciones": "", "motivo_cierre_otro_nombre": "",
    }


def _tres_dias_perdiendo_20(nombre="Ana"):
    """3 dias seguidos: abre con lo que dejo el cierre anterior y cierra 20 menos (entregas en cero, cortes de -20)."""
    filas, total = [], 3500.0
    for i, dia in enumerate([dt.date(2026, 12, 2), dt.date(2026, 12, 3), dt.date(2026, 12, 4)]):
        filas.append(_r(f"a{i}", "Colon", dia, "Mañana", "Apertura", nombre, "08:00", total))
        total -= 20.0
        filas.append(_r(f"c{i}", "Colon", dia, "Mañana", "Cierre", nombre, "14:00", total))
    return pd.DataFrame(filas)


def test_el_reporte_de_patrones_dice_quien_acumula_y_que_monto_se_repite():
    txt = rp.reporte_patrones(_tres_dias_perdiendo_20(), None, HOY)
    assert txt.split("\n")[0] == "🔎 <b>Patrones de diferencias</b> — últimos 14 día(s)"
    assert "👤 <b>Ana</b> (Colon)\n   🔴 3 diferencias\n   📉 Faltaron: S/ 60.00\n   📈 Sobraron: S/ 0.00" in txt
    assert "⚠️ Todas son faltantes" in txt and "🔁 El mismo monto se repite: S/ 20.00 (3 veces)" in txt


def test_el_reporte_de_patrones_no_cuenta_lo_ya_autorizado_ni_lo_viejo_y_filtra_por_local():
    reg = _tres_dias_perdiendo_20()
    cols = ["id", "local", "fecha", "monto", "turno", "salto_id_cierre"]
    aut = pd.DataFrame([["x", "Colon", d, -20.0, "Mañana", ""] for d in (dt.date(2026, 12, 2), dt.date(2026, 12, 3), dt.date(2026, 12, 4))], columns=cols)
    assert "No hay patrones" in rp.reporte_patrones(reg, aut, HOY)
    assert "No hay patrones" in rp.reporte_patrones(reg, None, HOY + dt.timedelta(days=30))       # ya paso la ventana de 14 dias
    assert "No hay patrones" in rp.reporte_patrones(reg, None, HOY, minimo=4)
    assert "Ana" in rp.reporte_patrones(reg, None, HOY, local_filtro="colon")
    assert "No encontré ningún local" in rp.reporte_patrones(reg, None, HOY, local_filtro="zzz")
    assert "Todavía no hay registros" in rp.reporte_patrones(pd.DataFrame(), None, HOY)


def test_el_comando_patrones_del_bot_y_su_ayuda(monkeypatch):
    import bot_telegram as bot

    reg = _tres_dias_perdiendo_20()
    monkeypatch.setattr(bot, "_fresco", lambda *lectores: [reg, None])
    monkeypatch.setattr(bot.sh, "hoy_local", lambda: HOY)
    txt = bot.procesar_mensaje(111, "/patrones", ["111"])
    assert "Patrones de diferencias" in txt and "Ana" in txt
    assert "últimos 30 día(s)" in bot.procesar_mensaje(111, "/patrones 30 colon", ["111"])
    assert "/patrones" in rp.AYUDA and "patrones" in [c for c, _ in bot.COMANDOS_MENU]


def _solicitudes(*filas):
    cols = ["local", "tipo", "monto", "estado", "ts_proceso", "ts_completado"]
    return pd.DataFrame([dict(zip(cols, f)) for f in filas], columns=cols)


def test_las_solicitudes_del_tramo_se_ofrecen_como_pista_y_se_marca_la_que_coincide():
    t = pd.Timestamp
    sol = _solicitudes(
        ("Colon", "Falta saldo", 20.0, "Completada", t("2026-12-01 19:00"), t("2026-12-01 20:00")),   # dentro, coincide con 20
        ("Colon", "Falta efectivo", 500.0, "En proceso", t("2026-12-02 07:00"), pd.NaT),            # dentro, en proceso
        ("Colon", "Falta saldo", 300.0, "Completada", t("2026-11-20 10:00"), t("2026-11-20 11:00")),  # fuera del tramo
        ("Zol A", "Falta saldo", 20.0, "Completada", t("2026-12-01 19:00"), t("2026-12-01 20:00")),   # otro local
        ("Colon", "Falta saldo", 20.0, "Solicitada", pd.NaT, pd.NaT),                               # solo pedida: no se movio nada
    )
    r = solicitudes_en_ventana(sol, "Colon", t("2026-12-01 14:00"), t("2026-12-02 08:00"), -20.0)
    assert r == [
        "Pedido de falta saldo por S/ 20.00, completada el 01/12 20:00: coincide con la diferencia",
        "Pedido de falta efectivo por S/ 500.00, en proceso el 02/12 07:00",
    ]
    assert solicitudes_en_ventana(sol, "Colon", t("2026-12-10 00:00"), t("2026-12-11 00:00")) == []
    assert solicitudes_en_ventana(None, "Colon", t("2026-12-01"), t("2026-12-02")) == []
    assert solicitudes_en_ventana(sol, "Colon", None, t("2026-12-02")) == []
