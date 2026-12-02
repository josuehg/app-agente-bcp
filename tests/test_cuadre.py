"""
Pruebas de cuadre.py (modelo de cortes Apertura -> Cierre).

Como cuadre.py no importa streamlit ni gspread, esto corre sin
credenciales ni conexion:

    pip install -r requirements.txt -r requirements-dev.txt
    pytest
"""

import pandas as pd
import pytest

from cuadre import (
    linea_de_tiempo,
    sugerir_oficial,
    politica_sucursal,
    estado_visible,
    estado_parcial,
    nota_vigente,
    con_estado_nota,
    estado_nota,
    a_descontar,
    margen_error,
    mapa_alias,
    resolver_nombre,
    creditos_repuso,
    items_ticket,
    totales_ticket,
    ESTADO_ABIERTO,
    ESTADO_CIERRE_SUELTO,
    ESTADO_CUADRADO,
    ESTADO_GRANDE,
    ESTADO_NOMBRE_DISTINTO,
    ESTADO_SALTO_COINCIDE,
    ESTADO_SALTO_DIFERENCIA,
    ESTADO_SECUENCIA,
    acumulado_por_persona,
    acumulado_saltos_por_persona,
    calcular_cortes,
    calcular_saltos,
    resumen_turnos,
)

INDICE = ["local", "fecha", "turno"]


class _Reloj:
    """Genera timestamps crecientes para que el orden de los registros
    sea el orden en que se llama a r()."""

    def __init__(self):
        self.minuto = 0

    def __call__(self, tipo, total, nombre, motivo=""):
        self.minuto += 7
        return {
            "local": "Fau",
            "fecha": "2026-09-06",
            "turno": "Mañana",
            "tipo": tipo,
            "total": total,
            "nombre": nombre,
            "timestamp": f"2026-09-06T08:{self.minuto:02d}:00",
            "motivo_cierre_otro_nombre": motivo,
        }


@pytest.fixture
def r():
    return _Reloj()


def _cortes(registros):
    return calcular_cortes(pd.DataFrame(registros), INDICE)


# --- Un solo corte -------------------------------------------------------

def test_corte_cuadrado(r):
    t = _cortes([r("Apertura", 5000.00, "Ana"), r("Cierre", 5000.50, "Ana")])
    assert len(t) == 1
    assert t.iloc[0]["estado"] == ESTADO_CUADRADO
    assert t.iloc[0]["diferencia"] == pytest.approx(0.50)
    assert t.iloc[0]["diferencia_fmt"] == "+0.50"
    assert t.iloc[0]["nombre"] == "Ana"


def test_corte_diferencia_grande(r):
    t = _cortes([r("Apertura", 5000.00, "Ana"), r("Cierre", 4000.00, "Ana")])
    assert t.iloc[0]["estado"] == ESTADO_GRANDE


def test_corte_umbral_binario_sin_estado_intermedio(r):
    # Semaforo binario: hasta S/1 de diferencia cuadra (redondeos), mas de
    # S/1 ya es "Diferencia" -- no hay un tercer estado intermedio.
    t_borde = _cortes([r("Apertura", 5000.00, "Ana"), r("Cierre", 5001.00, "Ana")])
    assert t_borde.iloc[0]["estado"] == ESTADO_CUADRADO

    t_pasado = _cortes([r("Apertura", 5000.00, "Ana"), r("Cierre", 4970.00, "Ana")])
    assert t_pasado.iloc[0]["estado"] == ESTADO_GRANDE


# --- Cierres parciales (varios cortes) --------------------------------

def test_dos_cortes_retiro_entre_medio_no_es_descuadre(r):
    # Corte 1: 5000 -> 5000 (cuadra). Entre medio se retiran S/2000 a
    # proposito (la 2da Apertura arranca en 3000). Corte 2: 3000 -> 3000.
    t = _cortes([
        r("Apertura", 5000.00, "Ana"),
        r("Cierre", 5000.00, "Ana"),
        r("Apertura", 3000.00, "Ana"),
        r("Cierre", 3000.00, "Ana"),
    ])
    assert list(t["corte"]) == [1, 2]
    assert all(t["estado"] == ESTADO_CUADRADO)
    resumen = resumen_turnos(t, INDICE)
    assert len(resumen) == 1
    assert resumen.iloc[0]["n_cortes"] == 2
    assert resumen.iloc[0]["nombres"] == "Ana"  # misma persona los 2 cortes, sin repetir
    assert resumen.iloc[0]["diferencia"] == pytest.approx(0.0)  # el retiro no cuenta
    assert resumen.iloc[0]["estado"] == ESTADO_CUADRADO


def test_suma_de_cortes_en_resumen(r):
    t = _cortes([
        r("Apertura", 5000.00, "Ana"),
        r("Cierre", 4997.00, "Ana"),   # -3
        r("Apertura", 4997.00, "Ana"),
        r("Cierre", 4990.00, "Ana"),   # -7
    ])
    resumen = resumen_turnos(t, INDICE)
    assert resumen.iloc[0]["diferencia"] == pytest.approx(-10.0)
    assert resumen.iloc[0]["diferencia_fmt"] == "-10.00"


# --- Secuencia rota ---------------------------------------------------

def test_dos_aperturas_seguidas(r):
    t = _cortes([
        r("Apertura", 5000.00, "Ana"),
        r("Apertura", 5100.00, "Beto"),
        r("Cierre", 5100.00, "Beto"),
    ])
    # La 1ra Apertura queda como corte abierto; la 2da si cierra.
    assert list(t["estado"]) == [ESTADO_ABIERTO, ESTADO_CUADRADO]
    assert resumen_turnos(t, INDICE).iloc[0]["estado"] == ESTADO_SECUENCIA


def test_cierre_sin_apertura(r):
    t = _cortes([r("Cierre", 4000.00, "Ana")])
    assert t.iloc[0]["estado"] == ESTADO_CIERRE_SUELTO
    assert resumen_turnos(t, INDICE).iloc[0]["estado"] == ESTADO_SECUENCIA


