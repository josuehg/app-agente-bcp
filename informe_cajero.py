"""
Hoja de control de un CAJERO para revisar y firmar: una tabla dia por dia con sus turnos (apertura, cierre, diferencia, entrega de
caja, operaciones y estado), con sus totales y el espacio para la firma. La usan el Dashboard y el comando /hoja del bot.

Es un documento para ENTREGAR al trabajador: no lleva los motivos ni quien autorizo (eso es de uso interno, ver informe_diferencias).
Logica pura (sin streamlit ni gspread) para poder probarla sin conexion.

Que se le carga: el corte (Apertura -> Cierre) a quien ABRIO el turno; la entrega de caja (Cierre -> siguiente Apertura) a quien CERRO.
"""
from __future__ import annotations

import datetime as dt
import unicodedata

import pandas as pd

from cuadre import (
    DEC_AUTORIZADA, DEC_OBSERVACION, DEC_PENDIENTE, DEC_RECHAZADA, UMBRAL_VERDE, calcular_cortes, calcular_saltos,
    estado_decision, marcar_autorizados,
)
from informe_diferencias import _soles, _t, _DIAS

COLUMNAS_HOJA = [
    "fecha", "local", "turno", "rol", "hora_apertura", "apertura", "hora_cierre", "cierre", "diferencia", "entrega",
    "operaciones", "estado", "dif_estado", "ent_estado",
]
CUADRA, SIN_CIERRE = "Cuadra", "Sin cierre"
AUTORIZADA, PENDIENTE, OBSERVACION, RECHAZADA = DEC_AUTORIZADA, DEC_PENDIENTE, DEC_OBSERVACION, DEC_RECHAZADA
SIN_AUTORIZAR = (RECHAZADA, OBSERVACION, PENDIENTE)  # en este orden manda en el estado del turno


def _n(texto) -> str:
    """Nombre comparable: sin acentos, sin mayusculas ni espacios de mas."""
    s = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).lower().split())


def nombres_de(registros: pd.DataFrame) -> list[str]:
    """Los nombres que aparecen en los registros (uno por persona, sin repetidos por mayusculas o acentos)."""
    if registros is None or registros.empty or "nombre" not in registros.columns:
        return []
    vistos: dict[str, str] = {}
    for x in registros["nombre"].dropna().astype(str):
        x = " ".join(x.split())
        if x:
            vistos.setdefault(_n(x), x)
    return sorted(vistos.values(), key=_n)


def buscar_cajero(texto: str, nombres) -> list[str]:
    """Los nombres que se parecen a lo escrito (sin acentos ni mayusculas; vale una parte del nombre). Si el texto es
    exactamente un nombre, solo ese."""
    q = _n(texto)
    if not q:
        return []
    exactos = [x for x in nombres if _n(x) == q]
    return exactos or [x for x in nombres if q in _n(x)]


def _estado_componente(valor, autorizado, rechazada: bool = False) -> str:
    if valor is None or pd.isna(valor) or abs(float(valor)) <= UMBRAL_VERDE:
        return ""
    return estado_decision(valor, bool(autorizado), rechazada)


