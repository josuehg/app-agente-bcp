"""
PDF de los pagos de la empresa: lo exigible, lo que viene, lo pagado y el calendario por mes. Lo manda el bot al grupo de pagos
los dias de pagos.DIAS_INFORME y con /reporte. Logica pura (sin streamlit ni gspread): los datos salen de pagos.preparar().
"""
from __future__ import annotations

import datetime as dt

import pandas as pd

import impuestos_mes
import pagos
from informe_diferencias import _MESES, _t

AZUL, ROJO, VERDE, GRIS = (31, 56, 100), (190, 30, 45), (30, 130, 60), (110, 110, 110)
MESES_CALENDARIO = 6


def generar_pdf(df: pd.DataFrame, generado: dt.datetime, avances: list[dict] | None = None) -> bytes:
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    hoy = generado.date()
    g = pagos.agrupar(df, hoy)
    desde = pagos.corte_anterior(hoy)
    pagados, sin_dia = pagos.pagados_desde(df, desde)
    negrita, encabezado = FontFace(emphasis="BOLD"), FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=AZUL)

    class Informe(FPDF):
        def footer(self):
            self.set_y(-10)
            self.set_font("Helvetica", "I", 7)
            self.set_text_color(*GRIS)
            self.cell(0, 4, _t("Sale de la hoja de pagos, no de SUNAT en vivo. No incluye intereses nuevos."), align="L")
            self.set_x(-40)
            self.cell(30, 4, _t(f"Página {self.page_no()}/{{nb}}"), align="R")

    pdf = Informe(orientation="P", unit="mm", format="A4")
    pdf.alias_nb_pages()
    pdf.set_margins(12, 12, 12)
    pdf.set_auto_page_break(True, margin=14)
    pdf.add_page()

    def titulo(texto: str) -> None:
        if pdf.will_page_break(24):  # que el titulo no quede solo al pie de la pagina
            pdf.add_page()
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(*AZUL)
        pdf.cell(0, 7, _t(texto), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0, 0, 0)

    def parrafo(texto: str) -> None:
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(0, 5, _t(texto), new_x="LMARGIN", new_y="NEXT")

    def tabla(cabecera, filas, anchos, alineado, total=None) -> None:
        pdf.set_font("Helvetica", "", 9)
        with pdf.table(col_widths=anchos, text_align=alineado, headings_style=encabezado, line_height=5.4) as t:
            for n, valores in enumerate([cabecera, *filas] + ([total] if total else [])):
                fila = t.row()
                ultimo = bool(total) and n == len(filas) + 1
                for v in valores:
                    fila.cell(_t(v), style=negrita if ultimo else None)

    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(*AZUL)
    pdf.cell(0, 9, "Pagos de la empresa", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(*GRIS)
    pdf.cell(0, 5, f"Al {generado:%d/%m/%Y}, {generado:%H:%M}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    cifras = [("Por pagar ya", g["ya"], ROJO), (f"Próximos {pagos.DIAS_DETALLE} días", g["proximos"], AZUL),
              ("Sin fecha confirmada", g["sin_fecha"], GRIS), (f"Pagado desde el {desde:%d/%m}", pagados, VERDE)]
    ancho, y0 = (210 - 24 - 3 * 3) / 4, pdf.get_y()
    for i, (rotulo, filas, color) in enumerate(cifras):
        x = 12 + i * (ancho + 3)
        pdf.set_fill_color(242, 245, 250)
        pdf.rect(x, y0, ancho, 20, style="F")
        for dy, letra, tamano, tinta, texto in ((1.5, "", 8, GRIS, rotulo), (6.5, "B", 13, color, f"S/ {pagos.suma(filas):,.2f}"),
                                                (13.5, "", 7.5, GRIS, pagos.cuantos(filas))):
            pdf.set_xy(x + 2, y0 + dy)
            pdf.set_font("Helvetica", letra, tamano)
            pdf.set_text_color(*tinta)
            pdf.cell(ancho - 4, 5, _t(texto))
    pdf.set_xy(12, y0 + 21)

    for nombre, clave, vacio in (("Por pagar ya", "ya", "Nada exigible ni vencido en la hoja."),
                                 (f"Vence en los próximos {pagos.DIAS_DETALLE} días", "proximos", "No vence nada en este plazo."),
                                 ("Sin fecha confirmada", "sin_fecha", "")):
        filas = g[clave]
        if not filas and not vacio:
            continue
        titulo(nombre)
        if not filas:
            parrafo(vacio)
            continue
        tabla(("Concepto", "Vence", "Nota", "Monto"),
              [(f["concepto"], pagos.fecha_corta(f), f["nota"], pagos.soles(f["monto_num"])) for f in filas],
              (62, 26, 66, 32), ("LEFT", "LEFT", "LEFT", "RIGHT"), ("Total", "", "", pagos.soles(pagos.suma(filas))))

    titulo(f"Pagado desde el {desde:%d/%m/%Y}")
    if pagados:
        tabla(("Concepto", "Anotado", "Por", "Monto"),
              [(f["concepto"], f"{f['pago_fecha']:%d/%m/%Y}", f["pagado_por"], pagos.soles(f["monto_num"])) for f in pagados],
              (80, 26, 48, 32), ("LEFT", "LEFT", "LEFT", "RIGHT"), ("Total", "", "", pagos.soles(pagos.suma(pagados))))
    else:
        parrafo("No se anotó ningún pago en este periodo.")
    if sin_dia:
        parrafo(f"Además hay {sin_dia} marcados como pagados en la hoja sin la fecha del pago; no se cuentan aquí.")

    meses = pagos.por_mes(g["proximos"] + g["despues"])
    if meses:
        titulo("Calendario de lo que viene")
        filas = [(f"{_MESES[m - 1].capitalize()} {a}", pagos.cuantos(fs), pagos.soles(pagos.suma(fs))) for (a, m), fs in meses[:MESES_CALENDARIO]]
        tabla(("Mes", "Pagos", "Monto"), filas, (70, 84, 32), ("LEFT", "LEFT", "RIGHT"))
        resto = [f for _, fs in meses[MESES_CALENDARIO:] for f in fs]
        if resto:
            parrafo(f"Después de esos meses quedan {pagos.soles(pagos.suma(resto))} en {len(resto)} pagos, "
                    f"hasta el {max(f['vence_fecha'] for f in resto):%d/%m/%Y}.")
        parrafo("Solo cuenta lo anotado en la hoja: los impuestos de cada mes se suman cuando se agregan.")

    for avance in avances or []:
        e, s = impuestos_mes.estimar(avance), lambda x: f"S/ {x:,.2f}"
        pdf.add_page()
        titulo(f"Impuestos de {e['mes']}: estimado")
        parrafo("No está sumado en lo pendiente de la primera página.")
        columnas = [(f"Al {avance['dia']:%d/%m/%Y}", avance["ventas"], e["hoy"])]
        if not e["cerrado"]:
            columnas.append(("Al cierre, sin comprar más", e["ventas_cierre"], e["cierre"]))
        n = len(columnas)
        tabla(("", *(c[0] for c in columnas)),
              [("Ventas con IGV", *(s(c[1]) for c in columnas)), ("Compras con IGV", *(s(avance["compras"]) for _ in columnas)),
               ("IGV por pagar", *(impuestos_mes.texto_igv(c[2]["igv"]) for c in columnas)),
               ("Renta (1% de las ventas sin IGV)", *(s(c[2]["renta"]) for c in columnas))],
              (62, *([124 / n] * n)), ("LEFT", *(["RIGHT"] * n)), ("Total estimado", *(s(c[2]["total"]) for c in columnas)))
        titulo("Pagos que se generan" + ("" if e["cerrado"] else " si no se compra más"))
        (igv, renta), dia = impuestos_mes.pagos_del_mes(e), impuestos_mes.dia_largo(e["vence"])
        tabla(("Pago", "Último día", "Monto"), [(f"IGV de {e['mes']}", dia, s(igv)), (f"Renta de {e['mes']}", dia, s(renta))],
              (76, 70, 40), ("LEFT", "LEFT", "RIGHT"), ("Total", "", s(igv + renta)))
        if not e["cerrado"]:
            parrafo("El cierre supone que las ventas siguen al mismo ritmo diario.")
            if len(e["escenarios"]) > 1:
                titulo("Si se compra más mercadería antes del cierre")
                tabla(("Compra adicional", "IGV", "Renta", "Sale en total"),
                      [(s(x["compra"]), s(x["igv"]), s(x["renta"]), s(x["sale"])) for x in e["escenarios"]],
                      (50, 42, 42, 52), ("RIGHT",) * 4)
                parrafo("«Sale en total» suma la compra, el IGV y la renta.")
        titulo("Para decidir")
        for nota in impuestos_mes.notas(avance):
            parrafo(f"- {nota}")
    return bytes(pdf.output())


def texto(df: pd.DataFrame, hoy: dt.date, avances: list[dict] | None = None) -> str:
    """El mensaje que acompana al PDF."""
    g = pagos.agrupar(df, hoy)
    return "\n".join([f"📄 <b>Reporte de pagos</b> al {hoy:%d/%m/%Y}",
                      f"🔴 Por pagar ya: <b>{pagos.total(g['ya'])}</b>",
                      f"🟡 Próximos {pagos.DIAS_DETALLE} días: <b>{pagos.total(g['proximos'])}</b>",
                      f"⚪ Sin fecha: <b>{pagos.total(g['sin_fecha'])}</b>",
                      *(impuestos_mes.linea(a) for a in avances or [])])