def test_turno_sin_cerrar(r):
    t = _cortes([r("Apertura", 5000.00, "Ana")])
    assert t.iloc[0]["estado"] == ESTADO_ABIERTO


# --- Nombre distinto en el Cierre -----------------------------------

def test_cierre_con_otro_nombre_se_marca_y_se_atribuye_a_apertura(r):
    t = _cortes([
        r("Apertura", 5000.00, "Ana"),
        r("Cierre", 4995.00, "Beto", motivo="Ana se retiró"),
    ])
    fila = t.iloc[0]
    assert fila["estado"] == ESTADO_NOMBRE_DISTINTO
    assert fila["nombre"] == "Ana"          # atribucion a quien abrio
    assert fila["nombre_cierre"] == "Beto"
    assert fila["motivo"] == "Ana se retiró"
    assert fila["diferencia"] == pytest.approx(-5.0)  # la diferencia igual cuenta
    # y en el acumulado por persona, el descuadre es de Ana, no de Beto
    acum = acumulado_por_persona(t).set_index("nombre")
    assert "Ana" in acum.index
    assert "Beto" not in acum.index
    assert acum.loc["Ana", "diferencia"] == pytest.approx(-5.0)


# --- Acumulado por persona ------------------------------------------

def test_acumulado_por_persona_suma_y_ordena(r):
    df = pd.DataFrame([
        r("Apertura", 5000.00, "Ana"), r("Cierre", 4996.00, "Ana"),   # Ana -4
        r("Apertura", 4996.00, "Ana"), r("Cierre", 4993.00, "Ana"),   # Ana -3
        r("Apertura", 4993.00, "Beto"), r("Cierre", 4994.00, "Beto"), # Beto +1
    ])
    acum = acumulado_por_persona(calcular_cortes(df, INDICE)).set_index("nombre")
    assert acum.loc["Ana", "n_cortes"] == 2
    assert acum.loc["Ana", "diferencia"] == pytest.approx(-7.0)
    assert acum.loc["Beto", "diferencia"] == pytest.approx(1.0)
    # Ana tiene mas descuadre absoluto -> va primero
    assert list(acumulado_por_persona(calcular_cortes(df, INDICE))["nombre"]) == ["Ana", "Beto"]


# --- Varios locales no se mezclan ---------------------------------

def test_locales_distintos_no_se_mezclan():
    df = pd.DataFrame([
        {"local": "Fau", "fecha": "2026-09-06", "turno": "Mañana", "tipo": "Apertura",
         "total": 5000, "nombre": "Ana", "timestamp": "2026-09-06T08:00:00"},
        {"local": "Fau", "fecha": "2026-09-06", "turno": "Mañana", "tipo": "Cierre",
         "total": 5000, "nombre": "Ana", "timestamp": "2026-09-06T13:00:00"},
        {"local": "Zol", "fecha": "2026-09-06", "turno": "Mañana", "tipo": "Apertura",
         "total": 3000, "nombre": "Beto", "timestamp": "2026-09-06T08:00:00"},
        {"local": "Zol", "fecha": "2026-09-06", "turno": "Mañana", "tipo": "Cierre",
         "total": 2000, "nombre": "Beto", "timestamp": "2026-09-06T13:00:00"},
    ])
    resumen = resumen_turnos(calcular_cortes(df, INDICE), INDICE).set_index("local")
    assert resumen.loc["Fau", "estado"] == ESTADO_CUADRADO
    assert resumen.loc["Zol", "estado"] == ESTADO_GRANDE


# --- Vacio ---------------------------------------------------------

def test_df_vacio():
    t = calcular_cortes(pd.DataFrame(), INDICE)
    assert t.empty
    assert "estado" in t.columns
    assert resumen_turnos(t, INDICE).empty
    assert acumulado_por_persona(t).empty


# --- calcular_saltos: continuidad Cierre -> siguiente Apertura --------
# (a diferencia de calcular_cortes, que mide cada corte contra su propia
# Apertura y a proposito ignora lo que pasa ENTRE cortes, calcular_saltos
# mide justo ese "entre medio": cualquier salto Cierre -> Apertura, sea
# dentro del mismo turno, entre turnos del mismo dia, o entre dias.)

def _reg(local, fecha, turno, tipo, total, nombre, ts):
    return {
        "local": local, "fecha": fecha, "turno": turno, "tipo": tipo,
        "total": total, "nombre": nombre, "timestamp": ts,
    }


def test_salto_mismo_turno_coincide():
    df = pd.DataFrame([
        _reg("Fau", "2026-09-06", "Mañana", "Apertura", 5000, "Ana", "2026-09-06T08:00:00"),
        _reg("Fau", "2026-09-06", "Mañana", "Cierre", 5000, "Ana", "2026-09-06T12:00:00"),
        _reg("Fau", "2026-09-06", "Mañana", "Apertura", 5000, "Ana", "2026-09-06T12:05:00"),
        _reg("Fau", "2026-09-06", "Mañana", "Cierre", 5000, "Ana", "2026-09-06T15:00:00"),
    ])
    saltos = calcular_saltos(df)
    assert len(saltos) == 1
    assert saltos.iloc[0]["tipo_salto"] == "Mismo turno"
    assert saltos.iloc[0]["estado"] == ESTADO_SALTO_COINCIDE
    assert saltos.iloc[0]["diferencia"] == pytest.approx(0.0)


def test_salto_entre_turnos_mismo_dia_con_diferencia():
    df = pd.DataFrame([
        _reg("Fau", "2026-09-06", "Mañana", "Apertura", 5000, "Ana", "2026-09-06T08:00:00"),
        _reg("Fau", "2026-09-06", "Mañana", "Cierre", 5000, "Ana", "2026-09-06T13:00:00"),
        _reg("Fau", "2026-09-06", "Tarde", "Apertura", 4700, "Beto", "2026-09-06T14:00:00"),
        _reg("Fau", "2026-09-06", "Tarde", "Cierre", 4700, "Beto", "2026-09-06T20:00:00"),
    ])
    saltos = calcular_saltos(df)
    assert len(saltos) == 1
    fila = saltos.iloc[0]
    assert fila["tipo_salto"] == "Entre turnos"
    assert fila["diferencia"] == pytest.approx(-300.0)
    assert fila["estado"] == ESTADO_SALTO_DIFERENCIA
    # Sin columna "id" en los registros de prueba -> queda vacio, no falla.
    assert fila["id_cierre"] == ""