def hoja_cajero(registros: pd.DataFrame, ajustes, persona: str, desde: dt.date, hasta: dt.date,
                rechazadas: set | None = None) -> pd.DataFrame:
    """Una fila por turno (corte) en que `persona` abrio o cerro, entre `desde` y `hasta`, de todos los locales."""
    vacia = pd.DataFrame(columns=COLUMNAS_HOJA)
    if registros is None or registros.empty or not str(persona).strip():
        return vacia
    quien = _n(persona)
    rechazadas = rechazadas or set()
    reg = registros[(registros["fecha"] >= desde) & (registros["fecha"] <= hasta)]
    cortes, saltos = marcar_autorizados(
        calcular_cortes(reg, ["local", "fecha", "turno"]), calcular_saltos(registros), ajustes
    )
    if cortes.empty:
        return vacia
    ops = {}
    if "num_operaciones" in registros.columns:
        ops = pd.to_numeric(registros["num_operaciones"], errors="coerce").groupby(registros["id"].astype(str)).last().to_dict()
    salto_por_cierre = {}
    if saltos is not None and not saltos.empty:
        salto_por_cierre = {str(s["id_cierre"]): s for _, s in saltos.iterrows() if str(s.get("id_cierre", ""))}
    filas = []
    for _, c in cortes.iterrows():
        abrio, cerro = _n(c["nombre"]) == quien, _n(c["nombre_cierre"]) == quien
        if not (abrio or cerro):
            continue
        id_cierre = str(c.get("id_cierre", "") or "")
        con_cierre = bool(str(c["hora_cierre"] or "").strip()) and pd.notna(c["cierre"])
        if abrio and cerro:
            rol = "Abrió y cerró"
        elif abrio:
            rol = f"Abrió; cerró {c['nombre_cierre'] or '—'}"
        else:
            rol = f"Cerró (abrió {c['nombre'] or '—'})"
        dif = float(c["diferencia"]) if abrio and con_cierre and pd.notna(c["diferencia"]) else float("nan")
        salto = salto_por_cierre.get(id_cierre) if (cerro and id_cierre) else None
        ent = float(salto["diferencia"]) if salto is not None and pd.notna(salto["diferencia"]) else float("nan")
        dif_estado = _estado_componente(dif, c["_autorizado"], ("Corte", id_cierre) in rechazadas)
        ent_estado = (_estado_componente(ent, salto["_autorizado"], ("Entrega de caja", id_cierre) in rechazadas)
                      if salto is not None else "")
        if not con_cierre:
            estado = SIN_CIERRE
        elif any(x in SIN_AUTORIZAR for x in (dif_estado, ent_estado)):
            estado = next(x for x in SIN_AUTORIZAR if x in (dif_estado, ent_estado))
        elif AUTORIZADA in (dif_estado, ent_estado):
            estado = AUTORIZADA
        else:
            estado = CUADRA
        filas.append({
            "fecha": c["fecha"], "local": c["local"], "turno": c["turno"], "rol": rol,
            "hora_apertura": str(c["hora_apertura"] or ""), "apertura": c["apertura"],
            "hora_cierre": str(c["hora_cierre"] or ""), "cierre": c["cierre"] if con_cierre else float("nan"),
            "diferencia": dif, "entrega": ent,
            "operaciones": float(ops.get(id_cierre, float("nan"))) if abrio and id_cierre else float("nan"),
            "estado": estado, "dif_estado": dif_estado, "ent_estado": ent_estado,
        })
    if not filas:
        return vacia
    return pd.DataFrame(filas, columns=COLUMNAS_HOJA).sort_values(["fecha", "hora_apertura", "local"], kind="stable").reset_index(drop=True)


COLUMNAS_ENTREGAS = [
    "fecha_cierre", "local", "turno_cierre", "hora_cierre", "nombre_cierre", "cierre", "fecha_apertura", "turno_apertura",
    "hora_apertura", "nombre_apertura", "apertura", "diferencia", "a_cargo", "rol", "estado",
]


