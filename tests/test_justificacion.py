"""
Justificacion OBLIGATORIA de una diferencia al cerrar: la regla, lo que se guarda y que no se pueda saltar.
No necesitan credenciales ni conexion.
"""

import datetime as dt

import pandas as pd
import pytest

import sheets_utils as sh
from cuadre import (
    CAUSA_MOVIMIENTO,
    CAUSAS_DIFERENCIA,
    alertas_de_registro,
    calcular_cortes,
    requiere_justificacion,
    texto_alerta_diferencia,
    texto_detalle_justificacion,
    validar_justificacion,
)


def test_solo_se_exige_justificar_una_diferencia_roja():
    assert not requiere_justificacion(0) and not requiere_justificacion(1.0) and not requiere_justificacion(-1.0)  # redondeos normales
    assert requiere_justificacion(1.01) and requiere_justificacion(-20) and requiere_justificacion(-1.5)
    assert not requiere_justificacion(None) and not requiere_justificacion("x") and not requiere_justificacion(float("nan"))


def test_validar_pide_recuento_causa_explicacion_y_quien_autorizo():
    ok = "me equivoqué al contar las monedas"
    assert validar_justificacion(0.5, False, "", "") == []                       # cuadra: no se pide nada
    assert len(validar_justificacion(-20, False, "", "")) == 3                    # recuento + causa + explicacion
    assert validar_justificacion(-20, True, "Error de conteo o de registro", ok) == []
    assert any("recontaste" in e for e in validar_justificacion(-20, False, "Error de conteo o de registro", ok))
    assert any("causa" in e for e in validar_justificacion(-20, True, "porque sí", ok))                # una causa inventada no vale
    assert any("Explica" in e for e in validar_justificacion(-20, True, "Error de conteo o de registro", "ok"))  # una palabra no es explicacion
    # un retiro o ingreso exige el nombre de quien lo autorizo
    assert any("autorizó" in e for e in validar_justificacion(-200, True, CAUSA_MOVIMIENTO, "retiro para el banco", ""))
    assert validar_justificacion(-200, True, CAUSA_MOVIMIENTO, "retiro para el banco", "Josué") == []
    # al guardar se valida lo ya armado: el nombre viene dentro del detalle
    assert validar_justificacion(-200, True, CAUSA_MOVIMIENTO, "retiro para el banco (autorizó: Josué)") == []
    assert any("autorizó" in e for e in validar_justificacion(-200, True, CAUSA_MOVIMIENTO, "retiro para el banco"))
    assert any("autorizó" in e for e in validar_justificacion(-200, True, CAUSA_MOVIMIENTO, "retiro para el banco (autorizó: )"))
    # "No sé qué pasó" es una causa valida, pero igual hay que escribir algo
    assert "No sé qué pasó" in CAUSAS_DIFERENCIA
    assert validar_justificacion(-20, True, "No sé qué pasó", "recontamos dos veces y no aparece") == []


def test_el_detalle_queda_en_una_linea_y_sin_el_separador_de_observaciones():
    assert texto_detalle_justificacion("retiro | para\nel banco", "Ana") == "retiro / para el banco (autorizó: Ana)"
    assert texto_detalle_justificacion("billete falso", "") == "billete falso"
    assert texto_detalle_justificacion(None, None) == ""


def _filas_con_causa():
    def r(id_, tipo, hora, total, **extra):
        base = {
            "id": id_, "local": "Colon", "fecha": dt.date(2026, 12, 1), "turno": "Mañana", "tipo": tipo, "nombre": "Ana",
            "timestamp": pd.Timestamp(f"2026-12-01 {hora}"), "efectivo": total, "tarjeta": 0.0, "total": total,
            "num_operaciones": 40.0 if tipo == "Cierre" else float("nan"), "observaciones": "Sin novedad",
            "motivo_cierre_otro_nombre": "", "causa_diferencia": "", "detalle_diferencia": "",
        }
        base.update(extra)
        return base

    return pd.DataFrame([
        r("a1", "Apertura", "08:00", 3500.0),
        r("c1", "Cierre", "14:00", 3300.0, causa_diferencia=CAUSA_MOVIMIENTO,
          detalle_diferencia="retiro para el banco (autorizó: Josué)"),
    ])


