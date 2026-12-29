"""
Ventas y compras de un mes leidas de Odoo (API JSON-2, Odoo 19). Solo lee totales: nunca crea ni cambia nada, y no trae nombres
ni detalle. La direccion y la clave llegan por parametro (en Railway: ODOO_URL, ODOO_API_KEY y, si hace falta, ODOO_DB).
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.request

HORA_CIERRE = 23  # desde esta hora el dia cuenta como completo
DIAS_MES_ANTERIOR = 20  # hasta ese dia se sigue leyendo el mes anterior: entran facturas atrasadas y aun no se declara


class ClaveRechazada(Exception):
    """Odoo no acepta la clave: vencio, se borro o le faltan permisos."""


class DatosIncompletos(Exception):
    """Odoo respondio, pero los totales no pueden ser: casi siempre es un permiso que oculta registros."""


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):  # la clave no debe viajar a otra direccion
        return None


def consultar(url: str, clave: str, base: str, modelo: str, dominio: list, grupos: list, sumas: list) -> list[dict]:
    if not url.lower().startswith("https://"):
        raise ValueError("ODOO_URL debe empezar con https://")
    cabeceras = {"Authorization": f"bearer {clave}", "Content-Type": "application/json"}
    if base:
        cabeceras["X-Odoo-Database"] = base
    cuerpo = json.dumps({"domain": dominio, "groupby": grupos, "aggregates": sumas}).encode()
    pedido = urllib.request.Request(f"{url.rstrip('/')}/json/2/{modelo}/formatted_read_group", data=cuerpo, headers=cabeceras, method="POST")
    try:
        with urllib.request.build_opener(_SinRedireccion).open(pedido, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ClaveRechazada from None
        raise


def fecha_completa(ahora: dt.datetime) -> dt.date:
    """El ultimo dia que ya se puede leer entero."""
    return ahora.date() - dt.timedelta(days=0 if ahora.hour >= HORA_CIERRE else 1)


def cortes(dia: dt.date) -> list[dt.date]:
    """Hasta que dia leer: el mes en curso y, los primeros dias, tambien el mes anterior completo."""
    return ([dia.replace(day=1) - dt.timedelta(days=1)] if dia.day <= DIAS_MES_ANTERIOR else []) + [dia]


def leer_mes(consulta, hasta: dt.date) -> dict:
    """La fila del avance con lo acumulado hasta ese dia (hora de Peru). `consulta(modelo, dominio, grupos, sumas)`."""
    desde = hasta.replace(day=1)
    facturas = consulta("account.move", [
        ["state", "=", "posted"], ["move_type", "in", ["out_invoice", "out_refund", "in_invoice", "in_refund"]],
        ["invoice_date", ">=", desde.isoformat()], ["invoice_date", "<=", hasta.isoformat()],
    ], ["move_type"], ["amount_total_signed:sum"])
    por_tipo = {f["move_type"]: float(f["amount_total_signed:sum"] or 0) for f in facturas}
    # Las ventas de caja con boleta o factura ya estan arriba; aqui van solo las que no tienen (notas de venta). Odoo guarda en UTC.
    notas = consulta("pos.order", [
        ["state", "in", ["paid", "done"]], ["account_move", "=", False],
        ["date_order", ">=", f"{desde} 05:00:00"], ["date_order", "<", f"{hasta + dt.timedelta(days=1)} 05:00:00"],
    ], [], ["amount_total:sum"])
    ventas = por_tipo.get("out_invoice", 0) + por_tipo.get("out_refund", 0) + sum(float(n["amount_total:sum"] or 0) for n in notas)
    compras = -(por_tipo.get("in_invoice", 0) + por_tipo.get("in_refund", 0))  # Odoo las guarda en negativo
    if hasta.day >= 5 and (por_tipo.get("out_invoice", 0) <= 0 or compras <= 0):
        raise DatosIncompletos
    return {"mes": f"{hasta:%Y-%m}", "al_dia": hasta.isoformat(), "ventas": f"{max(0, ventas):.2f}", "compras": f"{max(0, compras):.2f}"}
