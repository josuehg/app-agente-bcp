"""
Se mudan dos equipos entre tiendas: en Config cambia el nombre de los locales, pero no su codigo. Lo ya guardado no se
pierde ni se modifica en la hoja: la app lo une al leer. Sin credenciales ni conexion.
"""

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import cuadre
import sheets_utils as sh

RAIZ = Path(__file__).resolve().parent.parent
LOCALES = ["Fau-H4900", "Fer217-H6325", "Fer213-H0716", "Colon-H0715"]
HOY = sh.hoy_local().isoformat()
MES = HOY[:7]


class Hoja:
    def __init__(self, columnas, filas=()):
        self.filas = [list(columnas)] + [[str(f.get(c, "")) for c in columnas] for f in filas]

    def get_all_records(self, **_):
        return [dict(zip(self.filas[0], f)) for f in self.filas[1:]]

    def get_all_values(self):
        return [list(f) for f in self.filas]

    def append_row(self, fila, **_):
        self.filas.append([str(v) for v in fila])

    def update(self, values, range_name):
        self.filas[int("".join(c for c in range_name.split(":")[0] if c.isdigit())) - 1] = [str(v) for v in values[0]]


def _registro(i, local, tipo, hora, monto, nombre="Ana"):
    return {"id": i, "timestamp": f"{HOY}T{hora}:00", "fecha": HOY, "local": local, "turno": "Mañana", "tipo": tipo,
            "nombre": nombre, "efectivo": monto, "tarjeta": 0, "total": monto}


def _limpiar():
    for f in (sh.get_config_df, sh.get_registros_df, sh.get_personal_df, sh.get_notas_df, sh.get_encuestas_df,
              sh.get_ajustes_df, sh.get_solicitudes_df, sh.estado_turno_cache):
        f.clear()


@pytest.fixture
def hojas(monkeypatch):
    h = {
        sh.NOMBRE_HOJA_CONFIG: Hoja(sh.COLUMNAS_CONFIG, [{"local": x, "fondo_minimo": 5000, "pin": f"p{i}"} for i, x in enumerate(LOCALES)]),
        sh.NOMBRE_HOJA_REGISTROS: Hoja(sh.COLUMNAS_REGISTROS, [
            _registro("r1", "Fer213-H6325", "Apertura", "06:50", 6000),
            _registro("r2", "Fer217-H0716", "Apertura", "06:55", 5500, "Jessica"),
            _registro("r3", "Colon-H0715", "Apertura", "06:51", 4869.77, "Ana"),
        ]),
        sh.NOMBRE_HOJA_PERSONAL: Hoja(sh.COLUMNAS_PERSONAL, [
            {"nombre": "Ana Machaca", "local": "Fer213-H6325", "alias": "Ana", "activo": "Sí"},
            {"nombre": "Ana León", "local": "Colon-H0715", "alias": "Ana", "activo": "Sí"},
            {"nombre": "Jessica Pumaque", "local": "Fer217-H0716", "alias": "Jessica", "activo": "Sí"},
        ]),
        sh.NOMBRE_HOJA_NOTAS: Hoja(sh.COLUMNAS_NOTAS, [{"mes": MES, "local": "Fer217-H6325", "nota": 80, "tipo": "Final"}]),
        sh.NOMBRE_HOJA_ENCUESTAS: Hoja(sh.COLUMNAS_ENCUESTAS, [
            {"id": "e1", "timestamp": f"{HOY}T09:00:00", "fecha": HOY, "local": "Fer213-H6325", "nombre": "Ana", "nota": 10,
             "incentivo": 10, "estado_pago": "Pendiente"}]),
    }
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda nombre, columnas: h.setdefault(nombre, Hoja(columnas)))
    monkeypatch.setattr(sh, "_avisar_diferencia", lambda *a: None)
    _limpiar()
    yield h
    _limpiar()


