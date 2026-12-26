"""
reportes.py
------------
Los reportes que el bot de Telegram manda cuando le escriben un comando (/fondo, /corte,
/encuestas, /operaciones, /solicitudes, /diferencias).

Igual que cuadre.py, NO importa streamlit ni gspread: recibe DataFrames ya leidos (los mismos
que usa el Dashboard) y devuelve texto en HTML de Telegram (solo <b>, <i> y <code>). Asi se
puede probar con pytest sin credenciales. El texto escrito por personas (nombres,
observaciones) siempre se escapa.
"""

from __future__ import annotations

import html
import unicodedata
from datetime import date, timedelta

import pandas as pd

from cuadre import (
    conteos_emergencia,
    diferencia_emergencia,
    CICLO_POR_DEFECTO,
    ciclo_cerrado,
    ciclo_en_curso,
    dias_para_corte,
    etiqueta_grupo_ciclo,
    fecha_pago,
    normalizar_ciclo,
    ESTADO_NO_SE_ABONA,
    ESTADO_PENDIENTE_PAGO,
    UMBRAL_ALERTA_DIFERENCIA,
    UMBRAL_VERDE,
    calcular_cortes,
    calcular_saltos,
    con_conformidad,
    con_estado_nota,
    creditos_repuso,
    estado_nota,
    estado_parcial,
    items_ticket,
    marcar_autorizados,
    minutos_entre,
    nota_vigente,
    operaciones_por_turno,
    politica_sucursal,
    solicitudes_activas,
    texto_espera,
    totales_ticket,
    etiqueta_gravedad,
    etiqueta_tipo_incidencia,
    incidencias_abiertas,
    patrones_en_items,
    MINIMO_PATRON,
)

_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
          "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

AYUDA = (
    "🤖 <b>Bot del Agente BCP</b>\n"
    "Escríbeme un comando y te respondo al instante.\n"
    "👉 Toca cualquier comando azul para usarlo.\n"
    "\n"
    "📊 <b>¿Cómo van los locales?</b>\n"
    "/fondo\n"
    "   💵 Cuánto hay en efectivo, tarjeta y total en cada local\n"
    "/corte\n"
    "   ✂️ El último corte cerrado: Apertura, Cierre, diferencia y operaciones\n"
    "/operaciones\n"
    "   📈 Operaciones de hoy y del mes, y si se cumplió la meta\n"
    "/resumen\n"
    "   🌙 El resumen del día completo (solo sale cuando lo pides)\n"
    "\n"
    "🏆 <b>Equipo</b>\n"
    "/ranking\n"
    "   🏅 Ranking de trabajadores por operaciones, con turnos, meta, encuestas y diferencias\n"
    "\n"
    "⚠️ <b>¿Hay algo que revisar?</b>\n"
    "/sucursales\n"
    "   🏪 Balance por sucursal: faltantes, sobrantes, lo autorizado y el descuento según la política\n"
    "/liquidacion\n"
    "   🧾 Liquidación de cada trabajador: faltantes, a descontar, incentivos, operaciones y metas "
    "(con <code>ciclo</code>: la definitiva del ciclo de descuentos que acaba de cerrar, con lo que sigue sin autorizar; cada trabajador va con su ciclo)\n"
    "/diferencias\n"
    "   🔎 Diferencias de más de S/ {umbral:g} que todavía NO están autorizadas (últimos 7 días)\n"
    "/pendientes\n"
    "   📋 Diferencias abiertas (ni autorizadas ni rechazadas) de los últimos 7 días, cada una con sus botones "
    "(ej. <code>/pendientes 30</code>, <code>/pendientes ana</code>)\n"
    "/pdfdif\n"
    "   📄 PDF con las diferencias rojas de todas las sucursales (por defecto, las del ciclo en curso)\n"
    "/difdia\n"
    "   📅 Diferencias por día y por cajero (por defecto, los últimos 7 días)\n"
    "/hoja\n"
    "   ✍️ Hoja de un cajero para imprimir y firmar: sus turnos día por día (ej. <code>/hoja ana</code>, <code>/hoja ana anterior</code>)\n"
    "/patrones\n"
    "   🔎 Quién acumula diferencias sin autorizar o repite el mismo monto (últimos 14 días)\n"
    "/solicitudes\n"
    "   📨 Pedidos de efectivo o saldo que están esperando\n"
    "/incidencias\n"
    "   🛠️ Fallas abiertas de internet, cargador o equipo, y cómo van con BCP\n"
    "\n"
    "⭐ <b>Encuestas</b>\n"
    "/encuestas\n"
    "   📋 Encuestas del mes, cuántas se pagaron y la nota NPS de cada local\n"
    "\n"
    "💡 <b>Trucos</b>\n"
    "• Para ver un solo local, agrega su nombre (toca el ejemplo para copiarlo):\n"
    "   <code>/corte colon</code>\n"
    "   <code>/fondo zol</code>\n"
    "• Para ver más días:\n"
    "   <code>/diferencias 30</code>\n"
    "• Para incluir también las ya autorizadas:\n"
    "   <code>/diferencias todas</code>\n"
    "• El PDF de diferencias del mes pasado, de la semana, con las autorizadas o de un solo local:\n"
    "   <code>/pdfdif ciclo</code> (el ciclo de descuentos ya cerrado)\n"
    "   <code>/pdfdif anterior</code>\n"
    "   <code>/pdfdif semana</code>\n"
    "   <code>/pdfdif todas</code>\n"
    "   <code>/pdfdif anterior colon</code>\n"
    "• Las diferencias por día de un cajero, de un local o de otro período:\n"
    "   <code>/difdia ana</code>\n"
    "   <code>/difdia ciclo</code>\n"
    "   <code>/difdia mes colon todas</code>\n"
    "• La liquidación de un trabajador o de un local:\n"
    "   <code>/liquidacion ana</code>\n"
    "   <code>/liquidacion ciclo colon</code>\n"
    "   (cada trabajador va con SU ciclo: se fija en Dashboard → Personal)\n"
    "• Balance de otro período (hoy, semana, mes o anterior):\n"
    "   <code>/sucursales anterior</code>\n"
    "• Ranking de otro período (hoy, semana, mes o anterior):\n"
    "   <code>/ranking semana</code>\n"
    "   <code>/ranking anterior colon</code>\n"
    "\n"
    "🔔 Además te aviso solo: diferencias grandes, pedidos y fallas nuevos (un solo aviso al crearse; si siguen sin cambiar de estado, te los recuerdo cada 24 h), "
    "turnos sin cerrar y, el día de corte de cada trabajador, su hoja individual en PDF.\n"
    "✅ Si tu id de usuario está en la lista de autorizadores, las alertas de diferencias traen botones para <b>autorizar</b> o "
    "<b>rechazar</b> sin entrar al Dashboard. Escribe /id para ver tu id.\n"
    "🆔 /id — tu número de chat y tu id de usuario"
)


# ---------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------
def esc(texto) -> str:
    return html.escape(str(texto if texto is not None else ""), quote=False)


def soles(x) -> str:
    return f"S/ {float(x):,.2f}"


def _num(x, defecto: float = 0.0) -> float:
    v = pd.to_numeric(x, errors="coerce")
    return defecto if pd.isna(v) else float(v)


def _quitar_acentos(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(t)) if unicodedata.category(c) != "Mn")


def _clave(t: str) -> str:
    return "".join(c for c in _quitar_acentos(t).lower() if c.isalnum())


def buscar_locales(texto: str, locales) -> list[str]:
    """Locales cuyo nombre contiene el texto (sin importar mayusculas ni acentos). Texto vacio
    = todos."""
    locales = sorted({str(x) for x in locales})
    clave = _clave(texto)
    if not clave:
        return locales
    return [x for x in locales if clave in _clave(x)]


def _hhmm(ts) -> str:
    t = pd.to_datetime(ts, errors="coerce")
    return "" if pd.isna(t) else t.strftime("%H:%M")


def _dm(f) -> str:
    try:
        return f"{f:%d/%m}"
    except (TypeError, ValueError):
        return str(f)


def partir_mensaje(texto: str, limite: int = 3800) -> list[str]:
    """Telegram acepta ~4096 caracteres por mensaje: se parte en los saltos de linea."""
    if len(texto) <= limite:
        return [texto]
    partes, actual = [], ""
    for linea in texto.split("\n"):
        while len(linea) > limite:  # una sola linea gigante: se corta a la fuerza
            if actual:
                partes.append(actual)
                actual = ""
            partes.append(linea[:limite])
            linea = linea[limite:]
        if len(actual) + len(linea) + 1 > limite:
            partes.append(actual)
            actual = linea
        else:
            actual = f"{actual}\n{linea}" if actual else linea
    if actual:
        partes.append(actual)
    return partes


def _con_signo(x) -> str:
    """+12.50 / -20.00; un cero (o casi) se muestra como 0.00."""
    x = float(x)
    return "0.00" if abs(x) < 0.005 else f"{x:+,.2f}"


def _montos(ef, ta, total) -> list[str]:
    """Cada monto en su propia linea (se lee mejor en el celular)."""
    return [f"💵 Efectivo: {soles(ef)}", f"💳 Tarjeta: {soles(ta)}", f"💰 Total: {soles(total)}"]