def test_salto_entre_dias():
    df = pd.DataFrame([
        _reg("Fau", "2026-09-06", "Tarde", "Apertura", 5000, "Ana", "2026-09-06T14:00:00"),
        _reg("Fau", "2026-09-06", "Tarde", "Cierre", 5000, "Ana", "2026-09-06T20:00:00"),
        _reg("Fau", "2026-09-07", "Mañana", "Apertura", 5000, "Beto", "2026-09-07T08:00:00"),
        _reg("Fau", "2026-09-07", "Mañana", "Cierre", 5000, "Beto", "2026-09-07T13:00:00"),
    ])
    saltos = calcular_saltos(df)
    assert len(saltos) == 1
    assert saltos.iloc[0]["tipo_salto"] == "Entre días"
    assert saltos.iloc[0]["estado"] == ESTADO_SALTO_COINCIDE


def test_saltos_no_se_mezclan_entre_locales():
    df = pd.DataFrame([
        _reg("Fau", "2026-09-06", "Mañana", "Cierre", 5000, "Ana", "2026-09-06T13:00:00"),
        _reg("Zol", "2026-09-06", "Mañana", "Apertura", 3000, "Beto", "2026-09-06T08:05:00"),
    ])
    # Un Cierre de "Fau" no debe emparejarse con una Apertura de "Zol".
    assert calcular_saltos(df).empty


def test_saltos_df_vacio():
    saltos = calcular_saltos(pd.DataFrame())
    assert saltos.empty
    assert "estado" in saltos.columns


# --- acumulado_saltos_por_persona: se atribuye a quien CIERRA ---------

def test_acumulado_saltos_se_atribuye_a_quien_cierra():
    df = pd.DataFrame([
        _reg("Fau", "2026-09-06", "Mañana", "Apertura", 5000, "Ana", "2026-09-06T08:00:00"),
        _reg("Fau", "2026-09-06", "Mañana", "Cierre", 5000, "Ana", "2026-09-06T13:00:00"),
        _reg("Fau", "2026-09-06", "Tarde", "Apertura", 4970, "Beto", "2026-09-06T14:00:00"),
        _reg("Fau", "2026-09-06", "Tarde", "Cierre", 4970, "Beto", "2026-09-06T20:00:00"),
        _reg("Fau", "2026-09-07", "Mañana", "Apertura", 4960, "Ana", "2026-09-07T08:00:00"),
        _reg("Fau", "2026-09-07", "Mañana", "Cierre", 4960, "Ana", "2026-09-07T13:00:00"),
    ])
    saltos = calcular_saltos(df)
    acum = acumulado_saltos_por_persona(saltos).set_index("nombre")
    # Salto 1 (Ana cierra Mañana -> Beto abre Tarde): -30, se le atribuye a Ana.
    # Salto 2 (Beto cierra Tarde -> Ana abre Mañana siguiente): -10, se le atribuye a Beto.
    assert acum.loc["Ana", "diferencia_saltos"] == pytest.approx(-30.0)
    assert acum.loc["Beto", "diferencia_saltos"] == pytest.approx(-10.0)
    assert acum.loc["Ana", "n_saltos"] == 1
    assert acum.loc["Beto", "n_saltos"] == 1


def test_acumulado_saltos_vacio():
    assert acumulado_saltos_por_persona(pd.DataFrame()).empty


def test_ticket_ignora_redondeo_y_separa_cortes_de_entregas():
    cortes = pd.DataFrame(
        [
            {"nombre": "Ana", "fecha": "2026-09-10", "local": "L1", "turno": "Mañana", "corte": 1,
             "hora_apertura": "08:00", "hora_cierre": "14:00", "diferencia": -20.0, "observaciones": "x"},
            {"nombre": "Ana", "fecha": "2026-09-11", "local": "L1", "turno": "Mañana", "corte": 1,
             "hora_apertura": "08:00", "hora_cierre": "14:00", "diferencia": -0.5, "observaciones": ""},
        ]
    )
    saltos = pd.DataFrame(
        [
            {"nombre_cierre": "Ana", "fecha_cierre": "2026-09-10", "local": "L1", "tipo_salto": "Entre días",
             "turno_cierre": "Tarde", "hora_cierre": "20:00", "fecha_apertura": "2026-09-11",
             "hora_apertura": "07:50", "nombre_apertura": "Beto", "diferencia": 5.0},
        ]
    )
    items = items_ticket(cortes, saltos)
    assert list(items["tipo"]) == ["Corte", "Entrega de caja"]
    assert totales_ticket(items) == {"faltantes": 20.0, "sobrantes": 5.0, "neto": -15.0, "a_revisar": 20.0}
    assert totales_ticket(items, compensar=True)["a_revisar"] == 15.0
    assert len(items_ticket(cortes, saltos, incluir_entregas=False)) == 1


def test_ticket_vacio():
    items = items_ticket(None, None)
    assert items.empty
    assert totales_ticket(items)["a_revisar"] == 0.0


def test_creditos_repuso_solo_ingresos_con_repuso_en_rango():
    from datetime import date

    aj = pd.DataFrame(
        [
            {"local": "L1", "fecha": date(2026, 9, 30), "monto": 10.0, "motivo": "repuso", "repuso": "María"},
            {"local": "L1", "fecha": date(2026, 9, 30), "monto": -10.0, "motivo": "retiro", "repuso": "María"},
            {"local": "L1", "fecha": date(2026, 9, 30), "monto": 5.0, "motivo": "otro", "repuso": ""},
            {"local": "L2", "fecha": date(2026, 9, 30), "monto": 7.0, "motivo": "x", "repuso": "Ana"},
            {"local": "L1", "fecha": date(2026, 8, 1), "monto": 9.0, "motivo": "viejo", "repuso": "Ana"},
        ]
    )
    c = creditos_repuso(aj, date(2026, 9, 1), date(2026, 10, 2), ["L1"])
    assert list(c["persona"]) == ["María"] and list(c["monto"]) == [10.0]
    assert creditos_repuso(None, date(2026, 9, 1), date(2026, 10, 2)).empty


