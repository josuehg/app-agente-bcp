"""
Velocidad del Dashboard: leer las hojas a la vez (precalentar) y borrar lo recordado (limpiar_datos).
No necesitan credenciales ni conexion.
"""

import time

import sheets_utils as sh


def test_precalentar_lee_las_hojas_a_la_vez_y_no_una_tras_otra():
    hechas = []

    def lector(n):
        def f():
            time.sleep(0.3)
            hechas.append(n)
        return f

    t = time.perf_counter()
    sh.precalentar(*[lector(i) for i in range(6)], forzar=True)
    seg = time.perf_counter() - t
    assert sorted(hechas) == [0, 1, 2, 3, 4, 5]
    assert seg < 1.0, f"tardo {seg:.2f} s: 6 lecturas de 0.3 s deberian tardar ~0.3 s si van a la vez (1.8 s si van una tras otra)"


def test_precalentar_no_se_cae_si_una_hoja_falla_y_las_demas_se_leen():
    hechas = []

    def rota():
        raise RuntimeError("Google ocupado")

    sh.precalentar(rota, lambda: hechas.append("a"), rota, lambda: hechas.append("b"), forzar=True)
    assert sorted(hechas) == ["a", "b"]
    sh.precalentar()  # sin nada que leer tampoco falla


def test_limpiar_datos_borra_lo_recordado_de_las_lecturas_y_los_calculos_y_nada_mas(monkeypatch):
    borradas = []

    class Recordada:
        def __init__(self, nombre):
            self.nombre = nombre

        def clear(self):
            borradas.append(self.nombre)

        def __call__(self):
            return None

    monkeypatch.setattr(sh, "get_falsa_df", Recordada("get_falsa_df"), raising=False)
    monkeypatch.setattr(sh, "calcular_falso_cache", Recordada("calcular_falso_cache"), raising=False)
    monkeypatch.setattr(sh, "otra_cosa", Recordada("otra_cosa"), raising=False)
    sh.limpiar_datos()
    assert "get_falsa_df" in borradas and "calcular_falso_cache" in borradas
    assert "otra_cosa" not in borradas
    sh.get_registros_df.clear  # las lecturas reales tambien tienen clear(): no se rompe nada al llamarlas


def test_precalentar_no_hace_nada_si_lo_recordado_sigue_vigente_y_vuelve_a_actuar_al_actualizar_datos():
    leidas = []
    sh.precalentar(lambda: leidas.append(1), forzar=True)       # primera vez: lee
    assert leidas == [1]
    sh.precalentar(lambda: leidas.append(2))                    # a los pocos segundos: todo sigue en memoria, no hace nada
    assert leidas == [1]
    sh.limpiar_datos()                                          # el boton «Actualizar datos»
    sh.precalentar(lambda: leidas.append(3))                    # ahora si: hay que volver a leer
    assert leidas == [1, 3]
    sh._ULTIMA_PRECARGA = 0.0                                   # (deja el estado limpio para otras pruebas)


def test_precalentar_vuelve_a_leer_cuando_lo_recordado_ya_esta_por_caducar(monkeypatch):
    leidas = []
    sh.precalentar(lambda: leidas.append(1), forzar=True)
    monkeypatch.setattr(sh, "_ULTIMA_PRECARGA", sh._ULTIMA_PRECARGA - (sh.TTL_DATOS - 29))  # pasaron casi 10 minutos
    sh.precalentar(lambda: leidas.append(2))
    assert leidas == [1, 2]