# ---------------------------------------------------------------------
# /fondo: lo mismo que "Alertas de fondo" del Dashboard
# ---------------------------------------------------------------------
def reporte_fondo(registros: pd.DataFrame, config: pd.DataFrame, hoy: date, local_filtro: str = "") -> str:
    if registros is None or registros.empty:
        return "Todavía no hay registros."
    minimos = {}
    if config is not None and not config.empty:
        minimos = {str(r["local"]): _num(r["fondo_minimo"]) for _, r in config.iterrows()}
    emergencias = {}
    if config is not None and "caja_emergencia" in config.columns:
        emergencias = {str(r["local"]): _num(r["caja_emergencia"]) for _, r in config.iterrows() if _num(r["caja_emergencia"]) > 0}
    conteos = conteos_emergencia(registros) if emergencias else None
    ultimos = registros.sort_values("timestamp").groupby("local").tail(1).set_index("local")
    elegidos = buscar_locales(local_filtro, ultimos.index)
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."

    filas = []
    for local in elegidos:
        r = ultimos.loc[local]
        total = _num(r["total"])
        minimo = minimos.get(local, 0.0)
        bajo = minimo > 0 and total < minimo
        cuando = f"{r['tipo']} {_hhmm(r['timestamp'])}" + ("" if r["fecha"] == hoy else f" del {_dm(r['fecha'])}")
        lineas = [
            f"{'🔴' if bajo else '✅'} <b>{esc(local)}</b>",
            f"🕒 {esc(cuando)} · {esc(r['nombre'] or '—')}",
            *_montos(_num(r["efectivo"]), _num(r["tarjeta"]), total),
        ]
        if minimo > 0:
            lineas.append(f"⚠️ Mínimo {soles(minimo)} — BAJO EL MÍNIMO" if bajo else f"✔️ Mínimo {soles(minimo)}")
        if local in emergencias:
            propios = conteos[conteos["local"] == local]
            debe = emergencias[local]
            if propios.empty:
                lineas.append(f"🧰 Emergencia: {soles(debe)} — sin contar todavía")
            else:
                hay = _num(propios.iloc[0]["emergencia_contada"])
                dif = diferencia_emergencia(hay, debe)
                lineas.append(
                    f"🧰 Emergencia: {soles(hay)} de {soles(debe)} "
                    + (f"🔴 {'FALTAN' if dif < 0 else 'sobran'} {soles(abs(dif))}" if dif else "✅")
                )
        filas.append((not bajo, local, "\n".join(lineas), total))
    filas.sort(key=lambda x: (x[0], x[1]))  # los que estan bajo el minimo, primero
    cuerpo = "\n\n".join(f[2] for f in filas)
    pie = f"\n\n💰 <b>Total de {len(filas)} locales:</b> {soles(sum(f[3] for f in filas))}" if len(filas) > 1 else ""
    return f"🏦 <b>Fondo actual</b>\n(último registro de cada local)\n\n{cuerpo}{pie}"