def test_alias_une_variantes_y_desambigua_por_local():
    personal = pd.DataFrame(
        [
            {"nombre": "Ana León", "local": "Colon", "alias": "Ana"},
            {"nombre": "Ana Machaca", "local": "Fer213", "alias": "Ana|Ana Maritza Machaca Vilca"},
        ]
    )
    m = mapa_alias(personal)
    assert resolver_nombre("Ana Maritza Machaca Vilca", "Colon", m) == "Ana Machaca"
    assert resolver_nombre("ana machaca", "Colon", m) == "Ana Machaca"
    assert resolver_nombre("Ana", "Colon", m) == "Ana León"
    assert resolver_nombre("Ana", "Fer213", m) == "Ana Machaca"
    assert resolver_nombre("Ana", "OtroLocal", m) == "Ana"
    assert resolver_nombre("Pedro", "Colon", m) == "Pedro"
    assert resolver_nombre("Ana", "Colon", mapa_alias(None)) == "Ana"


def test_margen_y_franquicia():
    assert margen_error(0, 5, 0.01, 30) == 5
    assert margen_error(700, 5, 0.01, 30) == 12
    assert margen_error(5000, 5, 0.01, 30) == 30
    assert a_descontar(21.5, 30) == 0
    assert a_descontar(48.01, 9.32) == pytest.approx(38.69)
    assert a_descontar(-5, 10) == 0


def test_incentivo_condicionado_a_nota_del_local():
    from datetime import date

    assert estado_nota(61) == "Aprobado"
    assert estado_nota(55) == "Aprobado"
    assert estado_nota(54.9) == "No aprobado"
    assert estado_nota(45.5) == "No aprobado"
    assert estado_nota(None) == "Condicionado"
    assert estado_nota(float("nan")) == "Condicionado"

    enc = pd.DataFrame(
        [
            {"fecha": date(2026, 9, 5), "local": "L1", "nombre": "Ana", "incentivo": 10.0},
            {"fecha": date(2026, 9, 6), "local": "L2", "nombre": "Ana", "incentivo": 10.0},
            {"fecha": date(2026, 10, 1), "local": "L1", "nombre": "Ana", "incentivo": 10.0},
        ]
    )
    notas = pd.DataFrame([{"mes": "2026-09", "local": "L1", "nota": 75.0}, {"mes": "2026-09", "local": "L2", "nota": 54.0}])
    r = con_estado_nota(enc, notas)
    assert list(r["estado_nota"]) == ["Aprobado", "No aprobado", "Condicionado"]
    assert con_estado_nota(None, notas) is None


def test_nota_parcial_informa_pero_no_habilita_pagos():
    from datetime import date

    enc = pd.DataFrame([{"fecha": date(2026, 10, 5), "local": "L1", "nombre": "Ana", "incentivo": 10.0}])
    notas = pd.DataFrame(
        [
            {"mes": "2026-09", "local": "L1", "nota": 72.0, "tipo": "Final", "fecha_corte": ""},
            {"mes": "2026-10", "local": "L1", "nota": 80.0, "tipo": "Parcial", "fecha_corte": "15/10"},
        ]
    )
    # la parcial de octubre NO aprueba el pago de octubre
    assert list(con_estado_nota(enc, notas)["estado_nota"]) == ["Condicionado"]

    vigente, ultimo_final = nota_vigente(notas, "L1")
    assert vigente["tipo"] == "Parcial" and vigente["mes"] == "2026-10"
    assert ultimo_final["mes"] == "2026-09"

    con_final = pd.concat(
        [notas, pd.DataFrame([{"mes": "2026-10", "local": "L1", "nota": 50.0, "tipo": "Final", "fecha_corte": ""}])]
    )
    assert nota_vigente(con_final, "L1")[0]["tipo"] == "Final"
    assert list(con_estado_nota(enc, con_final)["estado_nota"]) == ["No aprobado"]
    assert nota_vigente(notas, "otro") == (None, None)
    assert estado_parcial(55) == "En camino" and estado_parcial(54) == "En riesgo"


def test_estado_visible_de_la_encuesta():
    assert estado_visible("Pendiente", "Aprobado") == "Pendiente de pago"
    assert estado_visible("Pendiente", "Condicionado") == "En espera de la nota del banco"
    assert estado_visible("Pendiente", "No aprobado") == "No se abona (calificación baja)"
    assert estado_visible("Pagada", "No aprobado") == "Pagada"
    assert estado_visible("No válido", "Aprobado") == "No válido"


def test_politica_sucursal_pool_franquicia_tope_y_reparto():
    items = pd.DataFrame(
        [
            {"persona": "A", "tipo": "Corte", "fecha": "d", "local": "L1", "detalle": "", "diferencia": -30.0, "observaciones": ""},
            {"persona": "B", "tipo": "Corte", "fecha": "d", "local": "L1", "detalle": "", "diferencia": -20.0, "observaciones": ""},
            {"persona": "C", "tipo": "Corte", "fecha": "d", "local": "L1", "detalle": "", "diferencia": 10.0, "observaciones": ""},
            {"persona": "A", "tipo": "Corte", "fecha": "d", "local": "L1", "detalle": "", "diferencia": -100.0, "observaciones": ""},
        ]
    )
    suc, rep, grandes = politica_sucursal(items, {"L1": 2000, "L2": 500}, tasa=0.01, piso=0, tope=30, grande=40)
    l1 = suc[suc["local"] == "L1"].iloc[0]
    assert (l1["faltantes"], l1["sobrantes"], l1["perdida_neta"]) == (50.0, 10.0, 40.0)
    assert l1["franquicia"] == 20.0 and l1["descuento"] == 20.0
    assert l1["items_grandes"] == 1 and l1["monto_grandes"] == -100.0
    a = rep[(rep["local"] == "L1") & (rep["persona"] == "A")].iloc[0]
    b = rep[(rep["local"] == "L1") & (rep["persona"] == "B")].iloc[0]
    assert round(a["asignado"], 2) == 12.0 and round(b["asignado"], 2) == 8.0
    assert "C" not in set(rep["persona"])  # el sobrante no paga
    assert suc[suc["local"] == "L2"].iloc[0]["descuento"] == 0.0
    # el tope manda
    suc2, _, _ = politica_sucursal(items, {"L1": 0}, tasa=0, piso=0, tope=15, grande=40)
    assert suc2.iloc[0]["descuento"] == 15.0
    vacio = politica_sucursal(None, {}, 0.01, 0, 30, 40)
    assert vacio[0].empty and vacio[1].empty