def test_la_causa_del_cajero_aparece_en_las_observaciones_del_corte_y_en_la_alerta_de_telegram():
    df = _filas_con_causa()
    corte = calcular_cortes(df, ["local", "fecha", "turno"]).iloc[0]
    assert "Cierre: Sin novedad" in corte["observaciones"]
    assert f"Causa: {CAUSA_MOVIMIENTO} — retiro para el banco (autorizó: Josué)" in corte["observaciones"]
    alerta = alertas_de_registro(df, "c1", umbral=6)[0]
    texto = texto_alerta_diferencia(alerta)
    assert f"📝 Causa: {CAUSA_MOVIMIENTO} — retiro para el banco (autorizó: Josué)" in texto.split("\n")
    # sin causa (datos viejos o corte que cuadra) no aparece nada raro
    sin = _filas_con_causa().assign(causa_diferencia="", detalle_diferencia="")
    assert "Causa:" not in calcular_cortes(sin, ["local", "fecha", "turno"]).iloc[0]["observaciones"]
    # y los datos viejos, sin esas columnas, siguen funcionando
    viejo = _filas_con_causa().drop(columns=["causa_diferencia", "detalle_diferencia"])
    assert "Causa:" not in calcular_cortes(viejo, ["local", "fecha", "turno"]).iloc[0]["observaciones"]


# ---------------------------------------------------------------------
# Guardar: el servidor valida con la lectura fresca (no se puede saltar la pantalla)
# ---------------------------------------------------------------------
class _Hoja:
    def __init__(self):
        self.filas = []

    def append_row(self, fila, *a, **k):
        self.filas.append(fila)


class _Recuerdo:
    def clear(self):
        pass


def _apertura(total="3500", hora="08:00", tipo="Apertura"):
    return {"local": "Colon", "fecha": "2026-12-01", "turno": "Mañana", "tipo": tipo, "nombre": "Ana",
            "total": total, "timestamp": f"2026-12-01T{hora}:00"}


def _preparar(monkeypatch, filas):
    ws, avisos = _Hoja(), []
    monkeypatch.setattr(sh, "_leer_registros_crudos", lambda: filas)
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda *a, **k: ws)
    monkeypatch.setattr(sh, "nombre_oficial", lambda n, l: n)
    monkeypatch.setattr(sh, "get_registros_df", _Recuerdo())
    monkeypatch.setattr(sh, "estado_turno_cache", _Recuerdo())
    monkeypatch.setattr(sh, "_avisar_diferencia", lambda todas, nueva: avisos.append(nueva))
    return ws, avisos


def _cierre(total=3480.0, **extra):
    return {"id": "c1", "timestamp": "2026-12-01T14:00:00", "fecha": "2026-12-01", "local": "Colon", "turno": "Mañana",
            "tipo": "Cierre", "nombre": "Ana", "total": total, **extra}


def _como_dict(ws):
    return dict(zip(sh.COLUMNAS_REGISTROS, ws.filas[0]))


def test_un_cierre_que_no_cuadra_no_se_guarda_sin_justificar(monkeypatch):
    ws, avisos = _preparar(monkeypatch, [_apertura()])
    with pytest.raises(sh.JustificacionRequerida) as error:
        sh.guardar_registro(_cierre())
    assert "recontaste" in str(error.value) and "causa" in str(error.value)
    assert ws.filas == [] and avisos == []  # no se escribio nada ni se aviso
    # justificada a medias tampoco
    with pytest.raises(sh.JustificacionRequerida):
        sh.guardar_registro(_cierre(causa_diferencia="Error de conteo o de registro", detalle_diferencia="x", recontado="Sí"))
    assert ws.filas == []


