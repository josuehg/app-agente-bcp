"""
pagos.py
--------
Pagos pendientes de la empresa (impuestos, cuotas, multas, alquileres...): logica pura, sin Google ni Telegram.

Los datos viven en un Google Sheet APARTE del de caja (ver sheets_utils.get_pagos_df) y solo se muestran en el grupo de
Telegram de TELEGRAM_PAGOS_CHAT_ID. Las filas las escribe una persona, asi que aqui se toleran fechas y montos escritos de
varias formas, y lo que no se entiende se AVISA en vez de esconderse.
"""

from __future__ import annotations

import datetime as dt
import html
import re

import pandas as pd

COLUMNAS = [
    "id",  # lo pone el bot si la fila se escribio a mano
    "concepto",
    "categoria",
    "monto",
    "vence",  # vacio = sin fecha todavia
    "estado",  # Por pagar ya | Pendiente | Pagado | Anulado
    "nota",
    "pagado_por",
    "fecha_pago",
    "ultimo_aviso",  # lo usa el bot para no repetir
]
YA, PENDIENTE, PAGADO, ANULADO = "Por pagar ya", "Pendiente", "Pagado", "Anulado"
CERRADOS = {"pagado", "pagada", "anulado", "anulada"}
DIAS_AVISO = (0, 3, 7)  # el mismo dia, 3 dias antes y 7 dias antes
DIAS_DETALLE = 45  # /deudas detalla lo que vence hasta aqui; el resto va sumado
MAX_BOTONES = 12


def leer_monto(valor) -> float | None:
    """'S/ 1,234.50', '1.234,50', '300' -> numero. None si no se entiende."""
    texto = re.sub(r"(?i)s/\.?|\s", "", str(valor if valor is not None else ""))
    if not re.fullmatch(r"\d[\d.,]*", texto):
        return None
    corte = max(texto.rfind("."), texto.rfind(","))
    # Con 1 o 2 cifras despues del ultimo separador son centimos; con 3, el separador es de miles.
    if corte >= 0 and len(texto) - corte - 1 in (1, 2):
        entero, decimales = texto[:corte], texto[corte + 1:]
    else:
        entero, decimales = texto, "0"
    return float(f"{re.sub(r'[.,]', '', entero) or '0'}.{decimales}")


def leer_fecha(valor) -> dt.date | None:
    texto = str(valor if valor is not None else "").strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(texto, formato).date()
        except ValueError:
            pass
    return None


def preparar(filas: list[dict]) -> pd.DataFrame:
    """La hoja como tabla: `monto_num`, `vence_fecha` y `abierto` se calculan; lo escrito se conserva."""
    df = pd.DataFrame(filas, columns=COLUMNAS).fillna("").astype(str).apply(lambda c: c.str.strip())
    df = df[df["concepto"] != ""].reset_index(drop=True)
    df["monto_num"] = pd.Series([leer_monto(v) for v in df["monto"]], index=df.index, dtype=object)
    df["vence_fecha"] = pd.Series([leer_fecha(v) for v in df["vence"]], index=df.index, dtype=object)
    df["abierto"] = ~df["estado"].str.lower().isin(CERRADOS)  # un estado raro cuenta como pendiente: es mejor avisar de mas
    return df


def abiertos(df: pd.DataFrame) -> list[dict]:
    """Los pagos sin cerrar: primero lo exigible, luego por fecha y al final lo que no tiene fecha."""
    filas = df[df["abierto"]].to_dict("records") if not df.empty else []
    return sorted(filas, key=lambda f: (not es_ya(f), f["vence_fecha"] or dt.date.max, f["concepto"]))


def es_ya(f: dict) -> bool:
    return f["estado"].lower() == YA.lower()


def soles(monto) -> str:
    return "monto por confirmar" if monto is None else f"S/ {monto:,.2f}"


def _total(filas: list[dict]) -> str:
    texto = soles(sum(f["monto_num"] or 0 for f in filas))
    return texto + (" + montos por confirmar" if any(f["monto_num"] is None for f in filas) else "")


def cuando(f: dict, hoy: dt.date) -> str:
    vence = f["vence_fecha"]
    if vence is None:
        if f["vence"]:
            return f"⚠️ no entiendo la fecha «{f['vence']}»"
        return "exigible" if es_ya(f) else "fecha por confirmar"
    dias = (vence - hoy).days
    if dias < 0:
        return f"venció el {vence:%d/%m/%Y}"
    return f"{vence:%d/%m/%Y}, " + {0: "vence HOY", 1: "mañana"}.get(dias, f"en {dias} días")


def _linea(f: dict, hoy: dt.date) -> str:
    texto = f"• <b>{html.escape(f['concepto'])}</b>: {soles(f['monto_num'])}\n   {html.escape(cuando(f, hoy))}"
    return texto + (f"\n   <i>{html.escape(f['nota'])}</i>" if f["nota"] else "")