def test_alias_ignora_tildes_y_sugiere_oficial():
    personal = pd.DataFrame([{"nombre": "Ana León", "local": "Colon", "alias": "", "activo": "Sí"}])
    m = mapa_alias(personal)
    assert resolver_nombre("ANA LEON", "Colon", m) == "Ana León"
    assert resolver_nombre("  ana   león ", "X", m) == "Ana León"
    oficiales = ["Ana León", "Priscila Paniura", "María Pérez"]
    assert sugerir_oficial("Priscila", oficiales) == "Priscila Paniura"
    assert sugerir_oficial("Maria", oficiales) == "María Pérez"
    assert sugerir_oficial("Priscilla Paniura", oficiales) == "Priscila Paniura"
    assert sugerir_oficial("Zoila", oficiales) == ""


def test_alias_explicito_gana_y_se_detectan_conflictos():
    from cuadre import conflictos_alias

    personal = pd.DataFrame(
        [
            {"nombre": "Yovana Sumiri", "local": "Colon", "alias": "Yovana Sumiri Adco"},
            {"nombre": "Yovana Sumiri Adco", "local": "Colon", "alias": ""},
        ]
    )
    m = mapa_alias(personal)
    assert resolver_nombre("Yovana Sumiri Adco", "Colon", m) == "Yovana Sumiri"
    c = conflictos_alias(personal)
    assert len(c) == 1 and c[0]["personas"] == ["Yovana Sumiri", "Yovana Sumiri Adco"]

    dos_anas = pd.DataFrame(
        [
            {"nombre": "Ana León", "local": "Colon", "alias": "Ana"},
            {"nombre": "Ana Machaca", "local": "Fer213", "alias": "Ana"},
        ]
    )
    assert conflictos_alias(dos_anas) == []


def test_linea_de_tiempo_intercala_cortes_y_entregas():
    from datetime import date

    cortes = pd.DataFrame(
        [
            {"local": "L1", "fecha": date(2026, 10, 2), "turno": "Mañana", "corte": 1, "nombre": "Ana",
             "nombre_cierre": "Ana", "hora_apertura": "08:00", "hora_cierre": "13:00", "apertura": 100.0,
             "cierre": 99.0, "diferencia": -1.0, "estado": "✅ Cuadrado", "observaciones": "", "id_apertura": "a1", "id_cierre": "c1"},
            {"local": "L1", "fecha": date(2026, 10, 2), "turno": "Tarde", "corte": 1, "nombre": "Beto",
             "nombre_cierre": "Cris", "hora_apertura": "13:05", "hora_cierre": "20:00", "apertura": 99.0,
             "cierre": 150.0, "diferencia": 51.0, "estado": "🔴 Diferencia", "observaciones": "x", "id_apertura": "a2", "id_cierre": "c2"},
        ]
    )
    saltos = pd.DataFrame(
        [
            {"local": "L1", "fecha_cierre": date(2026, 10, 2), "hora_cierre": "13:00", "turno_cierre": "Mañana",
             "turno_apertura": "Tarde", "tipo_salto": "Entre turnos", "nombre_cierre": "Ana", "nombre_apertura": "Beto",
             "cierre": 99.0, "apertura": 99.0, "diferencia": 0.0, "id_cierre": "c1", "id_apertura": "a2"},
            {"local": "L1", "fecha_cierre": date(2026, 10, 2), "hora_cierre": "20:00", "turno_cierre": "Tarde",
             "turno_apertura": "Mañana", "tipo_salto": "Entre días", "nombre_cierre": "Cris", "nombre_apertura": "Dora",
             "cierre": 150.0, "apertura": 140.0, "diferencia": -10.0, "id_cierre": "c2", "id_apertura": "a3"},
        ]
    )
    t = linea_de_tiempo(cortes, saltos, {"c1": "✅ Coincide"})  # c2 queda fuera del rango
    assert list(t["tipo"]) == ["Corte", "Entrega", "Corte"]
    assert t.loc[2, "persona"] == "Beto (cerró Cris)"
    assert t.loc[1, "detalle"] == "Entre turnos: Mañana → Tarde"
    assert linea_de_tiempo(None, None, {}).empty


# ---------------------------------------------------------------------
# Solicitudes de efectivo / saldo
# ---------------------------------------------------------------------
from cuadre import minutos_entre, solicitudes_activas, texto_espera  # noqa: E402


def _solicitudes():
    return pd.DataFrame(
        [
            {"id": "a", "timestamp": pd.Timestamp("2026-10-17 09:00"), "local": "Colon",
             "tipo": "Falta saldo", "urgente": "", "estado": "Solicitada"},
            {"id": "b", "timestamp": pd.Timestamp("2026-10-17 10:00"), "local": "Colon",
             "tipo": "Falta efectivo", "urgente": "Sí", "estado": "En proceso"},
            {"id": "c", "timestamp": pd.Timestamp("2026-10-17 08:00"), "local": "Zol A",
             "tipo": "Falta saldo", "urgente": "", "estado": "Completada"},
            {"id": "d", "timestamp": pd.Timestamp("2026-10-17 08:30"), "local": "Zol A",
             "tipo": "Falta efectivo", "urgente": "", "estado": "Cancelada"},
        ]
    )


