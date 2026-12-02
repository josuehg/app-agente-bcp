"""
Conformidad hecha por el propio trabajador (plazo de 48 h): que se le carga a cada quien, el plazo y las respuestas.
No necesitan credenciales ni conexion.
"""

import datetime as dt

import pandas as pd

import sheets_utils as sh
from cuadre import (
    HORAS_PLAZO_CONFORMIDAD,
    RESOLUCION_RECIBI_ASI,
    calcular_cortes,
    calcular_saltos,
    marcar_autorizados,
    pendientes_de_conformidad,
)

DIA = dt.date(2026, 12, 1)


def _reg(id_, tipo, turno, hora, total, nombre, **extra):
    base = {
        "id": id_, "local": "Colon", "fecha": DIA, "turno": turno, "tipo": tipo, "nombre": nombre,
        "timestamp": pd.Timestamp(f"2026-12-01 {hora}"), "efectivo": total, "tarjeta": 0.0, "total": total,
        "num_operaciones": 30.0 if tipo == "Cierre" else float("nan"), "observaciones": "Sin novedad",
        "motivo_cierre_otro_nombre": "", "causa_diferencia": "", "detalle_diferencia": "",
    }
    base.update(extra)
    return base


def _datos(cierra="Ana"):
    """Ana abre la mañana con 3500 y cierra con 3480 (corte -20); Luis abre la tarde con 3500 (la entrega es +20, de quien cerro)."""
    return pd.DataFrame([
        _reg("a1", "Apertura", "Mañana", "08:00", 3500.0, "Ana"),
        _reg("c1", "Cierre", "Mañana", "14:00", 3480.0, cierra),
        _reg("a2", "Apertura", "Tarde", "14:30", 3500.0, "Luis", causa_diferencia=RESOLUCION_RECIBI_ASI,
             detalle_diferencia="la caja tenía 20 soles más al abrir"),
        _reg("c2", "Cierre", "Tarde", "21:00", 3500.0, "Luis"),
    ])


def _ajustes(*filas):
    cols = ["local", "fecha", "monto", "turno", "salto_id_cierre"]
    return pd.DataFrame([dict(zip(cols, f)) for f in filas], columns=cols)


def _conformidades(*filas):
    cols = ["id", "timestamp", "tipo", "id_cierre", "estado", "fecha_conformidad"]
    return pd.DataFrame([dict(zip(cols, f)) for f in filas], columns=cols)


def _pendientes(persona, ahora, ajustes=None, conformidades=None, df=None):
    df = _datos() if df is None else df
    cortes, saltos = marcar_autorizados(calcular_cortes(df, ["local", "fecha", "turno"]), calcular_saltos(df), ajustes)
    return pendientes_de_conformidad(cortes, saltos, persona, conformidades, pd.Timestamp(ahora))


def test_el_corte_se_le_carga_a_quien_abrio_y_la_entrega_a_quien_cerro():
    ana = _pendientes("Ana", "2026-12-02 12:00")
    assert list(ana["tipo"]) == ["Entrega de caja", "Corte"]            # lo mas reciente primero
    assert list(ana["diferencia"]) == [20.0, -20.0]
    assert list(ana["id_cierre"]) == ["c1", "c1"]
    assert list(ana["situacion"]) == ["pendiente", "pendiente"]
    assert "Recepción:" in ana.iloc[0]["anotado"] and "20 soles más" in ana.iloc[0]["anotado"]   # lo que dijo quien abrio
    assert "Cierre: Sin novedad" in ana.iloc[1]["anotado"]
    assert pendientes_de_conformidad is not None and _pendientes("Luis", "2026-12-02 12:00").empty  # Luis no tiene nada rojo
    # si otra persona (Pedro) cierra el corte que abrio Ana: el corte sigue siendo de Ana, y la entrega pasa a ser de Pedro
    df = _datos(cierra="Pedro")
    assert list(_pendientes("Ana", "2026-12-02 12:00", df=df)["tipo"]) == ["Corte"]
    assert list(_pendientes("Pedro", "2026-12-02 12:00", df=df)["tipo"]) == ["Entrega de caja"]