# ---------------------------------------------------------------------
# /corte: ultimo corte cerrado de cada local
# ---------------------------------------------------------------------
def reporte_corte(registros: pd.DataFrame, local_filtro: str = "", ajustes: pd.DataFrame | None = None) -> str:
    if registros is None or registros.empty:
        return "Todavía no hay registros."
    elegidos = buscar_locales(local_filtro, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."

    por_id = registros.assign(_id=registros["id"].astype(str)).drop_duplicates("_id", keep="last").set_index("_id")
    bloques = []
    for local in elegidos:
        sub = registros[registros["local"] == local]
        cortes, _ = marcar_autorizados(calcular_cortes(sub, ["local", "fecha", "turno"]), None, ajustes)
        cerrados = cortes[cortes["id_cierre"].astype(str).isin(por_id.index) & cortes["cierre"].notna()].copy() if not cortes.empty else cortes
        if cerrados is None or cerrados.empty:
            bloques.append(f"✂️ <b>{esc(local)}</b>\nTodavía no tiene cortes cerrados.")
            continue
        cerrados["_ts"] = cerrados["id_cierre"].astype(str).map(por_id["timestamp"])
        c = cerrados.sort_values("_ts").iloc[-1]
        ci = por_id.loc[str(c["id_cierre"])]
        ap = por_id.loc[str(c["id_apertura"])] if str(c["id_apertura"]) in por_id.index else None
        dif = c["diferencia"]
        lineas = [
            f"✂️ <b>{esc(local)}</b> — {esc(c['turno'])}, {_dm(c['fecha'])}",
            f"👤 Abrió: {esc(c['nombre'] or '—')}",
            f"👤 Cerró: {esc(c['nombre_cierre'] or '—')}",
        ]
        if ap is not None:
            lineas += ["", f"🔓 <b>Apertura</b> {esc(c['hora_apertura'])}",
                       *_montos(_num(ap["efectivo"]), _num(ap["tarjeta"]), _num(ap["total"]))]
        lineas += ["", f"🔒 <b>Cierre</b> {esc(c['hora_cierre'])}",
                   *_montos(_num(ci["efectivo"]), _num(ci["tarjeta"]), _num(ci["total"])), ""]
        if pd.notna(dif):
            if bool(c["_autorizado"]):
                lineas.append(f"📊 Diferencia: {_con_signo(dif)} 🔷 Autorizada (ajuste {_con_signo(c['_ajuste'])})")
            else:
                icono = "✅" if abs(float(dif)) <= UMBRAL_VERDE else "🔴"
                lineas.append(f"📊 Diferencia: {_con_signo(dif)} {icono}")
                if c["_ajuste"] != 0:
                    lineas.append(
                        f"ℹ️ Ajuste parcial del turno {_con_signo(c['_ajuste'])} · sin explicar {_con_signo(c['_restante'])}"
                    )
        lineas.append(f"🔢 Operaciones: {int(_num(ci['num_operaciones']))}")
        obs = str(c.get("observaciones", "") or "").strip()
        for parte in (obs.split(" | ") if obs else []):  # Apertura y Cierre, cada una en su linea
            lineas.append(f"📝 {esc(parte)}")
        ultimo = sub.sort_values("timestamp").iloc[-1]
        if str(ultimo["tipo"]).strip() == "Apertura":
            lineas += ["", f"⏳ Ahora: turno {esc(ultimo['turno'])} abierto por {esc(ultimo['nombre'] or '—')} desde "
                           f"{_hhmm(ultimo['timestamp'])} ({soles(_num(ultimo['total']))})"]
        bloques.append("\n".join(lineas))
    return "\n\n———————\n\n".join(bloques)


# ---------------------------------------------------------------------
# /encuestas: tabla del mes por local
# ---------------------------------------------------------------------
def reporte_encuestas(encuestas: pd.DataFrame, notas: pd.DataFrame, hoy: date, local_filtro: str = "") -> str:
    mes = hoy.strftime("%Y-%m")
    titulo = f"⭐ <b>Encuestas de {_MESES[hoy.month - 1]} {hoy.year}</b>"
    if encuestas is None or encuestas.empty:
        return f"{titulo}\n\nTodavía no hay encuestas registradas."
    enc = con_estado_nota(encuestas, notas)
    enc = enc[enc["mes"] == mes]
    locales = set(enc["local"]) | (set(notas["local"]) if notas is not None and not notas.empty else set())
    elegidos = buscar_locales(local_filtro, locales)
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."

    bloques, tot_n, tot_monto, tot_por_pagar = [], 0, 0.0, 0.0
    for local in elegidos:
        e = enc[enc["local"] == local]
        pagadas = e[e["estado_visible"] == "Pagada"]
        por_pagar = e[e["estado_visible"] == ESTADO_PENDIENTE_PAGO]
        espera = e[~e["estado_visible"].isin(["Pagada", ESTADO_PENDIENTE_PAGO, ESTADO_NO_SE_ABONA])]
        no_abona = e[e["estado_visible"] == ESTADO_NO_SE_ABONA]
        vigente, _ultimo_final = nota_vigente(notas, local)
        if vigente is None:
            nps = "⭐ NPS: sin nota cargada"
        else:
            nota = float(vigente["nota"])
            if str(vigente.get("tipo", "")).strip().lower() == "parcial":
                nps = f"⭐ NPS: avance {nota:g}" + (f" al {esc(vigente['fecha_corte'])}" if str(vigente.get("fecha_corte", "")).strip() else "")
                nps += " ✅ en camino" if estado_parcial(nota) == "En camino" else " ⚠️ por debajo"
            else:
                nps = f"⭐ NPS final {nota:g} " + ("✅ aprobada" if estado_nota(nota) == "Aprobado" else "🔴 no aprobada")
        lineas = [
            f"🏪 <b>{esc(local)}</b>",
            f"📋 Encuestas: {len(e)} ({soles(e['incentivo'].sum())})",
            f"✅ Pagadas: {len(pagadas)} ({soles(pagadas['incentivo'].sum())})",
            f"💸 Por pagar: {len(por_pagar)} ({soles(por_pagar['incentivo'].sum())})",
        ]
        if len(espera):
            lineas.append(f"⏳ En espera de la nota: {len(espera)} ({soles(espera['incentivo'].sum())})")
        if len(no_abona):
            lineas.append(f"🚫 No se abona: {len(no_abona)}")
        lineas.append(nps)
        if local_filtro.strip() and not e.empty:  # con un local: las ultimas encuestas
            lineas += ["", "<i>Últimas encuestas:</i>"]
            for _, r in e.sort_values("timestamp", ascending=False).head(10).iterrows():
                lineas.append(f"• {_dm(r['fecha'])} · {esc(r['nombre'])} · nota {int(_num(r['nota']))}")
                lineas.append(
                    f"   {esc(r['estado_visible'])}" + (f" · {esc(r['medio_pago'])}" if str(r["medio_pago"]).strip() else "")
                )
        bloques.append("\n".join(lineas))
        tot_n += len(e)
        tot_monto += float(e["incentivo"].sum())
        tot_por_pagar += float(por_pagar["incentivo"].sum())
    pie = ""
    if len(elegidos) > 1:
        pie = (
            f"\n\n📊 <b>Total</b>\n📋 Encuestas: {tot_n} ({soles(tot_monto)})\n💸 Por pagar: {soles(tot_por_pagar)}"
        )
    return f"{titulo}\n\n" + "\n\n".join(bloques) + pie


# ---------------------------------------------------------------------
# /operaciones: hoy y el mes, frente a la meta
# ---------------------------------------------------------------------
def reporte_operaciones(registros: pd.DataFrame, config: pd.DataFrame, hoy: date, local_filtro: str = "") -> str:
    titulo = f"📈 <b>Operaciones</b> — hoy {_dm(hoy)} y {_MESES[hoy.month - 1]}"
    if registros is None or registros.empty:
        return f"{titulo}\n\nTodavía no hay registros."
    elegidos = buscar_locales(local_filtro, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."
    metas = {}
    if config is not None and not config.empty:
        for _, r in config.iterrows():
            metas[str(r["local"])] = {"Mañana": int(_num(r.get("meta_ops_manana"))), "Tarde": int(_num(r.get("meta_ops_tarde")))}
    ops = operaciones_por_turno(registros)
    inicio_mes = hoy.replace(day=1)
    bloques, tot_hoy, tot_mes = [], 0, 0
    for local in elegidos:
        o = ops[ops["local"] == local]
        hoy_l = o[o["fecha"] == hoy]
        mes_l = o[(o["fecha"] >= inicio_mes) & (o["fecha"] <= hoy)]
        turnos = []
        for turno, icono in (("Mañana", "🌅"), ("Tarde", "🌇")):
            meta = metas.get(local, {}).get(turno, 0)
            fila = hoy_l[hoy_l["turno"] == turno]
            if not fila.empty:
                n = int(fila["operaciones"].iloc[0])
                if meta:
                    estado = f"{n}/{meta} " + ("✅" if n >= meta else f"(faltaron {meta - n})")
                else:
                    estado = f"{n}"
            else:
                abierto = registros[(registros["local"] == local) & (registros["fecha"] == hoy) & (registros["turno"] == turno)]
                estado = ("en curso" if not abierto.empty else "—") + (f" (meta {meta})" if meta else "")
            turnos.append(f"   {icono} {turno}: {estado}")
        n_hoy = int(hoy_l["operaciones"].sum())
        n_mes = int(mes_l["operaciones"].sum())
        prom = f" · promedio {n_mes / len(mes_l):.0f} por turno" if len(mes_l) else ""
        bloques.append(
            "\n".join([f"🏪 <b>{esc(local)}</b>", f"📅 Hoy: {n_hoy}", *turnos, f"🗓 Mes: {n_mes:,} en {len(mes_l)} turno(s){prom}"])
        )
        tot_hoy += n_hoy
        tot_mes += n_mes
    pie = f"\n\n📊 <b>Total</b>\n📅 Hoy: {tot_hoy:,}\n🗓 Mes: {tot_mes:,}" if len(elegidos) > 1 else ""
    return f"{titulo}\n(solo turnos ya cerrados)\n\n" + "\n\n".join(bloques) + pie


# ---------------------------------------------------------------------
# /solicitudes: pedidos de efectivo o saldo abiertos
# ---------------------------------------------------------------------
def reporte_solicitudes(solicitudes: pd.DataFrame, ahora) -> str:
    activas = solicitudes_activas(solicitudes)
    if activas is None or activas.empty:
        return "📨 No hay solicitudes pendientes. 🎉"
    bloques = []
    for _, s in activas.iterrows():
        urg = " ⚡ URGENTE" if str(s["urgente"]).strip() == "Sí" else ""
        lineas = [
            f"🔔 <b>{esc(s['local'])}</b>{urg}",
            f"📌 {esc(s['tipo'])}",
            f"💰 Monto: {soles(s['monto'])}",
            f"👤 Pidió: {esc(s['solicitado_por'])}",
            f"🕒 Hace {texto_espera(minutos_entre(s['timestamp'], ahora))}",
            f"🔄 Estado: {esc(s['estado'])}",
        ]
        if str(s["nota"]).strip():
            lineas.append(f"📝 {esc(s['nota'])}")
        bloques.append("\n".join(lineas))
    return f"📨 <b>{len(activas)} solicitud(es) pendiente(s)</b>\n\n" + "\n\n".join(bloques)


# ---------------------------------------------------------------------
# /incidencias: fallas del agente (internet, cargador, equipo...) que siguen abiertas
# ---------------------------------------------------------------------
def reporte_incidencias(incidencias: pd.DataFrame, ahora, local_filtro: str = "") -> str:
    abiertas = incidencias_abiertas(incidencias)
    if abiertas is not None and not abiertas.empty and local_filtro.strip():
        elegidos = buscar_locales(local_filtro, abiertas["local"])
        abiertas = abiertas[abiertas["local"].isin(elegidos)]
    if abiertas is None or abiertas.empty:
        return "🛠️ No hay incidencias abiertas. 🎉"
    bloques = []
    for _, i in abiertas.iterrows():
        lineas = [
            f"{etiqueta_gravedad(i['gravedad']).split(' ')[0]} <b>{esc(i['local'])}</b>",
            etiqueta_tipo_incidencia(i["tipo"]),
            f"⚠️ {esc(i['gravedad'])}",
            f"👤 Reportó: {esc(i['reportado_por'])}",
            f"🕒 Hace {texto_espera(minutos_entre(i['timestamp'], ahora))}",
            "✅ Resuelta (espera la confirmación del local)" if i["estado"] == "Resuelta" else f"🔄 Estado: {esc(i['estado'])}",
        ]
        if str(i["gestionado_por"]).strip():
            lineas.append(f"🔧 Lo lleva: {esc(i['gestionado_por'])}")
        if str(i["ticket_bcp"]).strip():
            lineas.append(f"🎫 Ticket: {esc(i['ticket_bcp'])}")
        if str(i["descripcion"]).strip():
            lineas.append(f"📝 {esc(i['descripcion'])}")
        bloques.append("\n".join(lineas))
    return f"🛠️ <b>{len(abiertas)} incidencia(s) abierta(s)</b>\n\n" + "\n\n".join(bloques)


def texto_recordatorio_incidencia(i: dict) -> str:
    """Recordatorio del bot (HTML) para un caso de incidencias_por_avisar."""
    grav = etiqueta_gravedad(i["gravedad"]).split(" ")[0]
    titulo = {
        "sin_tomar": "⏰ <b>Nadie ha tomado este caso</b>",
        "sin_confirmar": "⏰ <b>Resuelta: falta que el local confirme</b>",
    }.get(i["motivo"], "⏰ <b>Sigue sin resolverse</b>")
    espera = "🔁 Lleva 24 h o más sin cambiar de estado"
    lineas = [titulo, f"{grav} <b>{esc(i['local'])}</b>", etiqueta_tipo_incidencia(i["tipo"]), f"⚠️ {esc(i['gravedad'])}",
              f"🕒 Hace {texto_espera(i['minutos'])}"]
    if espera:
        lineas.append(espera)
    if i.get("ticket"):
        lineas.append(f"🎫 Ticket: {esc(i['ticket'])}")
    lineas.append("👉 Dashboard → 🛠️ Soporte")
    return "\n".join(lineas)


def texto_recordatorio_solicitud(s: dict) -> str:
    """Recordatorio del bot (HTML) para una solicitud de cuadre.solicitudes_por_avisar."""
    pide_efectivo = s["tipo"] == "Falta efectivo"
    estado = "Nadie la ha atendido" if s["estado"] == "Solicitada" else "Sigue en proceso, sin completarse"
    return "\n".join([
        f"⏰ <b>{estado}</b>" + ("  ⚡ URGENTE" if s["urgente"] else ""),
        f"🔔 <b>{esc(s['local'])}</b> pide {'EFECTIVO' if pide_efectivo else 'SALDO'}",
        f"💰 {soles(s['monto'])}",
        f"👤 {esc(s['solicitado_por'])}",
        f"🕒 Hace {texto_espera(s['minutos'])}",
        "🔁 Lleva 24 h o más sin cambiar de estado",
        "👉 Dashboard → 📨 Solicitudes",
    ])


# ---------------------------------------------------------------------
# Aviso cuando el script del correo carga notas NPS nuevas
# ---------------------------------------------------------------------
def _mes_texto(mes) -> str:
    anio, _, m = str(mes).partition("-")
    try:
        return f"{_MESES[int(m) - 1]} {anio}"
    except (ValueError, IndexError):
        return str(mes)


def texto_notas_correo(nuevas: pd.DataFrame, sin_local: pd.DataFrame | None = None) -> str:
    """Lo que el bot avisa cuando el correo de BCP trajo notas nuevas o cambiadas (HTML, un dato por linea)."""
    lineas = ["📬 <b>Notas NPS cargadas del correo de BCP</b>"]
    if nuevas is not None and not nuevas.empty:
        for local, g in nuevas.sort_values(["local", "mes", "tipo"]).groupby("local", sort=True):
            lineas += ["", f"🏪 <b>{esc(local)}</b>"]
            for _, r in g.iterrows():
                nota = float(r["nota"])
                if str(r["tipo"]).strip().lower() == "parcial":
                    en_camino = estado_parcial(nota) == "En camino"
                    al = f" (al {esc(r['fecha_corte'])})" if str(r["fecha_corte"]).strip() else ""
                    lineas.append(
                        f"   {'📈' if en_camino else '⚠️'} Parcial {_mes_texto(r['mes'])}{al}: {nota:g} · "
                        + ("en camino" if en_camino else "<b>EN RIESGO</b>")
                    )
                else:
                    aprobada = estado_nota(nota) == "Aprobado"
                    lineas.append(
                        f"   {'✅' if aprobada else '❌'} Final {_mes_texto(r['mes'])}: {nota:g} · "
                        + ("aprobada" if aprobada else "<b>NO aprobada</b>")
                    )
    if sin_local is not None and not sin_local.empty:
        lineas += ["", "⚠️ <b>No pude asignar a ningún local</b> (revisa la hoja NotasSinLocal):"]
        for term in sorted(set(sin_local["terminal"].astype(str))):
            lineas.append(f"   📟 Terminal {esc(term)}")
    return "\n".join(lineas)


# ---------------------------------------------------------------------
# /diferencias: cortes y saltos (entre cierres) con diferencia grande
# ---------------------------------------------------------------------
def reporte_diferencias(registros: pd.DataFrame, hoy: date, dias: int = 7, umbral: float = UMBRAL_ALERTA_DIFERENCIA,
                        local_filtro: str = "", ajustes: pd.DataFrame | None = None,
                        incluir_autorizadas: bool = False) -> str:
    """Diferencias grandes de los ultimos dias. Las que administracion YA autorizo en el
    Dashboard no se muestran (salvo incluir_autorizadas): se descuentan igual que alla."""
    dias = max(1, min(int(dias), 90))
    titulo = f"🔎 <b>Diferencias mayores a S/ {umbral:g}</b> — últimos {dias} día(s)"
    if registros is None or registros.empty:
        return f"{titulo}\n\nTodavía no hay registros."
    elegidos = buscar_locales(local_filtro, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."
    desde = hoy - timedelta(days=dias - 1)
    base = registros[registros["local"].isin(elegidos)]
    cortes, saltos = marcar_autorizados(calcular_cortes(base, ["local", "fecha", "turno"]), calcular_saltos(base), ajustes)
    items, n_aut = [], 0
    for _, c in cortes[cortes["diferencia"].notna()].iterrows():
        if c["fecha"] < desde or abs(float(c["diferencia"])) <= umbral:
            continue
        aut = bool(c["_autorizado"])
        if aut and not incluir_autorizadas:
            n_aut += 1
            continue
        lineas = [
            f"{'🔷' if aut else '🔴'} <b>{esc(c['local'])}</b> · {_dm(c['fecha'])} · {esc(c['turno'])}",
            "   Corte (Apertura → Cierre)",
            f"   👤 {esc(c['nombre'] or '—')}",
            f"   📊 Diferencia: {_con_signo(c['diferencia'])}",
        ]
        if aut:
            lineas.append(f"   🔷 Autorizada (ajuste {_con_signo(c['_ajuste'])})")
        elif c["_ajuste"] != 0:
            lineas.append(f"   ℹ️ Ajuste parcial del turno {_con_signo(c['_ajuste'])} · sin explicar {_con_signo(c['_restante'])}")
        items.append((c["fecha"], str(c["hora_cierre"] or ""), "\n".join(lineas)))
    for _, s in saltos[saltos["diferencia"].notna()].iterrows():
        if s["fecha_apertura"] < desde or abs(float(s["diferencia"])) <= umbral:
            continue
        aut = bool(s["_autorizado"])
        if aut and not incluir_autorizadas:
            n_aut += 1
            continue
        lineas = [
            f"{'🔷' if aut else '🟠'} <b>{esc(s['local'])}</b> · {_dm(s['fecha_apertura'])}",
            "   Entre cierre y apertura",
            f"   🔒 Cerró: {esc(s['nombre_cierre'] or '—')}",
            f"   🔓 Abrió: {esc(s['nombre_apertura'] or '—')}",
            f"   📊 Diferencia: {_con_signo(s['diferencia'])}",
        ]
        if aut:
            lineas.append(f"   🔷 Autorizada (ajuste {_con_signo(s['_ajuste'])})")
        elif s["_ajuste"] != 0:
            lineas.append(f"   ℹ️ Ajuste parcial {_con_signo(s['_ajuste'])} · sin explicar {_con_signo(s['_restante'])}")
        items.append((s["fecha_apertura"], str(s["hora_apertura"] or ""), "\n".join(lineas)))

    nota = "(incluye las autorizadas 🔷)" if incluir_autorizadas else "(las ya autorizadas en el Dashboard no se muestran)"
    pie_aut = f"\n\n🔷 {n_aut} ya autorizada(s) no se muestran. Escribe /diferencias todas para verlas." if n_aut else ""
    if not items:
        return f"{titulo}\n{nota}\n\n✅ No hay diferencias sin autorizar de ese tamaño.{pie_aut}"
    items.sort(key=lambda x: (x[0], x[1]), reverse=True)
    cuerpo = "\n\n".join(texto for _, _, texto in items[:20])
    mas = f"\n\n… y {len(items) - 20} más (míralas en el Dashboard)." if len(items) > 20 else ""
    return (
        f"{titulo}\n{nota}\n\n{cuerpo}{mas}"
        f"\n\n🔴 corte · 🟠 entre cierre y apertura\n📊 Total: {len(items)}{pie_aut}"
    )


# ---------------------------------------------------------------------
# Turnos que se quedaron sin cerrar (alerta automatica y parte del resumen)
# ---------------------------------------------------------------------
def turnos_sin_cerrar(registros: pd.DataFrame, ahora, horas: float = 8.5) -> list[dict]:
    """Turnos de ayer u hoy cuyo ULTIMO registro es una Apertura de hace `horas` o mas. Es la
    misma idea (y el mismo umbral por defecto) que "⏰ Turnos sin cerrar" del Dashboard."""
    if registros is None or registros.empty:
        return []
    desde = ahora.date() - timedelta(days=1)
    r = registros[registros["fecha"] >= desde]
    if r.empty:
        return []
    ultimo = r.sort_values("timestamp").groupby(["local", "fecha", "turno"]).tail(1)
    salida = []
    for _, t in ultimo[ultimo["tipo"] == "Apertura"].iterrows():
        ts = pd.to_datetime(t["timestamp"], errors="coerce")
        if pd.isna(ts):
            continue
        abierto = (ahora - ts).total_seconds() / 3600
        if abierto >= horas:
            salida.append({
                "id": str(t["id"]), "local": t["local"], "turno": t["turno"], "fecha": t["fecha"],
                "nombre": t["nombre"], "hora": ts.strftime("%H:%M"), "horas": abierto, "total": _num(t["total"]),
            })
    salida.sort(key=lambda x: -x["horas"])
    return salida


def texto_turno_sin_cerrar(t: dict) -> str:
    return "\n".join([
        "⏰ <b>Turno sin cerrar</b>",
        f"🏪 {esc(t['local'])} · {esc(t['turno'])} · {_dm(t['fecha'])}",
        f"👤 Abrió: {esc(t['nombre'] or '—')} a las {t['hora']}",
        f"⌛ Lleva {texto_espera(t['horas'] * 60)} abierto",
        f"💰 Total al abrir: {soles(t['total'])}",
        "👉 Que lo cierren en Registro, o revísalo en el Dashboard.",
    ])


# ---------------------------------------------------------------------
# /ranking: trabajadores por operaciones
# ---------------------------------------------------------------------
# "ciclo" = el ultimo ciclo de descuentos CERRADO; "ciclo_actual" = el que va en curso
PERIODOS_RANKING = ("hoy", "semana", "mes", "anterior", "ciclo", "ciclo_actual")
PERIODOS_DEFINITIVOS = ("anterior", "ciclo")


def rango_periodo(periodo: str, hoy: date) -> tuple[date, date, str]:
    """(desde, hasta, nombre) de 'hoy', 'semana' (7 dias), 'mes' (en curso) o 'anterior'."""
    if periodo == "hoy":
        return hoy, hoy, "hoy"
    if periodo == "semana":
        return hoy - timedelta(days=6), hoy, "últimos 7 días"
    if periodo == "anterior":
        fin = hoy.replace(day=1) - timedelta(days=1)
        return fin.replace(day=1), fin, f"{_MESES[fin.month - 1]} {fin.year}"
    if periodo == "ciclo":
        d, h, et = ciclo_cerrado(hoy)
        return d, h, f"ciclo {et}"
    if periodo == "ciclo_actual":
        d, h, et = ciclo_en_curso(hoy)
        return d, min(h, hoy), f"ciclo en curso {et}"
    return hoy.replace(day=1), hoy, f"{_MESES[hoy.month - 1]} {hoy.year}"


_MEDALLAS = {1: "🥇", 2: "🥈", 3: "🥉"}


def reporte_ranking(registros: pd.DataFrame, config: pd.DataFrame, encuestas: pd.DataFrame, ajustes, hoy: date,
                    periodo: str = "mes", local_filtro: str = "", max_filas: int = 15) -> str:
    desde, hasta, etiqueta = rango_periodo(periodo, hoy)
    titulo = f"🏆 <b>Ranking de trabajadores</b> — {etiqueta}\n({_dm(desde)} al {_dm(hasta)})"
    if registros is None or registros.empty:
        return f"{titulo}\n\nTodavía no hay registros."
    elegidos = buscar_locales(local_filtro, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."
    reg = registros[(registros["fecha"] >= desde) & (registros["fecha"] <= hasta) & registros["local"].isin(elegidos)]
    if reg.empty:
        return f"{titulo}\n\nNo hay registros en ese período."

    # operaciones y diferencias: por quien ABRIO el corte (igual que la Liquidacion del Dashboard)
    por_id = reg.assign(_id=reg["id"].astype(str)).drop_duplicates("_id", keep="last").set_index("_id")
    cortes, _ = marcar_autorizados(calcular_cortes(reg, ["local", "fecha", "turno"]), None, ajustes)
    cerrados = cortes[cortes["cierre"].notna()].copy() if not cortes.empty else cortes
    ops_p, dif_p = pd.Series(dtype=float), pd.Series(dtype=float)
    if cerrados is not None and not cerrados.empty:
        cerrados["_ops"] = pd.to_numeric(cerrados["id_cierre"].astype(str).map(por_id["num_operaciones"]), errors="coerce").fillna(0)
        ops_p = cerrados.groupby("nombre")["_ops"].sum()
        sin_aut = cerrados[(~cerrados["_autorizado"]) & (cerrados["diferencia"].abs() > UMBRAL_VERDE)]
        dif_p = sin_aut.groupby("nombre")["diferencia"].sum()

    # turnos trabajados (quien registro algo en ese turno) y turnos con la meta cumplida
    metas = {}
    if config is not None and not config.empty:
        for _, r in config.iterrows():
            metas[(str(r["local"]), "Mañana")] = int(_num(r.get("meta_ops_manana")))
            metas[(str(r["local"]), "Tarde")] = int(_num(r.get("meta_ops_tarde")))
    tp = reg[["local", "fecha", "turno", "nombre"]].drop_duplicates().merge(
        operaciones_por_turno(reg)[["local", "fecha", "turno", "operaciones"]], on=["local", "fecha", "turno"], how="left"
    )
    tp["meta"] = [metas.get((str(l), t), 0) for l, t in zip(tp["local"], tp["turno"])]
    tp["con_meta"] = (tp["meta"] > 0) & tp["operaciones"].notna()
    tp["cumple"] = tp["con_meta"] & (tp["operaciones"] >= tp["meta"])
    stats = tp.groupby("nombre").agg(trabajados=("turno", "size"), con_meta=("con_meta", "sum"), cumplidos=("cumple", "sum"))
    locales_p = tp.groupby("nombre")["local"].agg(lambda s: ", ".join(sorted(set(s))))

    n_enc = pd.Series(dtype=int)
    if encuestas is not None and not encuestas.empty:
        e = encuestas[(encuestas["fecha"] >= desde) & (encuestas["fecha"] <= hasta) & encuestas["local"].isin(elegidos)]
        n_enc = e.groupby("nombre").size()

    nombres = [n for n in (set(stats.index) | set(ops_p.index)) if str(n).strip()]
    filas = sorted(
        nombres,
        key=lambda n: (-float(ops_p.get(n, 0)), -int(stats["trabajados"].get(n, 0)), str(n)),
    )
    if not filas:
        return f"{titulo}\n\nNo hay trabajadores con registros en ese período."

    bloques = []
    for pos, n in enumerate(filas[:max_filas], start=1):
        ops = int(ops_p.get(n, 0))
        turnos = int(stats["trabajados"].get(n, 0))
        lineas = [
            f"{_MEDALLAS.get(pos, f'{pos}.')} <b>{esc(n)}</b> · {esc(locales_p.get(n, ''))}",
            f"   🔢 {ops:,} operaciones · {turnos} turno(s)",
        ]
        if turnos and ops:
            lineas.append(f"   📈 {ops / turnos:.0f} por turno")
        con_meta = int(stats["con_meta"].get(n, 0))
        if con_meta:
            lineas.append(f"   🎯 Meta cumplida: {int(stats['cumplidos'].get(n, 0))} de {con_meta} turno(s)")
        if int(n_enc.get(n, 0)):
            lineas.append(f"   ⭐ Encuestas: {int(n_enc.get(n, 0))}")
        d = float(dif_p.get(n, 0.0))
        if abs(d) >= 0.005:
            lineas.append(f"   📊 Diferencias sin autorizar: {_con_signo(d)}")
        bloques.append("\n".join(lineas))
    mas = f"\n\n… y {len(filas) - max_filas} más." if len(filas) > max_filas else ""
    pie = "\n\nℹ️ Las operaciones se cuentan por quien abrió el corte (igual que en la Liquidación del Dashboard)."
    return f"{titulo}\n\n" + "\n\n".join(bloques) + mas + pie


# ---------------------------------------------------------------------
# /resumen: el resumen del dia (tambien se manda solo cada noche)
# ---------------------------------------------------------------------
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def resumen_diario(registros, config, encuestas, ajustes, solicitudes, hoy: date, ahora,
                   umbral: float = UMBRAL_ALERTA_DIFERENCIA, incidencias=None) -> str:
    partes = [f"🌙 <b>Resumen del día</b> — {_DIAS[hoy.weekday()]} {_dm(hoy)}"]
    partes.append(reporte_operaciones(registros, config, hoy))
    partes.append(reporte_fondo(registros, config, hoy))
    partes.append(reporte_diferencias(registros, hoy, 1, umbral, "", ajustes))
    abiertos = turnos_sin_cerrar(registros, ahora, horas=0.0)
    abiertos = [t for t in abiertos if t["fecha"] >= hoy - timedelta(days=1)]
    if abiertos:
        partes.append("⏳ <b>Turnos todavía abiertos</b>\n\n" + "\n\n".join(
            f"🏪 {esc(t['local'])} · {esc(t['turno'])} · {_dm(t['fecha'])}\n👤 Abrió: {esc(t['nombre'] or '—')} a las {t['hora']}\n"
            f"⌛ Lleva {texto_espera(t['horas'] * 60)}" for t in abiertos
        ))
    else:
        partes.append("✅ Todos los turnos están cerrados.")
    partes.append(reporte_solicitudes(solicitudes, ahora))
    if incidencias is not None:
        partes.append(reporte_incidencias(incidencias, ahora))
    hoy_enc = encuestas[encuestas["fecha"] == hoy] if encuestas is not None and not encuestas.empty else None
    if hoy_enc is not None and len(hoy_enc):
        por_local = hoy_enc.groupby("local").size()
        partes.append("⭐ <b>Encuestas de hoy</b>\n" + "\n".join(f"🏪 {esc(l)}: {n}" for l, n in por_local.items()))
    else:
        partes.append("⭐ Hoy no se registraron encuestas.")
    return "\n\n———————\n\n".join(partes)


# ---------------------------------------------------------------------
# /patrones: quien acumula diferencias sin autorizar o repite el mismo monto
# ---------------------------------------------------------------------
def reporte_patrones(registros: pd.DataFrame, ajustes, hoy: date, dias: int = 14, local_filtro: str = "",
                     minimo: int = MINIMO_PATRON) -> str:
    dias = max(1, min(int(dias), 90))
    desde = hoy - timedelta(days=dias - 1)
    titulo = f"🔎 <b>Patrones de diferencias</b> — últimos {dias} día(s)\n(solo lo que sigue sin autorizar; desde {minimo} por persona)"
    if registros is None or registros.empty:
        return f"{titulo}\n\nTodavía no hay registros."
    elegidos = buscar_locales(local_filtro, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."
    base = _base_periodo(registros, ajustes, desde, hoy, elegidos)
    patrones = patrones_en_items(base["items"], minimo)
    if not patrones:
        return f"{titulo}\n\n✅ No hay patrones: nadie tiene {minimo} o más diferencias sin autorizar en ese tiempo."
    bloques = []
    for p in patrones:
        lineas = [
            f"👤 <b>{esc(p['persona'])}</b> ({esc(p['local'])})",
            f"   🔴 {p['n']} diferencias",
            f"   📉 Faltaron: {soles(p['faltantes'])}",
            f"   📈 Sobraron: {soles(p['sobrantes'])}",
        ]
        if p["solo_faltantes"]:
            lineas.append("   ⚠️ Todas son faltantes")
        if p["repetido"]:
            lineas.append(f"   🔁 El mismo monto se repite: {soles(p['repetido'][0])} ({p['repetido'][1]} veces)")
        bloques.append("\n".join(lineas))
    return f"{titulo}\n\n" + "\n\n".join(bloques)


# ---------------------------------------------------------------------
# /sucursales: balance de diferencias por sucursal + politica de descuento
# (lo mismo que la pestaña "🏪 Sucursales" del Dashboard, con los mismos calculos)
# ---------------------------------------------------------------------
POL_TASA, POL_PISO, POL_GRANDE = 0.01, 0.0, 40.0  # los acordados (ver Dashboard)
POL_TOPE_NORMAL, POL_TOPE_SUPER = 22.0, 33.0      # techo de descuento por sucursal y mes, segun el tipo de agente


def topes_por_local(config, locales) -> dict:
    """{local: techo de descuento}: S/ 33 para superagentes y S/ 22 para agentes normales."""
    tipos = {}
    if config is not None and not config.empty and "tipo_agente" in config.columns:
        tipos = dict(zip(config["local"].astype(str), config["tipo_agente"].astype(str).str.lower()))
    return {str(l): (POL_TOPE_SUPER if tipos.get(str(l)) == "superagente" else POL_TOPE_NORMAL) for l in locales}


def reporte_sucursales(registros: pd.DataFrame, config: pd.DataFrame, ajustes, hoy: date,
                       periodo: str = "mes", local_filtro: str = "") -> str:
    desde, hasta, etiqueta = rango_periodo(periodo, hoy)
    titulo = (
        f"🏪 <b>Balance por sucursal</b> — {etiqueta}\n({_dm(desde)} al {_dm(hasta)} · "
        "lo ya autorizado no cuenta)"
    )
    if registros is None or registros.empty:
        return f"{titulo}\n\nTodavía no hay registros."
    elegidos = buscar_locales(local_filtro, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{esc(local_filtro)}»."

    base = registros[registros["local"].isin(elegidos)]
    if base[(base["fecha"] >= desde) & (base["fecha"] <= hasta)].empty:
        return f"{titulo}\n\nNo hay registros en ese período."

    # cortes del rango y entregas (saltos) cuyo Cierre cae en el rango; sin lo ya autorizado
    b = _base_periodo(registros, ajustes, desde, hasta, elegidos)
    cortes, items, ops_por_local = b["cortes"], b["items"], b["ops_por_local"]
    pol_suc, pol_rep, pol_grandes = politica_sucursal(
        items, ops_por_local, POL_TASA, POL_PISO, topes_por_local(config, elegidos), POL_GRANDE
    )

    aj = pd.DataFrame()
    if ajustes is not None and not ajustes.empty:
        aj = ajustes[(ajustes["fecha"] >= desde) & (ajustes["fecha"] <= hasta) & ajustes["local"].isin(elegidos)]

    filas = []
    for local in elegidos:
        it = items[items["local"] == local] if not items.empty else items
        dif = it["diferencia"] if not it.empty else pd.Series(dtype=float)
        a = aj[aj["local"] == local] if not aj.empty else aj
        falt = float(abs(dif[dif < 0].sum()))
        sobr = float(dif[dif > 0].sum())
        repuesto = 0.0
        if not a.empty and "repuso" in a.columns:
            repuesto = float(a.loc[(a["monto"] > 0) & (a["repuso"] != ""), "monto"].sum())
        p = pol_suc[pol_suc["local"] == local]
        filas.append({
            "local": local,
            "cortes": int((cortes["local"] == local).sum()) if not cortes.empty else 0,
            "items": int(len(it)),
            "faltantes": falt, "sobrantes": sobr, "neto": sobr - falt,
            "autorizado": float(a["monto"].sum()) if not a.empty else 0.0,
            "repuesto": repuesto,
            "pol": p.iloc[0].to_dict() if not p.empty else None,
        })
    filas.sort(key=lambda f: f["neto"])  # los que mas faltaron, primero

    bloques = []
    for f in filas:
        lineas = [
            f"{'🔴' if f['neto'] < 0 else '🟢'} <b>{esc(f['local'])}</b>",
            f"✂️ Cortes: {f['cortes']} · Ítems por revisar: {f['items']}",
            f"📉 Faltantes: {soles(f['faltantes'])}",
            f"📈 Sobrantes: {soles(f['sobrantes'])}",
            f"⚖️ Neto sin explicar: {_con_signo(f['neto'])}",
            f"🔷 Autorizado: {_con_signo(f['autorizado'])}",
            f"↩️ Repuesto: {soles(f['repuesto'])}",
        ]
        p = f["pol"]
        if p is not None:
            lineas.append(
                f"📐 Política: pérdida neta {soles(p['perdida_neta'])} · franquicia {soles(p['franquicia'])} → "
                f"<b>descuento {soles(p['descuento'])}</b> (techo {soles(p['tope'])})"
            )
            if p["sobre_techo"] > 0:
                lineas.append(
                    f"🏢 <b>Pasa el techo por {soles(p['sobre_techo'])}</b>: esa parte no se descuenta a nadie, la asume la empresa"
                )
            rep = pol_rep[pol_rep["local"] == f["local"]] if not pol_rep.empty else pol_rep
            for _, r in rep.sort_values("asignado", ascending=False).iterrows():
                if r["asignado"] > 0:
                    lineas.append(f"   👤 {esc(r['persona'])}: {soles(r['asignado'])} ({r['participacion'] * 100:.0f}%)")
            if p["items_grandes"]:
                lineas.append(
                    f"🔎 Ítems grandes (S/ {POL_GRANDE:g} o más): {int(p['items_grandes'])} "
                    f"({_con_signo(p['monto_grandes'])}) — investigar aparte"
                )
        bloques.append("\n".join(lineas))

    total = {k: sum(f[k] for f in filas) for k in ("faltantes", "sobrantes", "neto", "autorizado", "repuesto")}
    desc_total = float(pol_suc["descuento"].sum()) if not pol_suc.empty else 0.0
    sobre_total = float(pol_suc["sobre_techo"].sum()) if not pol_suc.empty else 0.0
    pie = (
        "\n\n📊 <b>Total</b>\n"
        f"📉 Faltantes: {soles(total['faltantes'])}\n📈 Sobrantes: {soles(total['sobrantes'])}\n"
        f"⚖️ Neto sin explicar: {_con_signo(total['neto'])}\n🔷 Autorizado: {_con_signo(total['autorizado'])}\n"
        f"↩️ Repuesto: {soles(total['repuesto'])}\n📐 Descuento por política: {soles(desc_total)}"
        + (f"\n🏢 Pasa del techo (lo asume la empresa): {soles(sobre_total)}" if sobre_total > 0 else "")
    ) if len(filas) > 1 else ""
    detalle = ""
    if local_filtro.strip() and len(filas) == 1 and not items.empty:  # con un local: las diferencias una por una
        det = items[items["local"] == filas[0]["local"]].sort_values("fecha", ascending=False).head(10)
        if len(det):
            detalle = "\n\n<i>Diferencias por revisar:</i>\n" + "\n".join(
                f"• {_dm(r['fecha'])} · {esc(r['tipo'])} · {esc(r['persona'])}: {_con_signo(r['diferencia'])}"
                for _, r in det.iterrows()
            )
    nota = (
        f"\n\nℹ️ Política: franquicia S/ {POL_TASA:g} por operación; techo por sucursal S/ {POL_TOPE_NORMAL:g} "
        f"(agentes normales) o S/ {POL_TOPE_SUPER:g} (superagentes); lo que pasa del techo lo asume la empresa. "
        "El descuento se reparte según lo que le faltó a cada uno."
    )
    return f"{titulo}\n\n" + "\n\n".join(bloques) + pie + detalle + nota


# ---------------------------------------------------------------------
# Base comun de /sucursales y /liquidacion: cortes y entregas del periodo SIN lo autorizado
# ---------------------------------------------------------------------
def _base_periodo(registros: pd.DataFrame, ajustes, desde: date, hasta: date, locales) -> dict:
    base = registros[registros["local"].isin(locales)]
    reg = base[(base["fecha"] >= desde) & (base["fecha"] <= hasta)]
    cortes, saltos = marcar_autorizados(
        calcular_cortes(reg, ["local", "fecha", "turno"]), calcular_saltos(base), ajustes
    )
    cortes_acum = cortes[~cortes["_autorizado"]] if not cortes.empty else cortes
    if not saltos.empty:
        saltos = saltos[(saltos["fecha_cierre"] >= desde) & (saltos["fecha_cierre"] <= hasta)]
        saltos_acum = saltos[~saltos["_autorizado"]]
    else:
        saltos_acum = saltos
    por_id = reg.assign(_id=reg["id"].astype(str)).drop_duplicates("_id", keep="last").set_index("_id")
    ops_cierre = pd.Series(dtype=float)
    ops_por_local: dict = {}
    if not cortes.empty:
        ops_cierre = pd.to_numeric(cortes["id_cierre"].astype(str).map(por_id["num_operaciones"]), errors="coerce").fillna(0)
        ops_por_local = cortes.assign(_ops=ops_cierre).groupby("local")["_ops"].sum().to_dict()
    return {
        "reg": reg, "cortes": cortes, "cortes_acum": cortes_acum, "saltos_acum": saltos_acum,
        "items": items_ticket(cortes_acum, saltos_acum, True), "ops_cierre": ops_cierre, "ops_por_local": ops_por_local,
    }


# ---------------------------------------------------------------------
# /liquidacion: lo mismo que la pestaña "🧾 Liquidación" del Dashboard
# ---------------------------------------------------------------------
COLUMNAS_LIQUIDACION = [
    "Persona", "Ítems", "Faltantes (S/)", "Sobrantes (S/)", "Neto (S/)", "A revisar (S/)", "A favor (S/)",
    "Descuento asignado (S/)", "A descontar (S/)", "Incentivo a pagar (S/)", "Operaciones", "Encuestas llenadas",
    "Turnos trabajados", "Turnos con meta", "Meta cumplida", "Local", "Conformes", "Motivo sin descuento",
    "Ítems grandes", "Monto ítems grandes (S/)",
]


def _motivo_sin_descuento(persona: str, items: pd.DataFrame, pol_suc: pd.DataFrame) -> str:
    """Por que el descuento asignado de esa persona es 0 (para explicarselo a quien lee el reporte)."""
    mios = items[(items["persona"] == persona) & (items["diferencia"] < 0)] if not items.empty else items
    if mios.empty:
        return "no tuvo faltantes (el descuento solo se reparte entre quienes tuvieron faltantes)"
    grande = mios["diferencia"].abs() >= POL_GRANDE
    if grande.all():
        return (f"sus faltantes son ítems grandes (S/ {POL_GRANDE:g} o más): se investigan aparte y no entran "
                "al reparto")
    motivos = []
    for local in sorted(set(mios.loc[~grande, "local"])):
        p = pol_suc[pol_suc["local"] == local]
        if p.empty:
            continue
        p = p.iloc[0]
        if p["faltantes"] <= p["sobrantes"]:
            motivos.append(
                f"los sobrantes de {local} ({soles(p['sobrantes'])}) compensan los faltantes ({soles(p['faltantes'])})"
            )
        elif p["exceso"] <= 0:
            motivos.append(
                f"la pérdida neta de {local} ({soles(p['perdida_neta'])}) no pasa la franquicia ({soles(p['franquicia'])})"
            )
    return "; ".join(motivos)


def tabla_liquidacion(registros, config, encuestas, notas, ajustes, personal, desde: date, hasta: date, locales,
                      compensar: bool = True, incluir_entregas: bool = True, conformidades=None) -> pd.DataFrame:
    """Una fila por trabajador (todos los que trabajaron en el periodo y el personal activo, aunque
    tengan 0 diferencias), con las mismas columnas y reglas que la Liquidacion del Dashboard."""
    b = _base_periodo(registros, ajustes, desde, hasta, locales)
    reg, cortes = b["reg"], b["cortes"]
    items = items_ticket(b["cortes_acum"], b["saltos_acum"], incluir_entregas)
    items_c = con_conformidad(items, conformidades)
    pol_suc, pol_rep, pol_grandes = politica_sucursal(
        b["items"], b["ops_por_local"], POL_TASA, POL_PISO, topes_por_local(config, locales), POL_GRANDE
    )
    creditos = creditos_repuso(ajustes, desde, hasta, list(locales))

    enc = pd.DataFrame()
    if encuestas is not None and not encuestas.empty:
        enc = con_estado_nota(encuestas, notas)
        enc = enc[enc["fecha"].between(desde, hasta) & enc["local"].isin(locales) & (enc["estado_pago"] != "No válido")]

    trabajadores = set(reg["nombre"].dropna().astype(str)) - {""}
    if personal is not None and not personal.empty:
        activos = personal[
            (personal["nombre"] != "")
            & ~personal["activo"].str.lower().isin({"no", "false", "0"})
            & personal["local"].isin(locales)
        ]
        trabajadores |= set(activos["nombre"])
    personas = sorted(
        set(items["persona"]) | set(creditos["persona"]) | (set(enc["nombre"]) if not enc.empty else set()) | trabajadores
    )

    metas = {}
    if config is not None and not config.empty:
        for _, r in config.iterrows():
            metas[(str(r["local"]), "Mañana")] = int(_num(r.get("meta_ops_manana")))
            metas[(str(r["local"]), "Tarde")] = int(_num(r.get("meta_ops_tarde")))
    tp = reg[["local", "fecha", "turno", "nombre"]].drop_duplicates().merge(
        operaciones_por_turno(reg)[["local", "fecha", "turno", "operaciones"]], on=["local", "fecha", "turno"], how="left"
    )
    tp["meta"] = [metas.get((str(l), t), 0) for l, t in zip(tp["local"], tp["turno"])]
    tp["con_meta"] = (tp["meta"] > 0) & tp["operaciones"].notna()
    tp["cumple"] = tp["con_meta"] & (tp["operaciones"] >= tp["meta"])
    stats = tp.groupby("nombre").agg(trabajados=("turno", "size"), con_meta=("con_meta", "sum"), cumplidos=("cumple", "sum"))
    locales_p = tp.groupby("nombre")["local"].agg(lambda s: ", ".join(sorted(set(s))))
    n_enc = enc.groupby("nombre").size().to_dict() if not enc.empty else {}
    ops_p = (
        cortes.assign(_ops=b["ops_cierre"]).groupby("nombre")["_ops"].sum() if not cortes.empty else pd.Series(dtype=float)
    )

    filas = []
    for p in personas:
        t = totales_ticket(items[items["persona"] == p], compensar)
        a_favor = float(creditos.loc[creditos["persona"] == p, "monto"].sum())
        asignado = float(pol_rep.loc[pol_rep["persona"] == p, "asignado"].sum()) if not pol_rep.empty else 0.0
        pagar = 0.0
        if not enc.empty:
            e = enc[(enc["nombre"] == p) & (enc["estado_pago"] == "Pendiente")]
            pagar = float(e.loc[e["estado_nota"] == "Aprobado", "incentivo"].sum())
        st_p = stats.loc[p] if p in stats.index else None
        filas.append({
            "Persona": p,
            "Ítems": int((items["persona"] == p).sum()),
            "Faltantes (S/)": t["faltantes"], "Sobrantes (S/)": t["sobrantes"], "Neto (S/)": t["neto"],
            "A revisar (S/)": t["a_revisar"], "A favor (S/)": a_favor,
            "Descuento asignado (S/)": asignado, "A descontar (S/)": max(0.0, asignado - a_favor),
            "Incentivo a pagar (S/)": pagar,
            "Operaciones": int(ops_p.get(p, 0)),
            "Encuestas llenadas": int(n_enc.get(p, 0)),
            "Turnos trabajados": int(st_p["trabajados"]) if st_p is not None else 0,
            "Turnos con meta": int(st_p["con_meta"]) if st_p is not None else 0,
            "Meta cumplida": int(st_p["cumplidos"]) if st_p is not None else 0,
            "Local": locales_p.get(p, ""),
            "Conformes": int(((items_c["persona"] == p) & (items_c["conformidad"] == "Aceptó")).sum()),
            "Motivo sin descuento": "" if asignado > 0 else _motivo_sin_descuento(p, b["items"], pol_suc),
            "Ítems grandes": int((pol_grandes["persona"] == p).sum()) if not pol_grandes.empty else 0,
            "Monto ítems grandes (S/)": float(pol_grandes.loc[pol_grandes["persona"] == p, "diferencia"].sum())
            if not pol_grandes.empty else 0.0,
        })
    if not filas:
        return pd.DataFrame(columns=COLUMNAS_LIQUIDACION)
    resultado = pd.DataFrame(filas, columns=COLUMNAS_LIQUIDACION).sort_values(
        ["A descontar (S/)", "A revisar (S/)"], ascending=False, kind="stable"
    ).reset_index(drop=True)
    resultado.attrs["pol_suc"] = pol_suc   # por sucursal: techo y lo que lo pasa (lo asume la empresa)
    return resultado


def resumen_trabajador(registros, config, encuestas, notas, ajustes, personal, persona: str, desde: date, hasta: date,
                       hoy: date, conformidades=None) -> dict:
    """Lo de UN trabajador para su hoja: descuento, meta y encuestas de su periodo, e incentivo del mes calendario en que
    cierra (la misma regla que la Liquidacion). El reparto de sucursal necesita todos los locales."""
    locales = sorted(registros["local"].unique())

    def _fila(a: date, b: date) -> dict:
        t = tabla_liquidacion(registros, config, encuestas, notas, ajustes, personal, a, b, locales, conformidades=conformidades)
        mia = t[t["Persona"].map(_clave) == _clave(persona)] if not t.empty else t
        return mia.iloc[0].to_dict() if not mia.empty else {}

    mes_ini = hasta.replace(day=1)
    mes_fin = min((mes_ini + timedelta(days=32)).replace(day=1) - timedelta(days=1), hoy)
    ciclo, mes = _fila(desde, min(hasta, hoy)), _fila(mes_ini, mes_fin)
    return {
        "turnos_con_meta": int(ciclo.get("Turnos con meta", 0)), "meta_cumplida": int(ciclo.get("Meta cumplida", 0)),
        "encuestas": int(ciclo.get("Encuestas llenadas", 0)), "incentivo": float(mes.get("Incentivo a pagar (S/)", 0.0)),
        "incentivo_desde": mes_ini, "incentivo_hasta": mes_fin,
        "a_favor": float(ciclo.get("A favor (S/)", 0.0)), "a_descontar": float(ciclo.get("A descontar (S/)", 0.0)),
        "items_grandes": int(ciclo.get("Ítems grandes", 0)),
    }


COLUMNAS_PAGO_CICLO = [
    "Trabajador", "Local", "Ciclo", "Se paga", "Faltantes (S/)", "A descontar (S/)", "Incentivo a pagar (S/)", "Estado",
]


# ---------------------------------------------------------------------
# Ciclo propio de cada trabajador (hoja Personal: dia_corte y dia_pago). Sin configurar: fin de mes, paga el 1.
# ---------------------------------------------------------------------
def ciclos_por_persona(personal) -> dict:
    """{clave del nombre: (corte, pago)} de quienes tienen ciclo propio en la hoja Personal (los demas usan el de siempre)."""
    mapa: dict = {}
    if personal is None or personal.empty or "dia_corte" not in personal.columns:
        return mapa
    for _, r in personal.iterrows():
        nombre = str(r["nombre"]).strip()
        corte, pago = str(r.get("dia_corte", "")).strip(), str(r.get("dia_pago", "")).strip()
        if nombre and (corte or pago):
            mapa[_clave(nombre)] = normalizar_ciclo(corte, pago)
    return mapa


def sin_ciclo_configurado(personal) -> list[str]:
    """Los trabajadores activos de la hoja Personal que todavia no tienen su dia de corte ni de pago (se liquidan por mes)."""
    if personal is None or personal.empty:
        return []
    vacio = pd.Series("", index=personal.index)
    corte = personal["dia_corte"] if "dia_corte" in personal.columns else vacio
    pago = personal["dia_pago"] if "dia_pago" in personal.columns else vacio
    inactivo = personal["activo"].astype(str).str.lower().isin({"no", "false", "0"})
    libres = personal[(personal["nombre"] != "") & ~inactivo & (corte.astype(str).str.strip() == "") & (pago.astype(str).str.strip() == "")]
    return sorted(set(libres["nombre"]))


def ciclo_de_persona(personal_o_mapa, persona) -> tuple[int, int]:
    """(corte, pago) de una persona."""
    mapa = personal_o_mapa if isinstance(personal_o_mapa, dict) else ciclos_por_persona(personal_o_mapa)
    return mapa.get(_clave(persona), CICLO_POR_DEFECTO)


def grupos_de_ciclo(personal, personas=None) -> list[tuple[int, int]]:
    """Los ciclos distintos en uso: el de quien no tiene ciclo propio (mes calendario) primero y luego los demas. Sin `personas`
    siempre sale el de mes calendario; con `personas`, solo los ciclos que tienen a alguien."""
    mapa = ciclos_por_persona(personal)
    if personas is None:
        return [CICLO_POR_DEFECTO] + sorted(g for g in set(mapa.values()) if g != CICLO_POR_DEFECTO)
    usados = {ciclo_de_persona(mapa, p) for p in personas}
    return ([CICLO_POR_DEFECTO] if CICLO_POR_DEFECTO in usados or not usados else []) + sorted(g for g in usados if g != CICLO_POR_DEFECTO)


def _info_ciclo(hoy: date, grupo: tuple[int, int], cerrado: bool) -> dict:
    corte, pago = grupo
    c_desde, c_hasta, etiqueta = ciclo_cerrado(hoy, corte) if cerrado else ciclo_en_curso(hoy, corte)
    dia_pago = fecha_pago(c_hasta, pago)
    c_hasta = min(c_hasta, hoy)
    mes_ini = c_hasta.replace(day=1)
    mes_fin = min((mes_ini + timedelta(days=32)).replace(day=1) - timedelta(days=1), hoy)
    return {
        "corte": corte, "pago": pago, "nombre_ciclo": etiqueta_grupo_ciclo(corte, pago),
        "desde": c_desde, "hasta": c_hasta, "etiqueta": etiqueta, "cerrado": cerrado,
        "dias_para_corte": 0 if cerrado else dias_para_corte(hoy, corte), "dia_pago": dia_pago,
        "mes_incentivos": (mes_ini, mes_fin), "pendientes": 0, "total_descuento": 0.0, "total_incentivo": 0.0, "personas": 0,
    }


def _estado_pago(items: int, conformes: int) -> str:
    if not items:
        return "✅ Sin diferencias"
    if conformes >= items:
        return "✍️ Conforme"
    return f"⏳ {items - conformes} sin conformidad"


def resumen_pago_ciclo(registros, config, encuestas, notas, ajustes, personal, hoy: date, ciclo: str = "cerrado",
                       conformidades=None, locales=None) -> tuple[pd.DataFrame, dict]:
    """La vista SIMPLE de la liquidacion: una fila por trabajador con lo que se le DESCUENTA (diferencias de SU ciclo: por
    la hoja Personal; sin configurar, por mes) y lo que se le PAGA de incentivo (mes
    calendario del fin del ciclo, aparte). ciclo: 'cerrado' (el ultimo ciclo ya cerrado) o 'en_curso' (hasta hoy, provisional).
    Devuelve (tabla, info). info trae el ciclo del primer grupo (desde, hasta, etiqueta, cerrado, dias_para_corte, dia_pago,
    mes_incentivos) y los totales de todos (pendientes = diferencias sin autorizar, total_descuento, total_incentivo);
    info['grupos'] lista cada ciclo distinto con lo suyo."""
    cerrado = ciclo != "en_curso"
    mapa = ciclos_por_persona(personal)
    grupos = grupos_de_ciclo(personal)
    info = {**_info_ciclo(hoy, CICLO_POR_DEFECTO, cerrado), "grupos": []}
    vacio = pd.DataFrame(columns=COLUMNAS_PAGO_CICLO)
    if registros is None or registros.empty:
        return vacio, {**info, "grupos": [_info_ciclo(hoy, CICLO_POR_DEFECTO, cerrado)]}
    todos = sorted(registros["local"].unique())
    locales = list(locales) if locales else todos
    filas, grupos_info = [], []
    for orden, g in enumerate(grupos):
        gi = _info_ciclo(hoy, g, cerrado)
        c_desde, c_hasta = gi["desde"], gi["hasta"]
        mes_ini, mes_fin = gi["mes_incentivos"]
        del_grupo = lambda p, g=g: ciclo_de_persona(mapa, p) == g  # noqa: E731
        desc = tabla_liquidacion(registros, config, encuestas, notas, ajustes, personal, c_desde, c_hasta, locales,
                                 conformidades=conformidades)
        desc = desc[desc["Persona"].map(del_grupo)] if not desc.empty else desc
        inc = tabla_liquidacion(registros, config, encuestas, notas, ajustes, personal, mes_ini, mes_fin, locales,
                                conformidades=conformidades)
        inc = inc[inc["Persona"].map(del_grupo)] if not inc.empty else inc
        inc_por = inc.set_index("Persona")["Incentivo a pagar (S/)"].to_dict() if not inc.empty else {}
        ciclo_txt, pago_txt = gi["etiqueta"].rsplit(" ", 1)[0], f"{gi['dia_pago']:%d/%m}"
        n_antes = len(filas)
        for _, r in desc.iterrows():
            filas.append({
                "Trabajador": r["Persona"], "Local": r["Local"], "Ciclo": ciclo_txt, "Se paga": pago_txt,
                "Faltantes (S/)": r["Faltantes (S/)"], "A descontar (S/)": r["A descontar (S/)"],
                "Incentivo a pagar (S/)": float(inc_por.pop(r["Persona"], 0.0)),
                "Estado": _estado_pago(int(r["Ítems"]), int(r["Conformes"])), "_g": orden,
            })
        for persona, monto in inc_por.items():  # cobra incentivo pero no figura en el ciclo de descuentos
            if monto:
                filas.append({"Trabajador": persona, "Local": "", "Ciclo": ciclo_txt, "Se paga": pago_txt, "Faltantes (S/)": 0.0,
                              "A descontar (S/)": 0.0, "Incentivo a pagar (S/)": float(monto), "Estado": "✅ Sin diferencias",
                              "_g": orden})
        gi["personas"] = len(filas) - n_antes
        gi["pendientes"] = int(desc["Ítems"].sum()) if not desc.empty else 0
        gi["total_descuento"] = float(sum(f["A descontar (S/)"] for f in filas[n_antes:]))
        gi["total_incentivo"] = float(sum(f["Incentivo a pagar (S/)"] for f in filas[n_antes:]))
        if gi["personas"]:
            grupos_info.append(gi)
    if not grupos_info:
        grupos_info = [_info_ciclo(hoy, CICLO_POR_DEFECTO, cerrado)]
    if not filas:
        return vacio, {**grupos_info[0], "grupos": grupos_info}
    info = {**grupos_info[0], "grupos": grupos_info}
    tabla = pd.DataFrame(filas, columns=COLUMNAS_PAGO_CICLO + ["_g"]).sort_values(
        ["_g", "A descontar (S/)", "Incentivo a pagar (S/)"], ascending=[True, False, False], kind="stable"
    ).drop(columns="_g").reset_index(drop=True)
    info["pendientes"] = sum(gi["pendientes"] for gi in grupos_info)
    info["total_descuento"] = float(tabla["A descontar (S/)"].sum())
    info["total_incentivo"] = float(tabla["Incentivo a pagar (S/)"].sum())
    return tabla, info


def reporte_liquidacion(registros, config, encuestas, notas, ajustes, personal, hoy: date,
                        periodo: str = "mes", filtro: str = "", conformidades=None, grupo=None) -> str:
    """La liquidacion por trabajador. En 'ciclo' y 'ciclo_actual' cada trabajador va con SU ciclo (hoja Personal): si hay
    ciclos distintos, sale un bloque por cada uno. `grupo` = (corte, pago) pide solo ese ciclo."""
    mapa = ciclos_por_persona(personal)
    if periodo in ("ciclo", "ciclo_actual") and (mapa or (grupo and tuple(grupo) != CICLO_POR_DEFECTO)):
        if registros is None or registros.empty:
            return f"🧾 <b>Liquidación por trabajador</b>\n\nTodavía no hay registros."
        cerrado = periodo == "ciclo"
        nombres = set(registros["nombre"].dropna().astype(str)) - {""}
        if personal is not None and not personal.empty:
            nombres |= set(personal.loc[personal["nombre"] != "", "nombre"])
        grupos = [tuple(grupo)] if grupo else grupos_de_ciclo(personal, nombres)
        bloques = []
        for g in grupos:
            gi = _info_ciclo(hoy, g, cerrado)
            texto = _liquidacion_rango(
                registros, config, encuestas, notas, ajustes, personal, gi["desde"], gi["hasta"],
                f"{'ciclo' if cerrado else 'ciclo en curso'} {gi['etiqueta']}", cerrado, filtro, conformidades,
                grupo=g, mapa=mapa, subtitulo=f"{gi['nombre_ciclo']} · se paga el {_dm(gi['dia_pago'])}",
            )
            if texto and "Trabajadores:" in texto:
                bloques.append(texto)
        if bloques:
            return "\n\n═══════════\n\n".join(bloques)
        return (f"🧾 <b>Liquidación {'FINAL ' if cerrado else ''}por trabajador</b>\n\n"
                + (f"No encontré a nadie que se parezca a «{esc(filtro)}»." if filtro.strip() else "No hay trabajadores con datos en ese período."))
    desde, hasta, etiqueta = rango_periodo(periodo, hoy)
    return _liquidacion_rango(registros, config, encuestas, notas, ajustes, personal, desde, hasta, etiqueta,
                              periodo in PERIODOS_DEFINITIVOS, filtro, conformidades)


def _liquidacion_rango(registros, config, encuestas, notas, ajustes, personal, desde: date, hasta: date, etiqueta: str,
                       final: bool, filtro: str, conformidades, grupo=None, mapa=None, subtitulo: str = "") -> str:
    # final: el mes o ciclo ya cerrado: la liquidacion definitiva
    titulo = (
        f"🧾 <b>Liquidación {'FINAL ' if final else ''}por trabajador</b> — {etiqueta}\n({_dm(desde)} al {_dm(hasta)})"
        + (f"\n🗓 {subtitulo}" if subtitulo else "")
    )
    miembro = (lambda p: ciclo_de_persona(mapa, p) == tuple(grupo)) if grupo else (lambda p: True)
    if registros is None or registros.empty:
        return f"{titulo}\n\nTodavía no hay registros."
    todos = sorted(registros["local"].unique())
    locales = buscar_locales(filtro, todos) if filtro.strip() else todos
    persona_filtro = ""
    if filtro.strip() and not locales:  # no es un local: se busca como nombre de trabajador
        persona_filtro, locales = filtro.strip(), todos
    tabla = tabla_liquidacion(
        registros, config, encuestas, notas, ajustes, personal, desde, hasta, locales, conformidades=conformidades
    )
    pol_suc = tabla.attrs.get("pol_suc")
    if grupo and not tabla.empty:
        tabla = tabla[tabla["Persona"].map(miembro)]
    if persona_filtro:
        tabla = tabla[tabla["Persona"].map(_clave).str.contains(_clave(persona_filtro), regex=False)]
        if tabla.empty:
            return f"No encontré a nadie que se parezca a «{esc(persona_filtro)}»."
    if tabla.empty:
        return f"{titulo}\n\nNo hay trabajadores con datos en ese período."

    nota = (
        "ℹ️ Liquidación definitiva del mes, con lo autorizado hasta hoy. " if final else "ℹ️ "
    ) + "Es una ayuda para revisar, no un descuento automático: antes de descontar, revisa cada ítem (puede ser un error al registrar)."
    resumen = (
        f"👥 Trabajadores: {len(tabla)}\n"
        f"💸 A descontar en total: {soles(tabla['A descontar (S/)'].sum())}\n"
        f"⭐ Incentivos a pagar: {soles(tabla['Incentivo a pagar (S/)'].sum())}"
    )
    if pol_suc is not None and not pol_suc.empty and (pol_suc["sobre_techo"] > 0).any():
        resumen += "\n🏢 <b>Pasa del techo (lo asume la empresa):</b>" + "".join(
            f"\n   {esc(x['local'])}: {soles(x['sobre_techo'])} (techo {soles(x['tope'])})"
            for _, x in pol_suc[pol_suc["sobre_techo"] > 0].iterrows()
        )
    bloques = []
    for _, r in tabla.iterrows():
        con_dif = (r["Ítems"] or r["A favor (S/)"] or r["Descuento asignado (S/)"])
        encabezado = f"<b>{esc(r['Persona'])}</b> · {esc(r['Local'])}".rstrip(" ·")
        lineas = [f"🧾 {encabezado}" if con_dif else f"✅ {encabezado} — sin diferencias"]
        if con_dif:
            lineas += [
                f"📉 Faltantes: {soles(r['Faltantes (S/)'])}",
                f"📈 Sobrantes: {soles(r['Sobrantes (S/)'])}",
                f"⚖️ Neto: {_con_signo(r['Neto (S/)'])}",
                f"🔎 A revisar: {soles(r['A revisar (S/)'])}",
                f"↩️ A favor (repuso): {soles(r['A favor (S/)'])}",
                f"📐 Descuento asignado: {soles(r['Descuento asignado (S/)'])}",
            ]
            if r["Motivo sin descuento"]:
                lineas.append(f"   ℹ️ Sin descuento: {esc(r['Motivo sin descuento'])}")
            if r["Ítems grandes"]:
                lineas.append(
                    f"🔎 A investigar aparte: {r['Ítems grandes']} ítem(s) grande(s) ({_con_signo(r['Monto ítems grandes (S/)'])}) "
                    "— no entran al reparto; revísalos en Dashboard → Cuadre"
                )
            lineas.append(f"💸 <b>A descontar: {soles(r['A descontar (S/)'])}</b>")
        if r["Ítems"]:
            lineas.append(f"✍️ Conformidad del trabajador: {r['Conformes']} de {r['Ítems']} aceptadas")
        lineas.append(f"⭐ Incentivo a pagar: {soles(r['Incentivo a pagar (S/)'])} · Encuestas: {r['Encuestas llenadas']}")
        lineas.append(f"🔢 Operaciones: {r['Operaciones']:,} · Turnos: {r['Turnos trabajados']}")
        if r["Turnos con meta"]:
            lineas.append(f"🎯 Meta cumplida: {r['Meta cumplida']} de {r['Turnos con meta']} turnos")
        bloques.append("\n".join(lineas))
    pendientes = ""
    if final:  # lo que todavia no se autorizo: cuenta tal cual en la liquidacion
        items = con_conformidad(_base_periodo(registros, ajustes, desde, hasta, locales)["items"], conformidades)
        if grupo and not items.empty:
            items = items[items["persona"].map(miembro)]
        if persona_filtro and not items.empty:
            items = items[items["persona"].map(_clave).str.contains(_clave(persona_filtro), regex=False)]
        if items.empty:
            pendientes = "✅ <b>No quedan diferencias sin autorizar.</b>\n\n———————\n\n"
        else:
            items = items.sort_values(["fecha", "local"])
            marcas = {"Aceptó": " ✍️ aceptó", "No aceptó": " ❌ no aceptó", "Pendiente": " 👀 la vio, sin respuesta"}
            lineas = [
                f"⚠️ <b>Diferencias que siguen sin autorizar ({len(items)})</b>",
                "(si no se autorizan, cuentan tal cual en la liquidación)",
                f"✍️ Con conformidad del trabajador: {int((items['conformidad'] == 'Aceptó').sum())} de {len(items)}",
            ]
            for _, it in items.head(25).iterrows():
                lineas.append(
                    f"• {_dm(it['fecha'])} · {esc(it['local'])} · {esc(it['tipo'])} · {esc(it['persona'])}: "
                    f"{_con_signo(it['diferencia'])}{marcas.get(it['conformidad'], '')}"
                )
            if len(items) > 25:
                lineas.append(f"… y {len(items) - 25} más (revísalas en el Dashboard → Cuadre).")
            pendientes = "\n".join(lineas) + "\n\n———————\n\n"
    return f"{titulo}\n{nota}\n\n{resumen}\n\n———————\n\n{pendientes}" + "\n\n".join(bloques)