def entregas_cajero(registros: pd.DataFrame, ajustes, persona: str, desde: dt.date, hasta: dt.date,
                    rechazadas: set | None = None) -> pd.DataFrame:
    """Las ENTREGAS DE CAJA con diferencia (de mas de S/ UMBRAL_VERDE) entre el Cierre de un turno y la siguiente Apertura en las que
    `persona` cerro (le toca a ella) o abrio (recibio la caja; la diferencia es de quien cerro). Por la fecha del Cierre."""
    vacia = pd.DataFrame(columns=COLUMNAS_ENTREGAS)
    if registros is None or registros.empty or not str(persona).strip():
        return vacia
    quien = _n(persona)
    reg = registros[(registros["fecha"] >= desde) & (registros["fecha"] <= hasta)]
    _, saltos = marcar_autorizados(calcular_cortes(reg, ["local", "fecha", "turno"]), calcular_saltos(registros), ajustes)
    if saltos is None or saltos.empty:
        return vacia
    filas = []
    for _, s in saltos.iterrows():
        d = s["diferencia"]
        if pd.isna(d) or abs(float(d)) <= UMBRAL_VERDE or not (desde <= s["fecha_cierre"] <= hasta):
            continue
        cerro, abrio = _n(s["nombre_cierre"]) == quien, _n(s["nombre_apertura"]) == quien
        if not (cerro or abrio):
            continue
        cierra = str(s["nombre_cierre"] or "").strip() or "—"
        filas.append({
            "fecha_cierre": s["fecha_cierre"], "local": s["local"], "turno_cierre": s["turno_cierre"], "hora_cierre": str(s["hora_cierre"] or ""),
            "nombre_cierre": cierra, "cierre": s["cierre"], "fecha_apertura": s["fecha_apertura"], "turno_apertura": s["turno_apertura"],
            "hora_apertura": str(s["hora_apertura"] or ""), "nombre_apertura": str(s["nombre_apertura"] or "").strip() or "—",
            "apertura": s["apertura"], "diferencia": float(d), "a_cargo": cierra,
            "rol": "Cerró: a su cargo" if cerro else f"Recibió la caja: a cargo de {cierra}",
            "estado": estado_decision(d, bool(s["_autorizado"]), ("Entrega de caja", str(s.get("id_cierre", ""))) in (rechazadas or set())),
        })
    if not filas:
        return vacia
    return pd.DataFrame(filas, columns=COLUMNAS_ENTREGAS).sort_values(["fecha_cierre", "hora_cierre", "local"], kind="stable").reset_index(drop=True)


def totales_hoja(tabla: pd.DataFrame) -> dict:
    """Dias y turnos trabajados, operaciones y las diferencias de mas de S/ UMBRAL_VERDE: pendientes (faltantes y sobrantes)
    y ya autorizadas."""
    t = {"dias": 0, "turnos": 0, "operaciones": 0, "observacion": 0, "rechazadas": 0, "pendientes": 0, "faltantes": 0.0, "sobrantes": 0.0, "autorizadas": 0, "monto_autorizado": 0.0}
    if tabla is None or tabla.empty:
        return t
    t["dias"], t["turnos"] = int(tabla["fecha"].nunique()), int(len(tabla))
    t["operaciones"] = int(tabla["operaciones"].fillna(0).sum())
    for valor, est in (("diferencia", "dif_estado"), ("entrega", "ent_estado")):
        pend = tabla.loc[tabla[est].isin(SIN_AUTORIZAR), valor]   # "pendientes" = todo lo que no esta autorizado
        t["observacion"] += int((tabla[est] == OBSERVACION).sum())
        t["rechazadas"] += int((tabla[est] == RECHAZADA).sum())
        aut = tabla.loc[tabla[est] == AUTORIZADA, valor]
        t["pendientes"] += int(len(pend))
        t["faltantes"] += float(-pend[pend < 0].sum())
        t["sobrantes"] += float(pend[pend > 0].sum())
        t["autorizadas"] += int(len(aut))
        t["monto_autorizado"] += float(aut.sum())
    return t


def _detalle_estados(t: dict) -> str:
    """'En observación: 1 · Rechazadas: 2' (vacio si no hay)."""
    partes = [f"En observación: {t['observacion']}"] if t["observacion"] else []
    if t["rechazadas"]:
        partes.append(f"Rechazadas: {t['rechazadas']}")
    return " · ".join(partes)


def lineas_resumen(tabla: pd.DataFrame, entregas: pd.DataFrame | None, resumen: dict) -> list[tuple[str, str]]:
    """(dato, valor) del resumen del trabajador. `resumen` viene de reportes.resumen_trabajador()."""
    t = totales_hoja(tabla)
    meta = f"{resumen['meta_cumplida']} de {resumen['turnos_con_meta']} turnos" if resumen["turnos_con_meta"] else "sin meta"
    autorizadas = str(t["autorizadas"]) + (f" (S/ {_soles(t['monto_autorizado'], True)})" if t["autorizadas"] else "")
    lineas = [
        ("Días trabajados", f"{t['dias']} ({t['turnos']} turnos)"),
        ("Operaciones", f"{t['operaciones']:,}"),
        ("Meta de operaciones cumplida", meta),
        ("Encuestas llenadas", str(resumen["encuestas"])),
        (f"Incentivo a pagar ({resumen['incentivo_desde']:%d/%m} al {resumen['incentivo_hasta']:%d/%m})", f"S/ {_soles(resumen['incentivo'])}"),
        ("Diferencias sin autorizar", f"{t['pendientes']} (faltan S/ {_soles(t['faltantes'])}, sobran S/ {_soles(t['sobrantes'])})"),
        ("En observación", str(t["observacion"])),
        ("Rechazadas", str(t["rechazadas"])),
        ("Diferencias autorizadas", autorizadas),
        ("Entregas de caja con diferencia", str(0 if entregas is None else len(entregas))),
        ("A favor (repuesto)", f"S/ {_soles(resumen['a_favor'])}"),
        ("Descuento calculado (sujeto a revisión)", f"S/ {_soles(resumen['a_descontar'])}"),
    ]
    if resumen["items_grandes"]:
        lineas.append(("Diferencias grandes, se revisan aparte", str(resumen["items_grandes"])))
    return lineas