def test_solicitudes_activas_solo_abiertas_y_urgentes_primero():
    activas = solicitudes_activas(_solicitudes())
    assert list(activas["id"]) == ["b", "a"]  # urgente primero


def test_solicitudes_activas_filtra_por_local_y_tipo():
    df = _solicitudes()
    assert list(solicitudes_activas(df, local="Colon", tipo="Falta saldo")["id"]) == ["a"]
    assert solicitudes_activas(df, local="Zol A").empty


def test_solicitudes_activas_vacio():
    assert solicitudes_activas(pd.DataFrame()).empty


def test_minutos_y_texto_de_espera():
    assert minutos_entre("2026-10-17 09:00", "2026-10-17 09:12") == 12
    assert minutos_entre("2026-10-17 09:00", "") is None
    assert texto_espera(12) == "12 min"
    assert texto_espera(65) == "1 h 05 min"
    assert texto_espera(60 * 26) == "1 d 2 h"
    assert texto_espera(None) == ""


# ---------------------------------------------------------------------
# Alerta de diferencias al guardar (Telegram)
# ---------------------------------------------------------------------
import datetime as _dt  # noqa: E402

from cuadre import alertas_de_registro, texto_alerta_diferencia  # noqa: E402


def _reg_alerta(id_, local, fecha, turno, tipo, nombre, hora, total, obs=""):
    return {
        "id": id_, "local": local, "fecha": _dt.date.fromisoformat(fecha), "turno": turno, "tipo": tipo,
        "nombre": nombre, "timestamp": pd.Timestamp(f"{fecha} {hora}"), "total": float(total),
        "observaciones": obs, "motivo_cierre_otro_nombre": "",
    }


def _df_alerta(*filas):
    return pd.DataFrame(list(filas))


def test_alerta_cierre_con_diferencia_mayor_al_umbral():
    df = _df_alerta(
        _reg_alerta("a1", "Colon", "2026-10-17", "Mañana", "Apertura", "Ana", "08:00", 3500),
        _reg_alerta("c1", "Colon", "2026-10-17", "Mañana", "Cierre", "Ana", "14:00", 3480, "faltó"),
    )
    [a] = alertas_de_registro(df, "c1")
    assert a["clase"] == "corte" and a["diferencia"] == -20 and a["responsable"] == "Ana"
    txt = texto_alerta_diferencia(a, "https://x/Dashboard")
    assert "Faltante S/ 20.00" in txt and "Colon" in txt and "faltó" in txt and "https://x/Dashboard" in txt


def test_alerta_no_salta_si_la_diferencia_no_supera_el_umbral():
    base = [_reg_alerta("a1", "Colon", "2026-10-17", "Mañana", "Apertura", "Ana", "08:00", 3500)]
    igual = _df_alerta(*base, _reg_alerta("c1", "Colon", "2026-10-17", "Mañana", "Cierre", "Ana", "14:00", 3506))
    assert alertas_de_registro(igual, "c1") == []  # justo 6.00: no es "mayor a 6"
    mas = _df_alerta(*base, _reg_alerta("c1", "Colon", "2026-10-17", "Mañana", "Cierre", "Ana", "14:00", 3506.01))
    [a] = alertas_de_registro(mas, "c1")
    assert round(a["diferencia"], 2) == 6.01 and "Sobrante" in texto_alerta_diferencia(a)


def test_alerta_entre_cierres_al_guardar_la_apertura():
    df = _df_alerta(
        _reg_alerta("a1", "Colon", "2026-10-17", "Tarde", "Apertura", "Pedro", "14:30", 3500),
        _reg_alerta("c1", "Colon", "2026-10-17", "Tarde", "Cierre", "Pedro", "21:00", 3500),
        _reg_alerta("a2", "Colon", "2026-10-18", "Mañana", "Apertura", "Ana", "08:00", 3450, "contó mal"),
    )
    [a] = alertas_de_registro(df, "a2")
    assert a["clase"] == "entre_cierres" and a["diferencia"] == -50
    assert a["nombre_cierre"] == "Pedro" and a["nombre_apertura"] == "Ana"
    txt = texto_alerta_diferencia(a)
    assert "ENTRE CIERRE Y APERTURA" in txt and "Faltante S/ 50.00" in txt and "contó mal" in txt
    # guardar el Cierre de ese turno no repite la alerta del salto
    assert alertas_de_registro(df[df["id"] != "a2"], "c1") == []


def test_alerta_primera_apertura_sin_cierre_previo_y_otros_locales():
    df = _df_alerta(
        _reg_alerta("c0", "Zol A", "2026-10-17", "Tarde", "Cierre", "Luis", "21:00", 9999),
        _reg_alerta("a1", "Colon", "2026-10-18", "Mañana", "Apertura", "Ana", "08:00", 3500),
    )
    assert alertas_de_registro(df, "a1") == []  # el Cierre de otro local no cuenta
    assert alertas_de_registro(df, "no-existe") == []
    assert alertas_de_registro(pd.DataFrame(), "a1") == []


def test_alerta_usa_umbral_configurable():
    df = _df_alerta(
        _reg_alerta("a1", "Colon", "2026-10-17", "Mañana", "Apertura", "Ana", "08:00", 3500),
        _reg_alerta("c1", "Colon", "2026-10-17", "Mañana", "Cierre", "Ana", "14:00", 3490),
    )
    assert len(alertas_de_registro(df, "c1", umbral=6)) == 1
    assert alertas_de_registro(df, "c1", umbral=10.5) == []


# ---------------------------------------------------------------------
# Soporte e incidencias del agente
# ---------------------------------------------------------------------
def _incidencias(*filas):
    base = {
        "id": "", "timestamp": pd.Timestamp("2026-10-18 09:00"), "local": "Colon", "tipo": "Internet",
        "gravedad": "No puedo operar", "reportado_por": "Ana", "descripcion": "", "estado": "Reportada",
        "gestionado_por": "", "ticket_bcp": "", "ts_gestion": pd.NaT, "solucion": "", "ts_resuelto": pd.NaT,
        "ts_cierre": pd.NaT, "bitacora": "", "ultimo_aviso": pd.NaT,
    }
    return pd.DataFrame([{**base, **f} for f in filas])


