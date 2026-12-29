"""
Estimado del IGV y la renta de un mes con el avance de ventas y compras, y cuanto cambia el IGV si se compra mas mercaderia.
Es una referencia para decidir, no la declaracion. Logica pura: los totales los da el grupo de pagos con /avance.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re

import pagos

COLUMNAS = ["mes", "al_dia", "ventas", "compras", "saldo_igv", "saldo_renta"]
IGV, RENTA = 0.18, 0.01  # la renta mensual del Regimen MYPE es 1% de las ventas sin IGV
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
USO = ("Escribe los totales del mes <b>con IGV</b>, primero ventas y luego compras:\n<code>/avance 50000 30000</code>\n"
       "Si es de un mes que ya cerró, pon el mes al final:\n<code>/avance 50000 30000 noviembre</code>\n\n"
       "En ventas cuenta <b>todo</b>: boletas, facturas y también notas de venta, menos las devoluciones.\n"
       "En compras cuenta solo <b>facturas</b> a nombre de la empresa, ya restadas las notas de crédito.")


# SUNAT fija el vencimiento mensual por dia habil del mes siguiente (R.S. 281-2022/SUNAT, Anexo I); a esta empresa le toca el 12.
DIA_HABIL_VENCE = 12
_FERIADOS = {(1, 1), (5, 1), (6, 7), (6, 29), (7, 23), (7, 28), (7, 29), (8, 6), (8, 30), (10, 8), (11, 1), (12, 8), (12, 9), (12, 25)}
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _pascua(anio: int) -> dt.date:
    a, b, c = anio % 19, anio // 100, anio % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    mes, dia = divmod(h + k - 7 * m + 114, 31)
    return dt.date(anio, mes, dia + 1)


def vence(dia_del_mes: dt.date) -> dt.date:
    """Ultimo dia para declarar y pagar el mes de esa fecha. SUNAT puede moverlo (feriado nuevo o prorroga)."""
    d = (dia_del_mes.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    santos, habiles = {_pascua(d.year) - dt.timedelta(days=n) for n in (2, 3)}, 0
    while True:
        habiles += d.weekday() < 5 and (d.month, d.day) not in _FERIADOS and d not in santos
        if habiles == DIA_HABIL_VENCE:
            return d
        d += dt.timedelta(days=1)


def dia_largo(d: dt.date) -> str:
    return f"{_DIAS[d.weekday()]} {d:%d/%m/%Y}"


def leer_avance(argumento: str, hoy: dt.date) -> dict | None:
    """'50000 30000 [mes]' -> la fila para guardar. None si no se entiende (no se adivina)."""
    palabras = re.sub(r"(?i)s/\.?", " ", argumento).lower().replace("setiembre", "septiembre").split()
    mes = MESES.index(palabras.pop()) + 1 if palabras and palabras[-1] in MESES else hoy.month
    montos = [pagos.leer_monto(p) for p in palabras]
    if len(montos) != 2 or None in montos:
        return None
    anio = hoy.year - (mes > hoy.month)
    ultimo = dt.date(anio, mes, calendar.monthrange(anio, mes)[1])
    return {"mes": f"{anio}-{mes:02d}", "al_dia": min(hoy, ultimo).isoformat(), "ventas": f"{montos[0]:.2f}", "compras": f"{montos[1]:.2f}"}


def ultimo(filas: list[dict], hoy: dt.date) -> dict | None:
    """El avance mas nuevo de este mes o del anterior (el que aun falta declarar), ya en numeros."""
    anterior = hoy.replace(day=1) - dt.timedelta(days=1)
    for mes in (f"{hoy:%Y-%m}", f"{anterior:%Y-%m}"):
        for f in filas:
            dia, ventas, compras = pagos.leer_fecha(f.get("al_dia")), pagos.leer_monto(f.get("ventas")), pagos.leer_monto(f.get("compras"))
            if str(f.get("mes", "")).strip() == mes and dia and f"{dia:%Y-%m}" == mes and None not in (ventas, compras):
                return {"dia": dia, "ventas": ventas, "compras": compras, "saldo_igv": pagos.leer_monto(f.get("saldo_igv")),
                        "saldo_renta": pagos.leer_monto(f.get("saldo_renta"))}
    return None


def vigentes(filas: list[dict], hoy: dt.date) -> list[dict]:
    """Los avances que importan hoy: hasta el dia 20 el mes anterior (aun por declarar) y siempre el mes en curso."""
    fin = hoy.replace(day=1) - dt.timedelta(days=1)
    meses = ([f"{fin:%Y-%m}"] if hoy.day <= 20 else []) + [f"{hoy:%Y-%m}"]
    return [a for m in meses if (a := ultimo([f for f in filas if str(f.get("mes", "")).strip() == m], hoy))]


def calcular(ventas: float, compras: float, saldo_igv=None, saldo_renta=None) -> dict:
    """Ventas y compras CON IGV. Un IGV negativo es saldo a favor para el mes siguiente."""
    igv = (ventas - compras) * IGV / (1 + IGV) - (saldo_igv or 0)
    renta = max(0.0, ventas / (1 + IGV) * RENTA - (saldo_renta or 0))
    return {"igv": igv, "renta": renta, "total": max(0.0, igv) + renta, "falta_comprar": max(0.0, igv) * (1 + IGV) / IGV}


def estimar(a: dict) -> dict:
    """hoy: lo acumulado. cierre: si las ventas siguen al mismo ritmo y no se compra nada mas."""
    dias = calendar.monthrange(a["dia"].year, a["dia"].month)[1]
    ventas = a["ventas"] / a["dia"].day * dias
    saldos = (a["saldo_igv"], a["saldo_renta"])
    cierre = calcular(ventas, a["compras"], *saldos)
    escenarios = []
    for parte in ((0, 0.25, 0.5, 1) if cierre["falta_comprar"] >= 1 else (0,)):
        mas = cierre["falta_comprar"] * parte
        r = calcular(ventas, a["compras"] + mas, *saldos)
        escenarios.append({"compra": mas, "igv": max(0.0, r["igv"]), "renta": r["renta"], "sale": mas + r["total"]})
    return {"mes": f"{MESES[a['dia'].month - 1]} {a['dia'].year}", "vence": vence(a["dia"]), "cerrado": a["dia"].day == dias, "ventas_cierre": ventas,
            "hoy": calcular(a["ventas"], a["compras"], *saldos), "cierre": cierre, "escenarios": escenarios}


def pagos_del_mes(e: dict) -> tuple[int, int]:
    """IGV y renta por pagar al cierre, en soles enteros como en la declaracion."""
    return round(max(0.0, e["cierre"]["igv"])), round(e["cierre"]["renta"])


def texto_igv(igv: float) -> str:
    return f"S/ {igv:,.2f}" if igv >= 0 else f"S/ 0.00 (saldo a favor {-igv:,.2f})"


def notas(a: dict) -> list[str]:
    baja = 1000 * IGV / (1 + IGV)
    sin = [n for n, c in (("IGV", "saldo_igv"), ("renta", "saldo_renta")) if a[c] is None]
    return [
        f"Por cada S/ 1,000 de compras con factura, el IGV baja S/ {baja:,.2f}: comprar solo para pagar menos IGV hace salir más dinero. "
        "Puede tener sentido si es mercadería que igual se iba a comprar y se vende pronto.",
        "Comprar más no baja la renta del mes, que es 1% de las ventas sin IGV. En la renta anual, la mercadería cuenta cuando se vende.",
        "Es un estimado: supone que todas las ventas y compras llevan IGV. El monto final lo da el contador, y SUNAT puede mover la fecha.",
    ] + ([f"No se descontó saldo a favor de {' ni de '.join(sin)}: si lo hay, se paga menos."] if sin else [])


def linea(a: dict) -> str:
    e = estimar(a)
    return f"🧮 Estimado de {e['mes']} al cierre: IGV <b>{texto_igv(e['cierre']['igv'])}</b>, renta <b>S/ {e['cierre']['renta']:,.2f}</b>. Último día: {e['vence']:%d/%m/%Y}"


def texto(a: dict) -> str:
    e = estimar(a)
    lineas = [f"🧮 <b>Impuestos de {e['mes']}</b> (estimado)", f"Al {a['dia']:%d/%m/%Y}: ventas S/ {a['ventas']:,.2f}, compras S/ {a['compras']:,.2f}",
              f"IGV: <b>{texto_igv(e['hoy']['igv'])}</b>", f"Renta: <b>S/ {e['hoy']['renta']:,.2f}</b>"]
    if not e["cerrado"]:
        lineas += ["", f"Si el mes cierra a este ritmo de ventas (S/ {e['ventas_cierre']:,.2f}) sin más compras:",
                   f"IGV <b>{texto_igv(e['cierre']['igv'])}</b> y renta <b>S/ {e['cierre']['renta']:,.2f}</b>"]
        if len(e["escenarios"]) > 1:
            lineas += ["", "<b>Si compras más antes del cierre</b>"] + [
                f"• S/ {s['compra']:,.0f}: IGV S/ {s['igv']:,.0f}. Entre compra e impuestos salen S/ {s['sale']:,.0f}" for s in e["escenarios"]]
    igv, renta = pagos_del_mes(e)
    lineas += ["", f"📅 <b>Pagos que se generan{'' if e['cerrado'] else ' si no compras más'}</b>",
               f"• IGV de {e['mes']}: S/ {igv:,}", f"• Renta de {e['mes']}: S/ {renta:,}",
               f"Total: <b>S/ {igv + renta:,}</b>", f"Último día para pagar: <b>{dia_largo(e['vence'])}</b>", "No incluye planilla ni cuotas: están en /deudas."]
    return "\n".join(lineas + ["", *(f"<i>{n}</i>" for n in notas(a))])