def texto_hoja(persona: str, titulo_periodo: str, tabla: pd.DataFrame, entregas: pd.DataFrame | None = None,
               resumen: dict | None = None) -> str:
    """El texto corto (HTML de Telegram, un dato por linea) que acompana al PDF cuando lo manda el bot."""
    import html

    t = totales_hoja(tabla)
    lineas = [f"📄 <b>Hoja de control de caja</b> — {html.escape(persona)}", f"📅 {html.escape(titulo_periodo)}"]
    if resumen is not None:
        return "\n".join(lineas + [f"• {html.escape(d)}: {html.escape(v)}" for d, v in lineas_resumen(tabla, entregas, resumen)])
    n_ent = 0 if entregas is None else int(len(entregas))
    if not t["turnos"] and not n_ent:
        return "\n".join(lineas + ["ℹ️ No tiene turnos en este periodo."])
    lineas += [f"🗓️ Días trabajados: {t['dias']} · Turnos: {t['turnos']}", f"🔢 Operaciones: {t['operaciones']:,}"]
    if t["pendientes"]:
        lineas += [f"🔴 Diferencias sin autorizar: {t['pendientes']}", f"📉 Faltantes: S/ {_soles(t['faltantes'])}", f"📈 Sobrantes: S/ {_soles(t['sobrantes'])}"]
        if _detalle_estados(t):
            lineas.append(f"📌 {_detalle_estados(t)}")
    else:
        lineas.append("✅ Sin diferencias pendientes")
    if t["autorizadas"]:
        lineas.append(f"🔷 Autorizadas: {t['autorizadas']}")
    if n_ent:
        lineas.append(f"🔁 Entregas de caja con diferencia (del Cierre a la siguiente Apertura): {n_ent}")
    return "\n".join(lineas)