def test_traduccion_de_nombres():
    assert cuadre.local_del_equipo("Fer213-H6325", LOCALES) == "Fer217-H6325"
    assert cuadre.local_de_la_tienda("Fer213-H6325", LOCALES) == "Fer213-H0716"
    assert cuadre.local_del_equipo("Colon-H0715", LOCALES) == "Colon-H0715"
    assert cuadre.local_del_equipo("Local 1", LOCALES) == "Local 1"
    assert cuadre.local_del_equipo("Otro-H9999", LOCALES) == "Otro-H9999"
    assert cuadre.local_del_equipo("X-H1", ["A-H1", "B-H1"]) == "X-H1"  # ante la duda no se une


def test_los_registros_siguen_al_equipo_y_la_hoja_no_se_toca(hojas):
    antes = hojas[sh.NOMBRE_HOJA_REGISTROS].get_all_values()
    df = sh.get_registros_df().set_index("id")
    assert list(df["local"]) == ["Fer217-H6325", "Fer213-H0716", "Colon-H0715"]
    assert df.loc["r1", "local_original"] == "Fer213-H6325"
    # "Ana" son dos personas: se sigue distinguiendo por la tienda donde firmo.
    assert list(df["nombre"]) == ["Ana Machaca", "Jessica Pumaque", "Ana León"]
    assert hojas[sh.NOMBRE_HOJA_REGISTROS].get_all_values() == antes


def test_se_cierra_con_el_nombre_nuevo_lo_que_se_abrio_con_el_viejo(hojas):
    sh.guardar_registro(_registro("r4", "Fer217-H6325", "Cierre", "13:00", 6000, "Ana Machaca"))
    assert hojas[sh.NOMBRE_HOJA_REGISTROS].get_all_records()[-1]["local"] == "Fer217-H6325"
    with pytest.raises(sh.SecuenciaInvalida):  # el otro Ferre sigue abierto: no se confunden
        sh.guardar_registro(_registro("r5", "Fer213-H0716", "Apertura", "13:05", 5500))


def test_los_trabajadores_se_quedan_en_su_tienda(hojas):
    assert sh.personal_activo("Fer213-H0716")[0] == ["Ana Machaca"]
    assert sh.personal_activo("Fer217-H6325")[0] == ["Jessica Pumaque"]
    sh.actualizar_persona("Ana Machaca", "Fer213-H0716", {"activo": "No"})
    assert hojas[sh.NOMBRE_HOJA_PERSONAL].get_all_records()[0]["activo"] == "No"
    # ya corregido en la hoja, sus registros viejos se siguen contando con ella
    sh.actualizar_persona("Ana Machaca", "Fer213-H0716", {"local": "Fer213-H0716"})
    assert sh.get_registros_df().iloc[0]["nombre"] == "Ana Machaca"


def test_la_nota_con_el_nombre_nuevo_habilita_la_encuesta_vieja(hojas):
    e = sh.con_estado_nota(sh.get_encuestas_df(), sh.get_notas_df())
    assert e.iloc[0]["estado_nota"] == "Aprobado"


def test_la_nota_con_el_nombre_viejo_se_reemplaza_sin_duplicar(hojas):
    notas = hojas[sh.NOMBRE_HOJA_NOTAS]
    notas.filas[1][1] = "Fer213-H6325"
    sh.guardar_nota({"mes": MES, "local": "Fer217-H6325", "nota": 90, "tipo": "Final"})
    assert len(notas.filas) == 2
    assert list(sh.get_notas_df()["nota"]) == [90]


def test_las_dos_tarjetas_de_fondo_vuelven_a_salir(hojas):
    fuente = (RAIZ / "pages" / "7_Dashboard.py").read_text(encoding="utf8")
    inicio = fuente.index("    ultimo_registro_por_local = df.sort")
    fin = fuente.index("El fondo minimo de cada local")
    bloque = fuente[inicio:fuente.rindex("\n    st.caption(", inicio, fin)]
    app = AppTest.from_string(
        "import pandas as pd\nimport streamlit as st\nimport sheets_utils as sh\n"
        "df, config_df = sh.get_registros_df(), sh.get_config_df()\nif True:\n" + bloque, default_timeout=30).run()
    assert not app.exception
    textos = " ".join(m.value for m in [*app.error, *app.success])
    assert "Fer217-H6325" in textos and "6,000.00" in textos
    assert "Fer213-H0716" in textos and "5,500.00" in textos