def marca_de_aviso(f: dict, hoy: dt.date) -> str:
    """Que aviso le toca hoy ('' = ninguno). Se compara con `ultimo_aviso`: si es distinta, se avisa. Lleva la fecha de
    vencimiento, para que al cambiarla los avisos empiecen de nuevo; y como es un tramo y no un dia exacto, si el bot
    estuvo apagado el aviso sale al volver."""
    vence = f["vence_fecha"]
    if es_ya(f) or vence is None:
        anio, semana, _ = hoy.isocalendar()
        return f"semana {anio}-{semana:02d}"
    dias = (vence - hoy).days
    if dias < 0:  # vencido: al dia siguiente y luego cada semana
        return f"{vence} vencido {(-dias - 1) // 7}"
    tramo = next((d for d in DIAS_AVISO if dias <= d), None)
    return "" if tramo is None else f"{vence} faltan {tramo}"


def por_avisar(df: pd.DataFrame, hoy: dt.date) -> list[tuple[dict, str]]:
    return [(f, m) for f in abiertos(df) if (m := marca_de_aviso(f, hoy)) and m != f["ultimo_aviso"]]


def texto_aviso(filas: list[dict], hoy: dt.date) -> str:
    return "\n".join(["🔔 <b>Pagos por atender</b>", *(_linea(f, hoy) for f in filas), "", f"Suman: <b>{_total(filas)}</b>",
                      "Cuando pagues uno, toca su botón. /deudas muestra todo."])


def texto_deudas(df: pd.DataFrame, hoy: dt.date) -> tuple[str, list[dict]]:
    """El estado de cuenta y los pagos que muestra en detalle (para ponerles boton)."""
    todos = abiertos(df)
    if not todos:
        return "✅ No hay pagos pendientes en la hoja.", []
    limite = hoy + dt.timedelta(days=DIAS_DETALLE)
    ya = [f for f in todos if es_ya(f) or (f["vence_fecha"] and f["vence_fecha"] < hoy)]
    resto = [f for f in todos if f not in ya]
    proximos = [f for f in resto if f["vence_fecha"] and f["vence_fecha"] <= limite]
    sin_fecha = [f for f in resto if not f["vence_fecha"]]
    despues = [f for f in resto if f["vence_fecha"] and f["vence_fecha"] > limite]
    partes = [f"📋 <b>Estado de cuenta</b> al {hoy:%d/%m/%Y}"]
    for titulo, filas in (("🔴 Por pagar ya", ya), (f"🟡 Próximos {DIAS_DETALLE} días", proximos), ("⚪ Sin fecha", sin_fecha)):
        if filas:
            partes.append(f"\n<b>{titulo}: {_total(filas)}</b>\n" + "\n".join(_linea(f, hoy) for f in filas))
    if despues:
        partes.append(f"\n🗓 <b>Más adelante: {_total(despues)}</b> en {len(despues)} pagos, "
                      f"hasta el {max(f['vence_fecha'] for f in despues):%d/%m/%Y}")
    partes.append("\n<i>Sale de la hoja de pagos, no de SUNAT en vivo. No incluye intereses nuevos.</i>")
    return "\n".join(partes), ya + proximos + sin_fecha


# ---------------------------------------------------------------------
# Botones: pag|<id> marca pagado; dsh|<y o p>|<id> lo deshace y vuelve al estado que tenia
# ---------------------------------------------------------------------
def _corto(texto: str) -> str:
    return texto if len(texto) <= 40 else texto[:39] + "…"


def boton_pagar(f: dict) -> dict:
    return {"text": f"✅ Pagado: {_corto(f['concepto'])}", "callback_data": f"pag|{f['id']}"}


def boton_deshacer(f: dict) -> dict:
    return {"text": f"↩️ Deshacer: {_corto(f['concepto'])}", "callback_data": f"dsh|{'y' if es_ya(f) else 'p'}|{f['id']}"}


def teclado(filas: list[dict]) -> dict | None:
    botones = [[boton_pagar(f)] for f in filas if f["id"]][:MAX_BOTONES]
    return {"inline_keyboard": botones} if botones else None


def partes_del_boton(data) -> tuple[str, str, str]:
    """(accion, estado al que vuelve, id); vacios si el boton no es de pagos."""
    p = str(data or "").split("|")
    if p[0] == "pag" and len(p) == 2 and p[1]:
        return "pag", "", p[1]
    if p[0] == "dsh" and len(p) == 3 and p[1] in ("y", "p") and p[2]:
        return "dsh", YA if p[1] == "y" else PENDIENTE, p[2]
    return "", "", ""


def cambiar_boton(marcado: dict | None, data: str, nuevo: dict) -> dict:
    """El mismo teclado del mensaje, con el boton tocado reemplazado."""
    filas = (marcado or {}).get("inline_keyboard") or []
    return {"inline_keyboard": [[nuevo if b.get("callback_data") == data else b for b in fila] for fila in filas]}