def generar_hoja_pdf(tabla: pd.DataFrame, persona: str, desde: dt.date, hasta: dt.date, titulo_periodo: str,
                     generado: dt.datetime, entregas: pd.DataFrame | None = None, resumen: dict | None = None) -> bytes:
    """El PDF (horizontal, A4) para imprimir y firmar. `tabla` viene de hoja_cajero()."""
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    AZUL, ROJO, NARANJA, VERDE, GRIS = (31, 56, 100), (190, 30, 45), (200, 110, 0), (30, 130, 60), (110, 110, 110)
    ENCABEZADO = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=AZUL)

    class Hoja(FPDF):
        def footer(self):
            self.set_y(-10)
            self.set_font("Helvetica", "I", 7)
            self.set_text_color(*GRIS)
            self.cell(0, 4, _t(f"Hoja de control de caja - {persona} - {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"), align="L")
            self.set_x(-40)
            self.cell(30, 4, f"Página {self.page_no()}/{{nb}}", align="R")

    pdf = Hoja(orientation="L", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_margins(10, 10, 10)
    pdf.set_auto_page_break(True, margin=14)
    pdf.add_page()

    # Una sola hoja siempre que se pueda: con mas filas, filas y letra mas compactas
    n_filas = (0 if tabla is None else len(tabla)) + (0 if entregas is None else len(entregas))
    lh, fs = (4.6, 8) if n_filas <= 12 else ((4.0, 7.5) if n_filas <= 18 else (3.4, 7))

    pdf.set_font("Helvetica", "B", 17)
    pdf.set_text_color(*AZUL)
    pdf.cell(0, 8, _t("Hoja de control de caja"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(0, 0, 0)
    pdf.cell(0, 6, _t(f"Cajero: {persona}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 5, _t(f"{titulo_periodo}  ({desde:%d/%m/%Y} al {hasta:%d/%m/%Y})"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*GRIS)
    pdf.multi_cell(
        0, 4,
        _t(f"Generado el {generado:%d/%m/%Y %H:%M}. La diferencia de un turno se carga a quien lo abrió; la entrega de caja (del Cierre a la "
           f"siguiente Apertura), a quien cerró. Solo se marcan las de más de S/ {UMBRAL_VERDE:g}."),
        new_x="LMARGIN", new_y="NEXT",
    )
    pdf.ln(2)

    t = totales_hoja(tabla)
    entregas = pd.DataFrame(columns=COLUMNAS_ENTREGAS) if entregas is None else entregas
    if (tabla is None or tabla.empty) and entregas.empty:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*GRIS)
        pdf.cell(0, 8, _t("No hay turnos de este cajero en el periodo."), new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "", fs)
        with pdf.table(
            col_widths=(22, 30, 15, 38, 14, 24, 14, 24, 20, 22, 14, 28),
            text_align=("LEFT", "LEFT", "LEFT", "LEFT", "CENTER", "RIGHT", "CENTER", "RIGHT", "RIGHT", "RIGHT", "RIGHT", "CENTER"),
            headings_style=ENCABEZADO, line_height=lh,
        ) as tabla_pdf:
            fila = tabla_pdf.row()
            for h in ("Día", "Local", "Turno", "Rol", "Aper.", "Apertura S/", "Cierre", "Cierre S/", "Dif. S/", "Entrega S/", "Ops.", "Estado"):
                fila.cell(h)
            for _, r in tabla.iterrows():
                color_estado = {PENDIENTE: ROJO, RECHAZADA: ROJO, OBSERVACION: NARANJA, AUTORIZADA: (30, 90, 160),
                                SIN_CIERRE: NARANJA}.get(r["estado"], VERDE)
                fila = tabla_pdf.row()
                fila.cell(f"{_DIAS[r['fecha'].weekday()]} {r['fecha']:%d/%m}")
                fila.cell(_t(r["local"]))
                fila.cell(_t(r["turno"]))
                fila.cell(_t(r["rol"]))
                fila.cell(_t(r["hora_apertura"]))
                fila.cell(_soles(r["apertura"]) if pd.notna(r["apertura"]) else "-")
                fila.cell(_t(r["hora_cierre"]) or "-")
                fila.cell(_soles(r["cierre"]) if pd.notna(r["cierre"]) else "-")
                for valor, est in (("diferencia", "dif_estado"), ("entrega", "ent_estado")):
                    v = r[valor]
                    if pd.isna(v):
                        fila.cell("-")
                    else:
                        marca = r[est] in (*SIN_AUTORIZAR, AUTORIZADA)
                        fila.cell(_soles(v, True) + (" aut." if r[est] == AUTORIZADA else ""), style=FontFace(emphasis="BOLD" if marca else "", color=ROJO if r[est] in SIN_AUTORIZAR else (0, 0, 0)))
                fila.cell(f"{int(r['operaciones']):,}" if pd.notna(r["operaciones"]) else "-")
                fila.cell(_t(r["estado"]), style=FontFace(emphasis="BOLD", color=color_estado))

        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_text_color(0, 0, 0)
        linea_totales = (
            f"Días trabajados: {t['dias']}   ·   Turnos: {t['turnos']}   ·   Operaciones: {t['operaciones']:,}   ·   "
            f"Sin autorizar: {t['pendientes']}"
        )
        if t["pendientes"]:
            linea_totales += f" (faltantes S/ {_soles(t['faltantes'])}, sobrantes S/ {_soles(t['sobrantes'])})"
        if _detalle_estados(t):
            linea_totales += f"   ·   {_detalle_estados(t)}"
        linea_totales += f"   ·   Autorizadas: {t['autorizadas']}"
        pdf.cell(0, 5, _t(linea_totales), new_x="LMARGIN", new_y="NEXT")

    # --- entregas de caja con diferencia (del Cierre de un turno a la siguiente Apertura)
    if tabla is not None and not tabla.empty or not entregas.empty:
        if pdf.will_page_break(30):
            pdf.add_page()
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.set_text_color(*AZUL)
        pdf.cell(0, 6, _t("Entregas de caja con diferencia (del Cierre de un turno a la siguiente Apertura)"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        if entregas.empty:
            pdf.set_font("Helvetica", "", 8.5)
            pdf.set_text_color(*VERDE)
            pdf.cell(0, 5, _t("Sin diferencias en las entregas de caja de este periodo."), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font("Helvetica", "", fs)
            with pdf.table(
                col_widths=(20, 24, 50, 21, 50, 21, 18, 45, 24),
                text_align=("LEFT", "LEFT", "LEFT", "RIGHT", "LEFT", "RIGHT", "RIGHT", "LEFT", "CENTER"),
                headings_style=ENCABEZADO, line_height=lh,
            ) as tabla_ent:
                fila = tabla_ent.row()
                for h in ("Día del cierre", "Local", "Cierre (turno, hora, quién)", "Cierre S/", "Siguiente apertura (día, hora, quién)",
                          "Apertura S/", "Dif. S/", "A cargo de", "Estado"):
                    fila.cell(h)
                for _, r in entregas.iterrows():
                    fila = tabla_ent.row()
                    fila.cell(f"{_DIAS[r['fecha_cierre'].weekday()]} {r['fecha_cierre']:%d/%m}")
                    fila.cell(_t(r["local"]))
                    fila.cell(_t(f"{r['turno_cierre']} {r['hora_cierre']} · {r['nombre_cierre']}"))
                    fila.cell(_soles(r["cierre"]) if pd.notna(r["cierre"]) else "-")
                    fila.cell(_t(f"{r['fecha_apertura']:%d/%m} {r['hora_apertura']} · {r['nombre_apertura']}"))
                    fila.cell(_soles(r["apertura"]) if pd.notna(r["apertura"]) else "-")
                    color_ent = {PENDIENTE: ROJO, RECHAZADA: ROJO, OBSERVACION: NARANJA}.get(r["estado"], (30, 90, 160))
                    fila.cell(_soles(r["diferencia"], True), style=FontFace(emphasis="BOLD", color=color_ent))
                    fila.cell(_t(r["a_cargo"] + ("" if r["rol"].startswith("Cerró") else " (no es suyo)")))
                    fila.cell(_t(r["estado"]), style=FontFace(emphasis="BOLD", color=color_ent))

    # --- resumen del trabajador (no se parte entre hojas)
    if resumen is not None:
        datos = lineas_resumen(tabla, entregas, resumen)
        if pdf.will_page_break(10 + 4.6 * len(datos)):
            pdf.add_page()
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.set_text_color(*AZUL)
        pdf.cell(0, 6, _t("Resumen del periodo"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "", 8.5)
        with pdf.table(col_widths=(80, 60), width=140, align="LEFT", first_row_as_headings=False, line_height=4.6) as tabla_res:
            for dato, valor in datos:
                fila = tabla_res.row()
                fila.cell(_t(dato))
                fila.cell(_t(valor), style=FontFace(emphasis="BOLD"))

    # --- firmas (no se parten entre hojas)
    if pdf.will_page_break(34):
        pdf.add_page()
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*GRIS)
    pdf.multi_cell(0, 4.5, _t("Con mi firma confirmo que revisé este detalle de mis turnos del periodo indicado."), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(10)
    y = pdf.get_y()
    pdf.set_draw_color(0, 0, 0)
    pdf.set_text_color(0, 0, 0)
    for x, rotulo in ((10, f"Firma del trabajador: {persona}"), (155, "Revisado por (administración)")):
        pdf.line(x, y, x + 125, y)
        pdf.set_xy(x, y + 1)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(125, 4.5, _t(rotulo))
        pdf.set_xy(x, y + 7)
        pdf.cell(125, 4.5, _t("DNI: ____________________        Fecha: ____ / ____ / ________"))
    return bytes(pdf.output())
