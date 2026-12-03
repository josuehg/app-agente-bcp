import calendar
import io
import json
from datetime import date

import calendario as ca
import cuadre


def _gasto(nombre, dia, local, **extra):
    return {"name": nombre, "pay_day": dia, "branch": local, "category": "Planilla", "frequency": "mensual",
            "active": True, "end_month": None, **extra}


GASTOS = [
    _gasto("CAJERO BCP NOEMI", 15, "ZOLEZZI B"),
    _gasto("SUELDO BCP ELENA", 1, "ZOLEZZI A"),
    _gasto("SUELDO BCP MARIA", 1, "ZOLEZZI B"),
    _gasto("SUELDO BCP NOEMI TARDES", 9, "COLON"),
    _gasto("SUELDO BCP YOVANA", 12, "FERRER 213"),
]


def _persona(nombre, local="", alias="", corte="", pago="", activo="si"):
    return {"nombre": nombre, "local": local, "alias": alias, "activo": activo, "dia_corte": corte, "dia_pago": pago}


def _por_nombre(cambios):
    return {c["nombre"]: (c["dia_corte"], c["dia_pago"]) for c in cambios}


def test_cada_cajero_recibe_su_dia():
    personal = [_persona("Elena"), _persona("Maria"), _persona("Yovana Rios", "Fer213-H6325")]
    cambios, avisos = ca.planificar(GASTOS[1:3] + GASTOS[4:], personal)
    assert _por_nombre(cambios) == {"Elena": (31, 1), "Maria": (31, 1), "Yovana Rios": (11, 12)}
    assert avisos == []


def test_dos_noemi_distintas_se_separan_por_local():
    personal = [_persona("Noemi Paz", "ZolB-H4863"), _persona("Noemi Cruz", "Colon-H0715")]
    cambios, avisos = ca.planificar([GASTOS[0], GASTOS[3]], personal)
    assert _por_nombre(cambios) == {"Noemi Paz": (14, 15), "Noemi Cruz": (8, 9)}
    assert avisos == []


def test_quien_cubre_en_otro_local_cobra_segun_su_local_habitual():
    cambios, avisos = ca.planificar([GASTOS[3], GASTOS[0]], [_persona("Noemi", "ZolB-H4863")])
    assert _por_nombre(cambios) == {"Noemi": (14, 15)} and avisos == []


def test_dos_dias_y_ninguno_de_su_local_no_se_cambia():
    cambios, avisos = ca.planificar([GASTOS[0], GASTOS[3]], [_persona("Noemi", "Fau-H4900")])
    assert cambios == []
    assert len(avisos) == 1 and "días distintos" in avisos[0]


def test_sin_persona_se_avisa_todo_junto():
    cambios, avisos = ca.planificar(GASTOS[1:3], [_persona("Elena", activo="no")])
    assert cambios == [] and len(avisos) == 1 and "ELENA" in avisos[0] and "MARIA" in avisos[0]


def test_quincenal_descuenta_en_el_primer_pago_y_lo_avisa():
    dirse = [_gasto("SUELDO DIRSE", 1, "FAUCETTE", frequency="quincenal")]
    cambios, avisos = ca.planificar(dirse, [_persona("Dirse Ramos", "Fau-H4900", alias="Dirse")])
    assert _por_nombre(cambios) == {"Dirse Ramos": (31, 1)} and "quincenal" in avisos[0]


def test_los_tecnicos_tambien_se_sincronizan():
    gastos = [_gasto("SUELDO ANA MARITZA", 1, "FERRER 213"), _gasto("SUELDO RUTH", 1, "ZOLEZZI B")]
    personal = [_persona("Ana Machaca", "Fer213-H6325", alias="Ana Machaca|Ana Maritza Machaca Vilca"),
                _persona("Ana León", "Colon-H0715"), _persona("Ruth Pari", "ZolB-H4863", alias="Ruth")]
    assert _por_nombre(ca.planificar(gastos, personal)[0]) == {"Ana Machaca": (31, 1), "Ruth Pari": (31, 1)}


def test_se_encuentra_por_alias_y_no_repite_cambios():
    personal = [_persona("Rosa Elena Diaz", alias="Elenita|Elena")]
    assert _por_nombre(ca.planificar([GASTOS[1]], personal)[0]) == {"Rosa Elena Diaz": (31, 1)}
    personal[0].update(dia_pago="1", dia_corte="31")
    assert ca.planificar([GASTOS[1]], personal) == ([], [])


def test_el_corte_queda_un_dia_antes_del_pago():
    yovana = [GASTOS[4]]   # paga el 12
    for corte, pago in (("", ""), ("5", "9"), ("9", "12")):
        assert _por_nombre(ca.planificar(yovana, [_persona("Yovana", corte=corte, pago=pago)])[0]) == {"Yovana": (11, 12)}
    assert ca.planificar(yovana, [_persona("Yovana", corte="11", pago="12")]) == ([], [])


def test_cada_corte_se_paga_en_el_mismo_mes_o_al_dia_siguiente():
    for dia in range(1, 32):
        corte = ca.corte_para(dia)
        for mes in range(1, 13):
            fin = date(2027, mes, min(corte, calendar.monthrange(2027, mes)[1]))
            assert 0 < (cuadre.fecha_pago(fin, dia) - fin).days <= 4, (dia, mes)


def test_solo_gastos_vigentes_de_planilla():
    gastos = GASTOS + [
        _gasto("ALQUILER", 1, "FERRER 213", category="Alquiler"),
        _gasto("SUELDO BCP VIEJA", 1, "COLON", active=False),
        _gasto("SUELDO BCP IDA", 1, "COLON", end_month="2026-10-01"),
    ]
    assert ca.gastos_de_planilla(gastos, date(2026, 12, 2)) == GASTOS


def test_leer_gastos_solo_consulta():
    pedidos = []

    def abrir(pedido, timeout):
        pedidos.append(pedido)
        return io.BytesIO(json.dumps(GASTOS).encode())

    assert ca.leer_gastos("https://x.supabase.co/", "clave", abrir) == GASTOS
    assert pedidos[0].get_method() == "GET"
    assert pedidos[0].full_url.startswith("https://x.supabase.co/rest/v1/fixed_expenses?select=")


def test_los_locales_de_agente_calzan_con_los_de_calendario():
    pares = [("ZOLEZZI A", "ZolA-H3582"), ("ZOLEZZI B", "ZolB-H4863"), ("FERRER 213", "Fer213-H6325"),
             ("FERRER 217", "Fer217-H0716"), ("COLON", "Colon-H0715"), ("FAUCETTE", "Fau-H4900")]
    assert [ca._clave_local(a) for a, _ in pares] == [ca._clave_local(b) for _, b in pares]
    assert len({ca._clave_local(a) for a, _ in pares}) == len(pares)
