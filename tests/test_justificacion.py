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
    monkeypatch.setattr(sh, "get_caja_emergencia", lambda local: 0.0)  # este local no maneja caja de emergencia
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


def test_el_servidor_solo_se_salta_la_regla_si_se_le_dice_explicitamente(monkeypatch):
    ws, _ = _preparar(monkeypatch, [_apertura()])
    sh.guardar_registro(_cierre(), exigir_justificacion=False)
    assert _como_dict(ws)["dif_al_cerrar"] == -20.0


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


# ---------------------------------------------------------------------
# Al ABRIR: la "recepcion" de la caja
# ---------------------------------------------------------------------
from cuadre import (  # noqa: E402
    RESOLUCION_MOVIMIENTO_ENTREGA,
    RESOLUCION_RECIBI_ASI,
    RESOLUCIONES_ENTREGA,
    calcular_saltos,
    items_ticket,
    linea_de_tiempo,
    pista_diferencia,
    texto_ventana,
    validar_recepcion,
)


def _cierre_previo(total="3500", hora="21:10", local="Colon"):
    return {"local": local, "fecha": "2026-11-30", "turno": "Tarde", "tipo": "Cierre", "nombre": "Pedro", "total": total,
            "timestamp": f"2026-11-30T{hora}:00"}


def _abrir(total=3480.0, **extra):
    return {"id": "a9", "timestamp": "2026-12-01T08:07:00", "fecha": "2026-12-01", "local": "Colon", "turno": "Mañana",
            "tipo": "Apertura", "nombre": "Ana", "total": total, **extra}


def test_validar_recepcion_pide_recuento_resolucion_explicacion_nombre_y_foto():
    assert validar_recepcion(0.5, False, "", "", False) == []                         # coincide: no se pide nada
    assert len(validar_recepcion(-20, False, "", "", False)) == 4                    # recuento + que encontro + explicacion + foto
    ok = "faltaban dos billetes de 50 en la caja"
    assert validar_recepcion(-20, True, RESOLUCION_RECIBI_ASI, ok, True) == []
    assert validar_recepcion(+30, True, RESOLUCION_RECIBI_ASI, ok, True) == []        # tambien si SOBRA
    assert any("foto" in e for e in validar_recepcion(-20, True, RESOLUCION_RECIBI_ASI, ok, False))
    assert any("qué encontraste" in e for e in validar_recepcion(-20, True, "No sé", ok, True))
    assert any("autorizó" in e for e in validar_recepcion(-200, True, RESOLUCION_MOVIMIENTO_ENTREGA, ok, True))
    assert validar_recepcion(-200, True, RESOLUCION_MOVIMIENTO_ENTREGA, ok, True, "Josué") == []
    assert validar_recepcion(-200, True, RESOLUCION_MOVIMIENTO_ENTREGA, ok + " (autorizó: Josué)", True) == []
    assert RESOLUCIONES_ENTREGA == [RESOLUCION_RECIBI_ASI, RESOLUCION_MOVIMIENTO_ENTREGA]


def test_una_apertura_que_no_coincide_con_el_ultimo_cierre_no_se_guarda_sin_justificar(monkeypatch):
    ws, avisos = _preparar(monkeypatch, [_cierre_previo()])
    with pytest.raises(sh.JustificacionRequerida) as error:
        sh.guardar_registro(_abrir())
    assert "recontaste" in str(error.value) and "foto" in str(error.value)
    assert ws.filas == [] and avisos == []
    # sin la foto del efectivo contado tampoco
    with pytest.raises(sh.JustificacionRequerida) as error:
        sh.guardar_registro(_abrir(causa_diferencia=RESOLUCION_RECIBI_ASI, recontado="Sí",
                                   detalle_diferencia="faltaban dos billetes de 50"))
    assert "foto" in str(error.value) and ws.filas == []