def test_un_cierre_justificado_se_guarda_con_la_causa_y_la_diferencia_que_vio_al_cerrar(monkeypatch):
    ws, avisos = _preparar(monkeypatch, [_apertura()])
    sh.guardar_registro(_cierre(causa_diferencia=CAUSA_MOVIMIENTO, recontado="Sí",
                                detalle_diferencia="retiro para el banco (autorizó: Josué)"))
    fila = _como_dict(ws)
    assert fila["causa_diferencia"] == CAUSA_MOVIMIENTO and fila["recontado"] == "Sí" and fila["dif_al_cerrar"] == -20.0
    assert "Josué" in fila["detalle_diferencia"]
    assert len(avisos) == 1 and avisos[0]["causa_diferencia"] == CAUSA_MOVIMIENTO  # la alerta de Telegram la ve


def test_un_cierre_que_cuadra_no_pide_nada_y_no_guarda_causas_sueltas(monkeypatch):
    ws, _ = _preparar(monkeypatch, [_apertura()])
    sh.guardar_registro(_cierre(total=3500.5, causa_diferencia="Billete falso o dañado", detalle_diferencia="de un intento anterior", recontado="Sí"))
    fila = _como_dict(ws)
    assert fila["dif_al_cerrar"] == 0.5 and fila["causa_diferencia"] == "" and fila["detalle_diferencia"] == "" and fila["recontado"] == ""


def test_cada_corte_se_mide_contra_su_propia_apertura_la_ultima(monkeypatch):
    # corte 1: abrio con 3500 y cerro con 3500; corte 2: abrio con 2000 (retiro entre cortes) y cierra con 2000
    filas = [_apertura("3500", "08:00"), _apertura("3500", "12:00", "Cierre"), _apertura("2000", "12:30")]
    ws, _ = _preparar(monkeypatch, filas)
    sh.guardar_registro(_cierre(total=2000.0))
    assert _como_dict(ws)["dif_al_cerrar"] == 0.0


def test_el_servidor_solo_se_salta_la_regla_si_se_le_dice_explicitamente_y_la_apertura_no_se_toca(monkeypatch):
    ws, _ = _preparar(monkeypatch, [_apertura()])
    sh.guardar_registro(_cierre(), exigir_justificacion=False)
    assert _como_dict(ws)["dif_al_cerrar"] == -20.0
    ws2, _ = _preparar(monkeypatch, [_apertura("3500", "08:00"), _apertura("3500", "12:00", "Cierre")])
    sh.guardar_registro({"id": "a2", "timestamp": "2026-12-01T12:30:00", "fecha": "2026-12-01", "local": "Colon", "turno": "Mañana",
                         "tipo": "Apertura", "nombre": "Ana", "total": 2000.0})
    assert _como_dict(ws2)["dif_al_cerrar"] == ""  # a una Apertura no se le pide justificar nada


def test_cerrar_sin_apertura_sigue_dando_el_error_de_secuencia(monkeypatch):
    _preparar(monkeypatch, [])
    with pytest.raises(sh.SecuenciaInvalida):
        sh.guardar_registro(_cierre())


def test_la_apertura_que_se_esta_cerrando_se_encuentra_en_el_dataframe_ya_leido():
    df = _filas_con_causa()
    fila = sh.apertura_abierta_df(df[df["tipo"] == "Apertura"], "Colon", dt.date(2026, 12, 1), "Mañana")
    assert float(fila["total"]) == 3500.0
    assert sh.apertura_abierta_df(df, "Colon", dt.date(2026, 12, 1), "Mañana") is None      # el ultimo es un Cierre: nada abierto
    assert sh.apertura_abierta_df(df, "Colon", dt.date(2026, 12, 1), "Tarde") is None
    assert sh.apertura_abierta_df(pd.DataFrame(), "Colon", dt.date(2026, 12, 1), "Mañana") is None