def test_incidencias_abiertas_graves_primero_y_resueltas_al_final():
    from cuadre import incidencias_abiertas

    df = _incidencias(
        {"id": "a", "gravedad": "Preventivo", "timestamp": pd.Timestamp("2026-10-18 08:00")},
        {"id": "b", "gravedad": "No puedo operar", "timestamp": pd.Timestamp("2026-10-18 09:00")},
        {"id": "c", "gravedad": "No puedo operar", "timestamp": pd.Timestamp("2026-10-18 07:00"), "estado": "Resuelta"},
        {"id": "d", "gravedad": "Opero con limitaciones", "estado": "En gestión"},
        {"id": "e", "estado": "Confirmada"},
        {"id": "f", "estado": "Cancelada"},
        {"id": "g", "local": "Zol A"},
    )
    assert list(incidencias_abiertas(df)["id"]) == ["b", "g", "d", "a", "c"]
    assert list(incidencias_abiertas(df, local="Zol A")["id"]) == ["g"]
    assert incidencias_abiertas(pd.DataFrame()).empty


def test_bitacora_una_linea_por_evento_y_en_una_sola_linea():
    from cuadre import agregar_bitacora, lineas_bitacora

    t = agregar_bitacora("", pd.Timestamp("2026-10-18 09:05"), "Ana", "Reportó la incidencia")
    t = agregar_bitacora(t, pd.Timestamp("2026-10-18 09:20"), "Josué", "BCP dice\nque envían técnico")
    assert lineas_bitacora(t) == ["18/10 09:05 · Ana · Reportó la incidencia", "18/10 09:20 · Josué · BCP dice que envían técnico"]
    assert agregar_bitacora(float("nan"), pd.Timestamp("2026-10-18 09:05"), "", "x") == "18/10 09:05 · Sistema · x"


def test_recordatorio_de_incidencia_solo_a_las_24_h_sin_cambiar_de_estado_y_se_repite_cada_24_h():
    from cuadre import incidencias_por_avisar

    df = _incidencias({"id": "a"})  # reportada a las 9:00 del 18/10: la gravedad ya no cambia los tiempos
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-18 09:15"), None) == []        # ni a los 15 min...
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-19 08:59"), None) == []        # ...ni casi 24 h despues
    r = incidencias_por_avisar(df, pd.Timestamp("2026-10-19 09:00"), None)
    assert [x["motivo"] for x in r] == ["sin_tomar"] and r[0]["minutos"] == 24 * 60
    # ya se recordo a las 9:05 del dia 19: el siguiente toca 24 h despues
    df2 = _incidencias({"id": "a", "ultimo_aviso": pd.Timestamp("2026-10-19 09:05")})
    assert incidencias_por_avisar(df2, pd.Timestamp("2026-10-20 09:04"), None) == []
    assert len(incidencias_por_avisar(df2, pd.Timestamp("2026-10-20 09:05"), None)) == 1
    for grav in ("Opero con limitaciones", "Preventivo"):   # todas las gravedades igual
        d = _incidencias({"id": "b", "gravedad": grav})
        assert incidencias_por_avisar(d, pd.Timestamp("2026-10-19 08:59"), None) == []
        assert len(incidencias_por_avisar(d, pd.Timestamp("2026-10-19 09:00"), None)) == 1


def test_recordatorio_cuenta_desde_el_ultimo_cambio_de_estado_o_el_ultimo_aviso():
    from cuadre import incidencias_por_avisar

    # tomada a las 9:10 del 18: las 24 h corren desde que se tomo, no desde que se reporto
    df = _incidencias({"id": "a", "estado": "En gestión", "ts_gestion": pd.Timestamp("2026-10-18 09:10"), "ticket_bcp": "T-55"})
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-19 09:09"), None) == []
    r = incidencias_por_avisar(df, pd.Timestamp("2026-10-19 09:10"), None)
    assert r[0]["motivo"] == "sin_resolver" and r[0]["ticket"] == "T-55"
    df2 = _incidencias({"id": "a", "estado": "En gestión", "ts_gestion": pd.Timestamp("2026-10-18 09:10"),
                        "ultimo_aviso": pd.Timestamp("2026-10-19 09:41")})
    assert incidencias_por_avisar(df2, pd.Timestamp("2026-10-20 09:40"), None) == []
    assert len(incidencias_por_avisar(df2, pd.Timestamp("2026-10-20 09:41"), None)) == 1
    # resuelta y sin confirmar tambien se recuerda, contando desde que se resolvio; confirmadas y canceladas no
    res = _incidencias({"id": "x", "estado": "Resuelta", "ts_resuelto": pd.Timestamp("2026-10-18 12:00")})
    assert incidencias_por_avisar(res, pd.Timestamp("2026-10-19 11:59"), None) == []
    assert incidencias_por_avisar(res, pd.Timestamp("2026-10-19 12:00"), None)[0]["motivo"] == "sin_confirmar"
    cerradas = _incidencias({"id": "y", "estado": "Confirmada"}, {"id": "z", "estado": "Cancelada"})
    assert incidencias_por_avisar(cerradas, pd.Timestamp("2026-10-30 09:00"), None) == []


def test_recordatorios_en_silencio_de_noche_y_vuelven_al_amanecer():
    from cuadre import SILENCIO_INCIDENCIAS, incidencias_por_avisar

    df = _incidencias({"id": "a", "timestamp": pd.Timestamp("2026-10-17 21:00")})            # le toca el 18 a las 21:00
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-18 20:59"), SILENCIO_INCIDENCIAS) == []
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-18 21:30"), SILENCIO_INCIDENCIAS)   # 21:30: todavia suena
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-18 22:30"), SILENCIO_INCIDENCIAS) == []
    assert incidencias_por_avisar(df, pd.Timestamp("2026-10-19 03:00"), SILENCIO_INCIDENCIAS) == []
    assert len(incidencias_por_avisar(df, pd.Timestamp("2026-10-19 07:00"), SILENCIO_INCIDENCIAS)) == 1
    assert len(incidencias_por_avisar(df, pd.Timestamp("2026-10-19 03:00"), None)) == 1          # sin silencio, siempre