def test_el_plazo_son_48_horas_desde_que_se_detecta_y_despues_queda_notificado():
    assert HORAS_PLAZO_CONFORMIDAD == 48
    p = _pendientes("Ana", "2026-12-02 12:00")
    corte = p[p["tipo"] == "Corte"].iloc[0]
    assert corte["momento"] == pd.Timestamp("2026-12-01 14:00") and corte["plazo_hasta"] == pd.Timestamp("2026-12-03 14:00")
    assert _pendientes("Ana", "2026-12-03 13:59")["situacion"].tolist() == ["pendiente", "pendiente"]
    v = _pendientes("Ana", "2026-12-03 14:15")                         # la entrega (14:30) todavia esta en plazo, el corte (14:00) ya no
    assert dict(zip(v["tipo"], v["situacion"])) == {"Entrega de caja": "pendiente", "Corte": "vencida"}
    assert set(_pendientes("Ana", "2026-12-10 09:00")["situacion"]) == {"vencida"}


def test_lo_ya_respondido_y_lo_autorizado_no_se_vuelve_a_pedir():
    conf = _conformidades(("k1", pd.Timestamp("2026-12-02 09:00"), "Corte", "c1", "Aceptó", "2026-12-02"))
    p = _pendientes("Ana", "2026-12-02 12:00", conformidades=conf)
    assert dict(zip(p["tipo"], p["situacion"])) == {"Entrega de caja": "pendiente", "Corte": "respondida"}
    assert p[p["tipo"] == "Corte"].iloc[0]["conformidad"] == "Aceptó"
    # "Pendiente" registrado por administracion no cuenta como respuesta
    conf2 = _conformidades(("k2", pd.Timestamp("2026-12-02 09:00"), "Corte", "c1", "Pendiente", "2026-12-02"))
    assert set(_pendientes("Ana", "2026-12-02 12:00", conformidades=conf2)["situacion"]) == {"pendiente"}
    # lo que administracion ya autorizo no se le carga: no aparece
    aut = _ajustes(("Colon", DIA, -20.0, "Mañana", ""), ("Colon", DIA, 20.0, "", "c1"))
    assert _pendientes("Ana", "2026-12-02 12:00", ajustes=aut).empty


def test_el_nombre_no_distingue_mayusculas_y_sin_nombre_no_hay_nada():
    assert len(_pendientes("  ANA ", "2026-12-02 12:00")) == 2
    assert _pendientes("", "2026-12-02 12:00").empty and _pendientes(None, "2026-12-02 12:00").empty
    assert pendientes_de_conformidad(pd.DataFrame(), pd.DataFrame(), "Ana", None, pd.Timestamp("2026-12-02")).empty


def test_conformidades_pendientes_arma_todo_con_lo_ya_recordado(monkeypatch):
    df = _datos()
    monkeypatch.setattr(sh, "get_ajustes_df", lambda: _ajustes())
    monkeypatch.setattr(sh, "get_conformidades_df", lambda: _conformidades())
    monkeypatch.setattr(sh, "hoy_local", lambda: dt.date(2026, 12, 2))
    monkeypatch.setattr(sh, "ahora_local", lambda: dt.datetime(2026, 12, 2, 12, 0, tzinfo=sh.ZONA_LOCAL))
    p = sh.conformidades_pendientes(df, "Colon", "Ana")
    assert list(p["tipo"]) == ["Entrega de caja", "Corte"] and set(p["situacion"]) == {"pendiente"}
    assert sh.conformidades_pendientes(df, "Zol A", "Ana").empty                 # otro local: nada
    assert sh.conformidades_pendientes(pd.DataFrame(), "Colon", "Ana").empty
    assert sh.conformidades_pendientes(df, "Colon", "").empty