def test_una_apertura_justificada_se_guarda_con_la_diferencia_y_la_foto_faltando_o_sobrando(monkeypatch):
    for total, esperado in ((3480.0, -20.0), (3530.0, 30.0)):
        ws, avisos = _preparar(monkeypatch, [_cierre_previo()])
        sh.guardar_registro(_abrir(total=total, causa_diferencia=RESOLUCION_RECIBI_ASI, recontado="Sí",
                                   detalle_diferencia="la caja estaba así al abrir", foto_efectivo_contado="https://drive/foto1"))
        fila = _como_dict(ws)
        assert fila["dif_al_abrir"] == esperado and fila["causa_diferencia"] == RESOLUCION_RECIBI_ASI
        assert fila["foto_efectivo_contado"] == "https://drive/foto1" and fila["recontado"] == "Sí"
        assert fila["dif_al_cerrar"] == "" and len(avisos) == 1


def test_una_apertura_que_coincide_no_pide_nada_y_no_guarda_causas_ni_fotos_sueltas(monkeypatch):
    ws, _ = _preparar(monkeypatch, [_cierre_previo()])
    sh.guardar_registro(_abrir(total=3500.4, causa_diferencia=RESOLUCION_RECIBI_ASI, detalle_diferencia="viejo", recontado="Sí",
                               foto_efectivo_contado="https://drive/vieja"))
    fila = _como_dict(ws)
    assert fila["dif_al_abrir"] == 0.4 and fila["causa_diferencia"] == "" and fila["foto_efectivo_contado"] == ""


def test_la_primera_apertura_de_un_local_y_la_de_otro_local_no_se_comparan(monkeypatch):
    ws, _ = _preparar(monkeypatch, [])
    sh.guardar_registro(_abrir())                               # primera Apertura del local: no hay con que comparar
    assert _como_dict(ws)["dif_al_abrir"] == ""
    ws2, _ = _preparar(monkeypatch, [_cierre_previo(local="Zol A")])
    sh.guardar_registro(_abrir())                               # el Cierre es de OTRO local
    assert _como_dict(ws2)["dif_al_abrir"] == ""


def test_el_total_de_una_fila_se_calcula_igual_que_en_el_dashboard_aunque_el_total_guardado_este_viejo(monkeypatch):
    fila = {"billetes_100": "3000", "monedas_5": "0", "tarjeta": "500", "total": "9999"}
    assert sh._total_crudo(fila) == 3500.0                      # desglose + tarjeta, no el total viejo
    assert sh._total_crudo({"efectivo": "3000", "tarjeta": "500"}) == 3500.0
    assert sh._total_crudo({"total": "3,500.50"}) == 3500.5     # sin desglose: el total guardado
    assert sh._total_crudo({}) is None
    # y se usa al guardar: la apertura cuenta 3000+500 = 3500 y el Cierre previo (total viejo 9999) tambien vale 3500
    ws, _ = _preparar(monkeypatch, [{**_cierre_previo("9999"), "billetes_100": "3000", "tarjeta": "500"}])
    sh.guardar_registro({**_abrir(), "billetes_100": 3000.0, "tarjeta": 500.0, "total": 3500.0})
    assert _como_dict(ws)["dif_al_abrir"] == 0.0