def _solicitudes_df(*filas):
    base = {
        "id": "", "timestamp": pd.Timestamp("2026-10-18 09:00"), "local": "Colon", "tipo": "Falta efectivo", "monto": 500.0,
        "urgente": "", "solicitado_por": "Ana", "nota": "", "estado": "Solicitada", "personal_confianza": "",
        "ts_proceso": pd.NaT, "referencia": "", "cuenta_destino": "", "ts_completado": pd.NaT, "observaciones_admin": "",
        "ultimo_aviso": pd.NaT,
    }
    return pd.DataFrame([{**base, **f} for f in filas])


def test_recordatorio_de_solicitudes_cada_24_h_sin_cambiar_de_estado():
    from cuadre import solicitudes_por_avisar

    df = _solicitudes_df({"id": "s1"}, {"id": "s2", "estado": "En proceso", "ts_proceso": pd.Timestamp("2026-10-18 20:00")},
                         {"id": "s3", "estado": "Completada"}, {"id": "s4", "estado": "Cancelada"})
    assert solicitudes_por_avisar(df, pd.Timestamp("2026-10-19 08:59"), None) == []
    r = solicitudes_por_avisar(df, pd.Timestamp("2026-10-19 09:00"), None)
    assert [x["id"] for x in r] == ["s1"] and r[0]["monto"] == 500.0 and r[0]["estado"] == "Solicitada"
    r2 = solicitudes_por_avisar(df, pd.Timestamp("2026-10-19 20:00"), None)             # la que esta en proceso cuenta desde la camara
    assert sorted(x["id"] for x in r2) == ["s1", "s2"]
    df3 = _solicitudes_df({"id": "s1", "ultimo_aviso": pd.Timestamp("2026-10-19 09:05")})
    assert solicitudes_por_avisar(df3, pd.Timestamp("2026-10-20 09:04"), None) == []
    assert len(solicitudes_por_avisar(df3, pd.Timestamp("2026-10-20 09:05"), None)) == 1
    from cuadre import SILENCIO_INCIDENCIAS
    assert solicitudes_por_avisar(df, pd.Timestamp("2026-10-19 23:00"), SILENCIO_INCIDENCIAS) == []   # de noche, no
    assert solicitudes_por_avisar(pd.DataFrame(), pd.Timestamp("2026-10-19 09:00"), None) == []


def test_incidencia_repetida_solo_frena_el_doble_clic():
    from cuadre import incidencia_repetida

    ahora = pd.Timestamp("2026-10-18 10:01:00")
    previas = [{"local": "Colon", "tipo": "Internet", "gravedad": "No puedo operar", "reportado_por": "Ana",
                "descripcion": "sin internet", "estado": "Reportada", "timestamp": "2026-10-18T10:00:30"}]
    base = {"local": "Colon", "tipo": "Internet", "gravedad": "No puedo operar", "reportado_por": "ana", "descripcion": "Sin  internet"}
    assert incidencia_repetida(previas, base, ahora) is not None
    assert incidencia_repetida(previas, {**base, "descripcion": "se cae a ratos"}, ahora) is None
    assert incidencia_repetida(previas, {**base, "tipo": "Equipo del agente"}, ahora) is None
    assert incidencia_repetida(previas, base, pd.Timestamp("2026-10-18 10:05:00")) is None
    assert incidencia_repetida([{**previas[0], "estado": "Cancelada"}], base, ahora) is None
    assert incidencia_repetida(None, base, ahora) is None


def test_reincidencias_y_previas_son_la_evidencia_para_reclamar():
    from cuadre import incidencias_previas, reincidencias

    df = _incidencias(
        {"id": "1", "timestamp": pd.Timestamp("2026-10-01 09:00")},
        {"id": "2", "timestamp": pd.Timestamp("2026-10-10 09:00")},
        {"id": "3", "timestamp": pd.Timestamp("2026-10-15 09:00"), "estado": "Cancelada"},
        {"id": "4", "timestamp": pd.Timestamp("2026-10-12 09:00"), "tipo": "Equipo del agente"},
        {"id": "5", "timestamp": pd.Timestamp("2026-08-01 09:00")},  # muy antigua
    )
    r = reincidencias(df, pd.Timestamp("2026-09-01"))
    assert len(r) == 1 and r.loc[0, "local"] == "Colon" and r.loc[0, "tipo"] == "Internet" and r.loc[0, "veces"] == 2
    assert reincidencias(pd.DataFrame(), pd.Timestamp("2026-09-01")).empty
    filas = df.assign(timestamp=df["timestamp"].dt.strftime("%Y-%m-%dT%H:%M:%S")).to_dict("records")
    assert incidencias_previas(filas, "Colon", "Internet", pd.Timestamp("2026-10-18 09:00")) == 2   # sin la cancelada ni la antigua
    assert incidencias_previas(filas, "Zol A", "Internet", pd.Timestamp("2026-10-18 09:00")) == 0


def test_texto_alerta_incidencia_un_dato_por_linea():
    from cuadre import texto_alerta_incidencia

    d = {"local": "Colon", "tipo": "Internet", "gravedad": "No puedo operar", "reportado_por": "Ana", "descripcion": "sin internet desde las 9"}
    t = texto_alerta_incidencia(d, previas=2, enlace="https://x.app/Dashboard")
    assert t.split("\n") == [
        "🔴 Colon: no puede operar",
        "🌐 Internet",
        "👤 Ana",
        "📝 sin internet desde las 9",
        "📌 Es la 3.ª vez en 30 días que Colon reporta «Internet».",
        "⏱ Si nadie cambia su estado, te lo recuerdo en 24 h.",
        "Atiéndelo en Dashboard → 🛠️ Soporte.",
        "https://x.app/Dashboard",
    ]
    assert "📌" not in texto_alerta_incidencia({**d, "descripcion": ""}, 0) and "📝" not in texto_alerta_incidencia({**d, "descripcion": ""}, 0)