def test_pista_de_donde_esta_la_diferencia():
    antes = {"billetes_100": 3000.0, "billetes_50": 200.0, "tarjeta": 500.0, "total": 3700.0}
    assert "billetes de S/ 50" in pista_diferencia(antes, {**antes, "billetes_50": 150.0, "total": 3650.0})   # todo en una denominacion
    assert "la tarjeta" in pista_diferencia(antes, {**antes, "tarjeta": 440.0, "total": 3640.0})
    # varios cambios y NINGUNO explica la diferencia total (-100 y +50 = -50): no se inventa una pista
    despues = {"billetes_100": 2900.0, "billetes_50": 250.0, "tarjeta": 500.0, "total": 3650.0}
    assert pista_diferencia(antes, despues) == ""
    # varios cambios, pero uno coincide exactamente con la diferencia total (los otros se compensan entre si)
    despues2 = {"billetes_100": 3000.0, "billetes_50": 150.0, "monedas_5": 5.0, "monedas_2": -5.0, "tarjeta": 500.0, "total": 3650.0}
    assert "coincide con el cambio en billetes de S/ 50" in pista_diferencia(antes, despues2)
    assert pista_diferencia(antes, {**antes, "billetes_50": 199.0, "total": 3699.0}) == ""                    # S/ 1: redondeo, sin pista
    assert pista_diferencia(None, antes) == "" and pista_diferencia(antes, None) == ""


def test_la_ventana_para_la_camara_dice_desde_cuando_hasta_cuando():
    t = texto_ventana(pd.Timestamp("2026-11-30 21:10"), pd.Timestamp("2026-12-01 08:07"), "cerrado", "abierto")
    assert t == "cerrado 30/11 21:10 → abierto 01/12 08:07 (10 h 57 min)"
    assert texto_ventana(None, pd.Timestamp("2026-12-01 08:07"), "a", "b") == ""


def _registros_entrega():
    def r(id_, tipo, fecha, turno, hora, total, billetes_100, nombre, **extra):
        base = {"id": id_, "local": "Colon", "fecha": fecha, "turno": turno, "tipo": tipo, "nombre": nombre,
                "timestamp": pd.Timestamp(f"{fecha} {hora}"), "efectivo": total, "tarjeta": 0.0, "total": total,
                "billetes_100": billetes_100, "billetes_50": 0.0, "num_operaciones": 30.0 if tipo == "Cierre" else float("nan"),
                "observaciones": "Sin novedad", "motivo_cierre_otro_nombre": "", "causa_diferencia": "", "detalle_diferencia": ""}
        base.update(extra)
        return base

    return pd.DataFrame([
        r("a0", "Apertura", dt.date(2026, 11, 30), "Tarde", "14:30", 3500.0, 3500.0, "Pedro"),
        r("c0", "Cierre", dt.date(2026, 11, 30), "Tarde", "21:10", 3500.0, 3500.0, "Pedro"),
        r("a1", "Apertura", dt.date(2026, 12, 1), "Mañana", "08:07", 3400.0, 3400.0, "Ana",
          causa_diferencia=RESOLUCION_RECIBI_ASI, detalle_diferencia="faltaba un billete de 100 en la caja"),
    ])


def test_lo_que_dijo_quien_abrio_llega_a_la_linea_de_tiempo_a_la_liquidacion_y_a_la_alerta_con_ventana_y_pista():
    df = _registros_entrega()
    saltos = calcular_saltos(df)
    assert saltos.iloc[0]["recepcion"] == f"Recepción: {RESOLUCION_RECIBI_ASI} — faltaba un billete de 100 en la caja"
    linea = linea_de_tiempo(pd.DataFrame(), saltos, {saltos.iloc[0]["id_cierre"]: "🔴 Diferencia"})
    assert "Recepción:" in linea.iloc[0]["observaciones"]
    assert "Recepción:" in items_ticket(pd.DataFrame(), saltos).iloc[0]["observaciones"]
    alerta = alertas_de_registro(df, "a1", umbral=6)[0]
    assert alerta["ventana"] == "cerrado 30/11 21:10 → abierto 01/12 08:07 (10 h 57 min)"
    assert "billetes de S/ 100" in alerta["pista"]
    texto = texto_alerta_diferencia(alerta).split("\n")
    assert any(l.startswith("⏱ Para revisar la cámara: cerrado 30/11 21:10") for l in texto)
    assert any(l.startswith("💡 Todo el cambio está en billetes de S/ 100") for l in texto)
    assert any(l.startswith("📝 Recepción:") for l in texto)
