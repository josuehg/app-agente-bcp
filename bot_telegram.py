"""
bot_telegram.py
----------------
Bot de Telegram con COMANDOS (/fondo, /corte, /encuestas, /operaciones, /solicitudes,
/incidencias, /diferencias, /pdfdif, /ayuda, /id). Corre como un proceso aparte, al lado de la app de Streamlit
(lo arranca docker-entrypoint.sh) y escucha a Telegram con "long polling": no necesita una
direccion publica ni configurar nada mas que el token.

SEGURIDAD: solo responde con datos a los chats que estan en TELEGRAM_CHAT_ID (los mismos que
reciben las alertas). A cualquier otro solo le dice cual es su chat id, para que te lo pase y
lo agregues. Los reportes salen de los mismos datos y calculos del Dashboard (reportes.py).

Para probarlo en tu computadora:  python bot_telegram.py   (con TELEGRAM_BOT_TOKEN y
TELEGRAM_CHAT_ID definidos y el secrets.toml de siempre).
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
import logging
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import NamedTuple

# Este proceso no corre dentro de Streamlit: se silencian sus avisos de "no hay runtime".
for _nombre in ("streamlit", "streamlit.runtime.caching.cache_data_api", "streamlit.runtime.scriptrunner_utils.script_run_context"):
    logging.getLogger(_nombre).setLevel(logging.ERROR)

import cuadre  # noqa: E402
import informe_cajero as hoja  # noqa: E402
import informe_diferencias as inf  # noqa: E402
import impuestos_mes  # noqa: E402
import informe_pagos  # noqa: E402
import odoo_avance  # noqa: E402
import pagos  # noqa: E402
import reportes as rp  # noqa: E402
import sheets_utils as sh  # noqa: E402

COMANDOS_MENU = [
    ("fondo", "Efectivo, tarjeta y total actual de cada local"),
    ("corte", "Último corte cerrado de cada local"),
    ("encuestas", "Encuestas del mes, pagos y nota NPS"),
    ("operaciones", "Operaciones de hoy y del mes vs meta"),
    ("resumen", "El resumen del día completo"),
    ("ranking", "Ranking de trabajadores por operaciones"),
    ("sucursales", "Balance de diferencias por sucursal"),
    ("liquidacion", "Liquidación de los trabajadores"),
    ("solicitudes", "Pedidos de efectivo o saldo pendientes"),
    ("incidencias", "Fallas abiertas: internet, cargador, equipo"),
    ("diferencias", "Diferencias grandes sin autorizar"),
    ("pendientes", "Diferencias abiertas, con botones para decidir"),
    ("patrones", "Quién acumula diferencias o repite montos"),
    ("pdfdif", "PDF con las diferencias de todas las sucursales"),
    ("difdia", "Diferencias por día y por cajero"),
    ("hoja", "Hoja del cajero para firmar (PDF)"),
    ("ayuda", "Ver todos los comandos"),
    ("id", "Ver tu chat id"),
]
# Los del grupo de pagos. No van en el menu general: ahi los verian los grupos de caja.
COMANDOS_PAGOS = [
    ("deudas", "Pagos pendientes y sus vencimientos"),
    ("reporte", "Reporte de pagos en PDF"),
    ("avance", "IGV y renta del mes: ventas y compras"),
    ("ayuda", "Cómo usar este grupo"),
    ("id", "Ver el chat id de este grupo"),
]
MENSAJES_MAS_VIEJOS_QUE = 300  # segundos: al reiniciar no se contestan mensajes antiguos


def log(texto: str) -> None:
    print(f"[bot] {texto}", flush=True)


# ---------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------
def llamar(token: str, metodo: str, datos: dict | None = None, timeout: int = 15):
    """Llama a la API de Telegram. Devuelve (resultado, error). El texto del error NUNCA lleva
    el token (la URL si lo lleva, por eso no se imprime la excepcion tal cual)."""
    try:
        cuerpo = urllib.parse.urlencode(datos or {}).encode()
        pedido = urllib.request.Request(f"https://api.telegram.org/bot{token}/{metodo}", data=cuerpo)
        with urllib.request.urlopen(pedido, timeout=timeout) as respuesta:
            return json.loads(respuesta.read().decode("utf-8")).get("result"), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except Exception as e:
        return None, f"{type(e).__name__}"


class Documento(NamedTuple):
    """Un archivo que el bot manda como respuesta (en vez de un texto)."""
    contenido: bytes
    nombre: str
    texto: str  # el mensaje que acompana al archivo (HTML)


def enviar_documento(token: str, chat_id, doc: Documento) -> bool:
    """Manda el archivo con sendDocument (multipart a mano, sin librerias extra). True si Telegram lo acepto."""
    borde = f"----bcp{uuid.uuid4().hex}"
    cuerpo = b""
    for campo, valor in (("chat_id", str(chat_id)), ("caption", doc.texto[:1000]), ("parse_mode", "HTML")):
        cuerpo += f'--{borde}\r\nContent-Disposition: form-data; name="{campo}"\r\n\r\n'.encode() + valor.encode("utf-8") + b"\r\n"
    cuerpo += (
        f'--{borde}\r\nContent-Disposition: form-data; name="document"; filename="{doc.nombre}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode() + doc.contenido + f"\r\n--{borde}--\r\n".encode()
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendDocument", data=cuerpo,
        headers={"Content-Type": f"multipart/form-data; boundary={borde}"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=60) as respuesta:
            return 200 <= respuesta.status < 300
    except urllib.error.HTTPError as e:
        log(f"no se pudo enviar el archivo a {chat_id}: HTTP {e.code}")
    except Exception as e:
        log(f"no se pudo enviar el archivo a {chat_id}: {type(e).__name__}")
    return False


def enviar_documento_a_todos(token: str, doc: "Documento") -> int:
    """Manda el archivo a cada chat autorizado. Devuelve a cuantos les llego."""
    return sum(1 for chat in sh.telegram_chat_ids() if enviar_documento(token, chat, doc))


def enviar(token: str, chat_id, texto: str) -> None:
    """Manda el texto (partido si es largo). Si Telegram rechaza el HTML, reintenta sin formato."""
    for parte in rp.partir_mensaje(texto):
        _, error = llamar(
            token, "sendMessage",
            {"chat_id": chat_id, "text": parte, "parse_mode": "HTML", "disable_web_page_preview": "true"},
        )
        if error == "HTTP 400":  # etiquetas mal formadas: se manda en texto plano
            llamar(token, "sendMessage", {"chat_id": chat_id, "text": re.sub(r"<[^>]+>", "", parte)})
        elif error:
            log(f"no se pudo enviar a {chat_id}: {error}")


# ---------------------------------------------------------------------
# Datos y respuestas
# ---------------------------------------------------------------------
_ULTIMA_LECTURA: dict = {}
FRESCURA_SEGUNDOS = 20  # si la hoja se leyo hace menos que esto, se reusa (varios comandos seguidos no gastan la cuota de Google)


def _fresco(*lectores):
    """Lee las hojas al dia: borra el recuerdo y vuelve a leer, salvo que ya se hayan leido hace unos segundos
    (asi un par de comandos seguidos, o los de varias personas del grupo, no se comen la cuota de Google)."""
    salida = []
    ahora = time.time()
    for lector in lectores:
        if ahora - _ULTIMA_LECTURA.get(lector.__name__, 0) >= FRESCURA_SEGUNDOS:
            lector.clear()
            _ULTIMA_LECTURA[lector.__name__] = ahora
        salida.append(lector())
    return salida if len(salida) > 1 else salida[0]


def generar_respuesta(comando: str, argumento: str) -> str:
    hoy = sh.hoy_local()
    if comando in ("start", "ayuda", "help"):
        return rp.AYUDA.format(umbral=rp.UMBRAL_ALERTA_DIFERENCIA)
    if comando == "fondo":
        registros, config = _fresco(sh.get_registros_df, sh.get_config_df)
        return rp.reporte_fondo(registros, config, hoy, argumento)
    if comando == "corte":
        registros, ajustes = _fresco(sh.get_registros_df, sh.get_ajustes_df)
        return rp.reporte_corte(registros, argumento, ajustes)
    if comando == "encuestas":
        encuestas, notas = _fresco(sh.get_encuestas_df, sh.get_notas_df)
        return rp.reporte_encuestas(encuestas, notas, hoy, argumento)
    if comando == "operaciones":
        registros, config = _fresco(sh.get_registros_df, sh.get_config_df)
        return rp.reporte_operaciones(registros, config, hoy, argumento)
    if comando == "ranking":
        periodo, filtro = "mes", []
        for p in argumento.split():
            if p.lower() in rp.PERIODOS_RANKING:
                periodo = p.lower()
            else:
                filtro.append(p)
        registros, config, encuestas, ajustes = _fresco(
            sh.get_registros_df, sh.get_config_df, sh.get_encuestas_df, sh.get_ajustes_df
        )
        return rp.reporte_ranking(registros, config, encuestas, ajustes, hoy, periodo, " ".join(filtro))
    if comando == "liquidacion":
        periodo, filtro, grupo = "mes", [], None
        for p in argumento.split():
            if p.lower() in rp.PERIODOS_RANKING:
                periodo = p.lower()
            elif _grupo_de_texto(p):
                grupo = _grupo_de_texto(p)   # "@15-20": solo los que tienen ese ciclo (lo usa el aviso automatico)
            else:
                filtro.append(p)
        registros, config, encuestas, notas, ajustes, personal, conformidades = _fresco(
            sh.get_registros_df, sh.get_config_df, sh.get_encuestas_df, sh.get_notas_df, sh.get_ajustes_df,
            sh.get_personal_df, sh.get_conformidades_df,
        )
        return rp.reporte_liquidacion(
            registros, config, encuestas, notas, ajustes, personal, hoy, periodo, " ".join(filtro), conformidades, grupo
        )
    if comando == "sucursales":
        periodo, filtro = "mes", []
        for p in argumento.split():
            if p.lower() in rp.PERIODOS_RANKING:
                periodo = p.lower()
            else:
                filtro.append(p)
        registros, config, ajustes = _fresco(sh.get_registros_df, sh.get_config_df, sh.get_ajustes_df)
        return rp.reporte_sucursales(registros, config, ajustes, hoy, periodo, " ".join(filtro))
    if comando == "resumen":
        registros, config, encuestas, ajustes, solicitudes, incidencias = _fresco(
            sh.get_registros_df, sh.get_config_df, sh.get_encuestas_df, sh.get_ajustes_df, sh.get_solicitudes_df,
            sh.get_incidencias_df,
        )
        return rp.resumen_diario(
            registros, config, encuestas, ajustes, solicitudes, hoy, sh.ahora_local().replace(tzinfo=None),
            sh.umbral_alerta_diferencia(), incidencias,
        )
    if comando == "solicitudes":
        return rp.reporte_solicitudes(_fresco(sh.get_solicitudes_df), sh.ahora_local().replace(tzinfo=None))
    if comando == "incidencias":
        return rp.reporte_incidencias(_fresco(sh.get_incidencias_df), sh.ahora_local().replace(tzinfo=None), argumento)
    if comando == "patrones":
        dias, filtro = 14, []
        for p in argumento.split():
            if p.isdigit():
                dias = int(p)
            else:
                filtro.append(p)
        registros, ajustes = _fresco(sh.get_registros_df, sh.get_ajustes_df)
        return rp.reporte_patrones(registros, ajustes, hoy, dias, " ".join(filtro))
    if comando == "pendientes":
        return _pendientes(argumento, hoy)
    if comando == "pdfdif":
        return _pdf_diferencias(argumento, hoy)
    if comando == "difdia":
        return _diferencias_por_dia(argumento, hoy)
    if comando == "hoja":
        return _hoja_cajero(argumento, hoy)
    if comando == "diferencias":
        dias, filtro, todas = 7, [], False
        for p in argumento.split():
            if p.isdigit():
                dias = int(p)
            elif p.lower() in ("todas", "todo", "todos"):
                todas = True  # incluye tambien las que ya estan autorizadas
            else:
                filtro.append(p)
        registros, ajustes = _fresco(sh.get_registros_df, sh.get_ajustes_df)
        return rp.reporte_diferencias(
            registros, hoy, dias, sh.umbral_alerta_diferencia(), " ".join(filtro), ajustes, todas
        )
    return "No conozco ese comando. Escribe /ayuda para ver los que hay."


MAXIMO_PENDIENTES = 8  # tarjetas por comando: mas seria inundar el grupo


class Tarjetas(NamedTuple):
    """Respuesta de varios mensajes: un encabezado y una tarjeta por diferencia, cada una con sus botones."""
    encabezado: str
    items: list  # [(texto plano, botones o None)]


def _pendientes(argumento: str, hoy) -> "Tarjetas | str":
    """/pendientes [dias] [local o cajero]: las diferencias que siguen ABIERTAS (ni autorizadas ni rechazadas), cada una como la
    alerta original y con sus botones Autorizar / Rechazar. Por defecto, los ultimos 7 dias."""
    dias, filtro = 7, []
    for p in argumento.split():
        if p.isdigit():
            dias = min(max(int(p), 1), 92)
        else:
            filtro.append(p)
    registros, ajustes, auditoria = _fresco(sh.get_registros_df, sh.get_ajustes_df, sh.get_auditoria_df)
    if registros is None or registros.empty:
        return "📋 Todavía no hay registros."
    umbral = sh.umbral_alerta_diferencia()
    desde = hoy - dt.timedelta(days=dias - 1)
    cortes, saltos = sh.marcar_autorizados(
        sh.calcular_cortes(registros[registros["fecha"] >= desde], ["local", "fecha", "turno"]), sh.calcular_saltos(registros), ajustes
    )
    abiertas = sh.diferencias_abiertas(cortes, saltos, sh.rechazadas_de(auditoria), umbral)
    abiertas = abiertas[(abiertas["fecha"] >= desde) & (abiertas["fecha"] <= hoy)]
    texto = " ".join(filtro)
    if texto and not abiertas.empty:
        locales = rp.buscar_locales(texto, registros["local"].unique())
        abiertas = (abiertas[abiertas["local"].isin(locales)] if locales
                    else abiertas[abiertas["persona"].map(rp._clave).str.contains(rp._clave(texto), regex=False)])
    periodo = f"últimos {dias} días" + (f" · {rp.esc(texto)}" if texto else "")
    if abiertas.empty:
        return f"✅ No hay diferencias abiertas de más de S/ {umbral:g} ({periodo})."
    abiertas = abiertas.sort_values("momento", ascending=False, kind="stable")
    con_botones = bool(sh.telegram_autorizadores())
    items = []
    for _, d in abiertas.head(MAXIMO_PENDIENTES).iterrows():
        id_nuevo = d["id_cierre"]
        if d["clase"] == sh.CLASE_ENTREGA:  # la alerta de una entrega nace con la Apertura siguiente
            id_nuevo = saltos.loc[saltos["id_cierre"].astype(str) == d["id_cierre"], "id_apertura"].iloc[-1]
        alertas = sh.alertas_de_registro(registros, id_nuevo, umbral)
        if not alertas:
            continue
        cuerpo = sh.texto_alerta_diferencia(alertas[0])
        caso = sh.caso_de_diferencia(registros, ajustes, d["clase"], d["id_cierre"])
        if caso and abs(caso["restante"] - caso["diferencia"]) > 0.005:
            cuerpo += f"\nℹ️ Parte ya está explicada: falta S/ {abs(caso['restante']):,.2f} (eso es lo que se autorizaría)."
        items.append((cuerpo, sh.botones_de_diferencia(alertas[0]) if con_botones else None))
    encabezado = f"📋 <b>Diferencias abiertas: {len(abiertas)}</b> (más de S/ {umbral:g}, {periodo})"
    if len(abiertas) > MAXIMO_PENDIENTES:
        encabezado += f"\nVan las {MAXIMO_PENDIENTES} más recientes; resuélvelas y vuelve a escribir /pendientes."
    if not con_botones:
        encabezado += "\n⚠️ Sin botones: falta configurar TELEGRAM_AUTORIZADORES."
    return Tarjetas(encabezado, items)


def enviar_tarjetas(token: str, chat_id, tarjetas: Tarjetas) -> None:
    """El encabezado y luego una tarjeta por mensaje. Van en texto plano, igual que las alertas, porque al tocar un boton se
    reescribe el texto del mensaje."""
    enviar(token, chat_id, tarjetas.encabezado)
    for texto, botones in tarjetas.items:
        datos = {"chat_id": chat_id, "text": texto, "disable_web_page_preview": "true"}
        if botones:
            datos["reply_markup"] = json.dumps(botones)
        _, error = llamar(token, "sendMessage", datos)
        if error:
            log(f"no se pudo enviar un pendiente a {chat_id}: {error}")


def _grupo_de_texto(texto: str):
    """'@15-20' -> (15, 20): un ciclo (corte, pago). None si no tiene esa forma."""
    m = re.fullmatch(r"@(\d{1,2})-(\d{1,2})", texto.strip())
    if not m:
        return None
    corte, pago = int(m.group(1)), int(m.group(2))
    return (corte, pago) if 1 <= corte <= 31 and 1 <= pago <= 31 else None


def _personal_df():
    """La hoja Personal (o None si no se puede leer): trae el ciclo propio de cada trabajador."""
    try:
        p = _fresco(sh.get_personal_df)
    except Exception:
        return None
    return p if hasattr(p, "columns") else None


def _hoja_cajero(argumento: str, hoy) -> "Documento | str":
    """/hoja <cajero> [mes|anterior|ciclo|ciclo_actual|semana]: el PDF dia por dia de un cajero, para imprimir y firmar.
    Por defecto, el mes en curso."""
    clave, nombre = "mes", []
    for p in argumento.split():
        if p.lower() in ("mes", "anterior", "semana", "ciclo", "ciclo_actual"):
            clave = p.lower()
        else:
            nombre.append(p)
    texto = " ".join(nombre)
    if not texto:
        return "✍️ Escribe el nombre del cajero, por ejemplo: <code>/hoja ana</code> o <code>/hoja ana anterior</code>."
    registros, ajustes = _fresco(sh.get_registros_df, sh.get_ajustes_df)
    if registros is None or registros.empty:
        return "📄 Todavía no hay registros."
    candidatos = hoja.buscar_cajero(texto, hoja.nombres_de(registros))
    if not candidatos:
        return f"No encontré a nadie que se parezca a «{rp.esc(texto)}»."
    if len(candidatos) > 1:
        return "Encontré varios, escribe el nombre completo:\n" + "\n".join(f"• {rp.esc(x)}" for x in candidatos[:15])
    persona = candidatos[0]
    corte, _ = rp.ciclo_de_persona(_personal_df(), persona)   # el ciclo de ESTA persona (28 si no tiene uno propio)
    desde, hasta, titulo = inf.periodo_informe(clave, hoy, corte=corte)
    try:
        resumen = _resumen_hoja(registros, ajustes, persona, desde, hasta)
    except Exception as e:  # sin el resumen, la hoja pedida a mano sale igual
        log(f"resumen de la hoja: {type(e).__name__}: {e}")
        resumen = None
    return _documento_hoja(registros, ajustes, persona, desde, hasta, titulo, resumen)


def _resumen_hoja(registros, ajustes, persona: str, desde, hasta) -> dict:
    config, encuestas, notas, conformidades = _fresco(
        sh.get_config_df, sh.get_encuestas_df, sh.get_notas_df, sh.get_conformidades_df
    )
    return rp.resumen_trabajador(registros, config, encuestas, notas, ajustes, _personal_df(), persona, desde, hasta,
                                 sh.hoy_local(), conformidades)


def _documento_hoja(registros, ajustes, persona: str, desde, hasta, titulo: str, resumen: dict | None = None) -> Documento:
    rechazadas = sh.rechazadas_actuales()
    tabla = hoja.hoja_cajero(registros, ajustes, persona, desde, hasta, rechazadas)
    entregas = hoja.entregas_cajero(registros, ajustes, persona, desde, hasta, rechazadas)
    pdf = hoja.generar_hoja_pdf(tabla, persona, desde, hasta, titulo, sh.ahora_local().replace(tzinfo=None), entregas, resumen)
    nombre_pdf = f"hoja_{rp._clave(persona).replace(' ', '_')}_{desde:%Y%m%d}_{hasta:%Y%m%d}.pdf"
    return Documento(pdf, nombre_pdf, hoja.texto_hoja(persona, titulo, tabla, entregas, resumen))


def _diferencias_por_dia(argumento: str, hoy) -> str:
    """/difdia [semana|mes|anterior|ciclo|ciclo_actual] [todas] [local o cajero]: un bloque por dia y una linea por cajero.
    Por defecto, los ultimos 7 dias. Con un texto, filtra por local o, si no es un local, por el nombre del cajero."""
    clave, todas, filtro = "semana", False, []
    for p in argumento.split():
        if p.lower() in ("mes", "anterior", "semana", "ciclo", "ciclo_actual"):
            clave = p.lower()
        elif p.lower() in ("todas", "todo", "todos"):
            todas = True  # incluye tambien las ya autorizadas
        else:
            filtro.append(p)
    registros, ajustes, conformidades = _fresco(sh.get_registros_df, sh.get_ajustes_df, sh.get_conformidades_df)
    if registros is None or registros.empty:
        return "📅 Todavía no hay registros."
    texto = " ".join(filtro)
    locales = rp.buscar_locales(texto, registros["local"].unique()) if texto else sorted(registros["local"].unique())
    desde, hasta, titulo = inf.periodo_informe(clave, hoy)
    rojas = inf.diferencias_rojas(registros, ajustes, conformidades, desde, hasta, sh.rechazadas_actuales())
    if texto and locales:
        rojas = rojas[rojas["local"].isin(locales)]
        titulo += f" · {', '.join(locales)}"
    elif texto:  # no es un local: se busca como nombre de cajero
        rojas = rojas[rojas["cargo_a"].map(rp._clave).str.contains(rp._clave(texto), regex=False)] if not rojas.empty else rojas
        if rojas.empty:
            return f"No encontré a nadie ni ningún local que se parezca a «{rp.esc(texto)}» con diferencias en ese período."
        titulo += f" · {texto}"
    return inf.texto_dia_cajero(inf.por_dia_y_cajero(rojas, todas), f"{titulo} ({desde:%d/%m} al {hasta:%d/%m})", todas)


def _pdf_diferencias(argumento: str, hoy) -> "Documento | str":
    """/pdfdif [mes|anterior|ciclo|ciclo_actual|semana] [todas] [local] [@corte-pago]: el PDF de las diferencias rojas (el mismo
    del Dashboard). Por defecto, el ciclo de descuentos en curso de quienes no tienen ciclo propio (por mes); con
    @15-20 (corte 15, paga el 20), el de quienes tienen ese ciclo propio."""
    clave, todas, filtro, grupo = "ciclo_actual", False, [], None
    for p in argumento.split():
        if _grupo_de_texto(p):
            grupo = _grupo_de_texto(p)
        elif p.lower() in ("mes", "anterior", "semana", "ciclo", "ciclo_actual"):
            clave = p.lower()
        elif p.lower() in ("todas", "todo", "todos"):
            todas = True  # incluye tambien las ya autorizadas
        else:
            filtro.append(p)
    registros, ajustes, conformidades = _fresco(sh.get_registros_df, sh.get_ajustes_df, sh.get_conformidades_df)
    if registros is None or registros.empty:
        return "📄 Todavía no hay registros."
    texto_local = " ".join(filtro)
    elegidos = rp.buscar_locales(texto_local, registros["local"].unique())
    if not elegidos:
        return f"No encontré ningún local que se parezca a «{rp.esc(texto_local)}»."
    mapa = rp.ciclos_por_persona(_personal_df())
    en_ciclo = clave in ("ciclo", "ciclo_actual")
    g = tuple(grupo) if grupo else cuadre.CICLO_POR_DEFECTO
    desde, hasta, titulo = inf.periodo_informe(clave, hoy, corte=g[0] if en_ciclo else None)
    rojas = inf.diferencias_rojas(registros[registros["local"].isin(elegidos)], ajustes, conformidades, desde, hasta,
                                  sh.rechazadas_actuales())
    if en_ciclo and (mapa or g != cuadre.CICLO_POR_DEFECTO) and not rojas.empty:
        rojas = rojas[rojas["cargo_a"].map(lambda p: rp.ciclo_de_persona(mapa, p) == g)]   # solo los de ese ciclo
        titulo += f" · {cuadre.etiqueta_grupo_ciclo(*g)}"
    pdf = inf.generar_pdf(rojas, elegidos, desde, hasta, titulo, sh.ahora_local().replace(tzinfo=None), todas)
    nombre = f"diferencias_{desde:%Y%m%d}_{hasta:%Y%m%d}" + (f"_{rp._clave(elegidos[0])}" if texto_local and len(elegidos) == 1 else "") + ".pdf"
    return Documento(pdf, nombre, inf.texto_resumen(rojas, titulo, todas))


# ---------------------------------------------------------------------
# Pagos de la empresa: solo en el grupo de TELEGRAM_PAGOS_CHAT_ID (ver pagos.py)
# ---------------------------------------------------------------------
CMD_PAGOS = ("deudas", "pagos", "reporte", "avance")


class MensajePagos(NamedTuple):
    """Un texto con los botones para marcar pagos."""
    texto: str
    botones: dict | None


AYUDA_PAGOS = (
    "💼 <b>Pagos de la empresa</b>\n"
    "/deudas muestra lo que hay por pagar y cuándo vence.\n"
    "/reporte manda el PDF; también sale solo los días 10 y 25, y dos días antes les recuerdo actualizar los datos.\n"
    "/avance estima el IGV y la renta del mes con tus ventas y compras.\n\n"
    "Aviso solo 7 días antes, 3 días antes y el mismo día. Lo vencido y lo que no tiene fecha, una vez por semana.\n"
    "Cuando pagues algo, toca su botón <b>Pagado</b>. Si te equivocas, toca <b>Deshacer</b>.\n"
    "Tocar el botón no paga nada: solo deja anotado que ya se pagó."
)


def _documento_pagos(df, ahora: dt.datetime) -> Documento:
    try:
        avances = sh.get_avances()
    except Exception as e:  # sin el estimado, el reporte de pagos sale igual
        log(f"avance del mes: {type(e).__name__}")
        avances = []
    return Documento(informe_pagos.generar_pdf(df, ahora, avances), f"pagos_{ahora:%Y-%m-%d}.pdf",
                     informe_pagos.texto(df, ahora.date(), avances))


def _responder_avance(argumento: str) -> str:
    if argumento:
        nuevo = impuestos_mes.leer_avance(argumento, sh.hoy_local())
        if nuevo is None or not impuestos_mes.ultimo([nuevo], sh.hoy_local()):
            return "No entendí los montos o el mes no es este ni el anterior. No guardé nada.\n\n" + impuestos_mes.USO
        texto = impuestos_mes.texto(impuestos_mes.ultimo([sh.guardar_avance(nuevo)], sh.hoy_local()))
        return texto + ("\n\nEsta noche se reemplaza con lo que diga Odoo." if sh.odoo_configurado() else "")
    avances = sh.get_avances()
    if not avances:
        return "Aún no hay avance de este mes.\n\n" + ("Se lee de Odoo cada noche." if sh.odoo_configurado() else impuestos_mes.USO)
    atrasado = sh.odoo_configurado() and avances[-1]["dia"] < sh.hoy_local() - dt.timedelta(days=2)
    return "\n\n".join([impuestos_mes.texto(a) for a in avances] + (["⚠️ Hace días que no se actualiza desde Odoo."] if atrasado else []))


def responder_pagos(comando: str, argumento: str = "") -> "str | MensajePagos | Documento":
    if comando in CMD_PAGOS:
        if not sh.pagos_configurado():
            return "⚠️ Falta configurar la hoja de pagos (PAGOS_SPREADSHEET_ID)."
        if comando == "avance":
            return _responder_avance(argumento)
        df = _fresco(sh.get_pagos_df)
        if comando == "reporte":
            return _documento_pagos(df, sh.ahora_local().replace(tzinfo=None))
        texto, detalle = pagos.texto_deudas(df, sh.hoy_local())
        return MensajePagos(texto, pagos.teclado(detalle))
    return AYUDA_PAGOS


def enviar_pagos(token: str, chat_id, mensaje: MensajePagos) -> bool:
    """Manda el mensaje; los botones van en la ultima parte. True solo si Telegram acepto todo."""
    partes = rp.partir_mensaje(mensaje.texto)
    for n, parte in enumerate(partes, start=1):
        datos = {"chat_id": chat_id, "text": parte, "parse_mode": "HTML", "disable_web_page_preview": "true"}
        if n == len(partes) and mensaje.botones:
            datos["reply_markup"] = json.dumps(mensaje.botones)
        _, error = llamar(token, "sendMessage", datos)
        if error:
            log(f"pagos: no se pudo enviar ({error})")
            return False
    return True


def atender_pago(token: str, cq: dict) -> None:
    """Un boton Pagado o Deshacer. Vale para cualquiera del grupo de pagos, y solo ahi."""
    mensaje, usuario = cq.get("message") or {}, cq.get("from") or {}
    chat_id = (mensaje.get("chat") or {}).get("id")
    accion, estado_previo, id_ = pagos.partes_del_boton(cq.get("data"))

    def responder(texto: str, alerta: bool = False) -> None:
        llamar(token, "answerCallbackQuery", {"callback_query_id": cq.get("id", ""), "text": texto, "show_alert": "true" if alerta else "false"})

    if str(chat_id) not in sh.telegram_pagos_chat_ids():
        responder("Este botón solo funciona en el grupo de pagos.", True)
        return
    quien = _nombre_de(usuario)
    try:
        sh.get_pagos_df.clear()
        df = sh.get_pagos_df()
        propias = df[df["id"] == id_].to_dict("records")
        if not propias:
            responder("Ese pago ya no está en la hoja.", True)
            return
        f = propias[0]
        if accion == "pag":
            repetido, nuevo = not f["abierto"], pagos.boton_deshacer(f)
            aviso = f"✅ <b>{rp.esc(f['concepto'])}</b> ({pagos.soles(f['monto_num'])}) anotado como pagado por {rp.esc(quien)}."
            campos = {"estado": pagos.PAGADO, "pagado_por": quien, "fecha_pago": sh._ahora_iso()}
        else:
            repetido, nuevo = f["abierto"], pagos.boton_pagar(f)
            aviso = f"↩️ <b>{rp.esc(f['concepto'])}</b> vuelve a estar pendiente ({rp.esc(quien)})."
            campos = {"estado": estado_previo, "pagado_por": "", "fecha_pago": ""}
        if repetido:
            responder(f"Ya estaba así: {f['estado'] or pagos.PENDIENTE}" + (f" ({f['pagado_por']})" if f["pagado_por"] else ""), True)
            return
        sh.actualizar_pago(id_, **campos)
    except Exception as e:
        log(f"boton de pago: {type(e).__name__}")
        responder("No se pudo guardar (Google está ocupado). Intenta de nuevo en un momento.", True)
        return
    responder("Anotado")
    llamar(token, "editMessageReplyMarkup", {
        "chat_id": chat_id, "message_id": mensaje.get("message_id"),
        "reply_markup": json.dumps(pagos.cambiar_boton(mensaje.get("reply_markup"), cq.get("data"), nuevo)),
    })
    for chat in sh.telegram_pagos_chat_ids():
        enviar(token, chat, aviso)


NOMBRE_BOT = ""  # usuario del bot (sin @); se lee de Telegram al arrancar. Sirve para ignorar "/cmd@otro_bot" en grupos.


def procesar_mensaje(chat_id, texto: str, autorizados: list[str], es_privado: bool = True, nombre_bot: str = "",
                     usuario_id=None) -> "str | Documento | None":
    """Que responder a un mensaje (None = no responder; un Documento = mandar un archivo). Funcion pura respecto
    de Telegram: la usan el bot y las pruebas.

    En un GRUPO (es_privado=False) el bot solo contesta a comandos: la conversacion normal de las personas
    del grupo se ignora, y tambien los comandos dirigidos a otro bot ("/cmd@otro_bot")."""
    texto = (texto or "").strip()
    es_comando = texto.startswith("/")
    if not es_comando:
        return "Escribe /ayuda para ver los comandos." if es_privado and str(chat_id) in autorizados else None
    cabeza, _, argumento = texto.partition(" ")
    comando, _, destino = cabeza[1:].partition("@")
    comando = comando.lower()
    if destino and nombre_bot and destino.lower() != nombre_bot.lower():
        return None  # el comando es para otro bot del grupo
    es_de_pagos = str(chat_id) in sh.telegram_pagos_chat_ids()
    if comando in CMD_PAGOS and not es_de_pagos and str(chat_id) in autorizados:
        return "Ese comando solo funciona en el grupo de pagos."
    if es_de_pagos and comando != "id" and (comando in CMD_PAGOS or str(chat_id) not in autorizados):
        try:
            return responder_pagos(comando, argumento.strip())
        except Exception as e:
            log(f"error en /{comando}: {type(e).__name__}")
            return "⚠️ No pude leer la hoja de pagos ahora. Intenta de nuevo en un minuto."
    if comando == "id" or str(chat_id) not in autorizados:
        base = f"🆔 Tu chat id es <code>{chat_id}</code>."
        if usuario_id is not None:
            base += f"\n👤 Tu id de usuario es <code>{usuario_id}</code>."
        if str(chat_id) in autorizados:
            extra = "\nEste chat sí está autorizado para recibir alertas y usar los comandos."
            if usuario_id is not None and str(usuario_id) in sh.telegram_autorizadores():
                extra += "\n✅ Tú puedes autorizar y rechazar diferencias, y tomar o rechazar solicitudes e incidencias, con los botones de las alertas."
            return base + extra
        if es_de_pagos:
            return base + "\n✅ Este es el grupo de pagos: aquí funciona /deudas."
        return base + "\nPásaselo al administrador para que lo agregue y puedas usar el bot."
    try:
        return generar_respuesta(comando, argumento.strip())
    except Exception as e:
        log(f"error en /{comando}: {type(e).__name__}: {e}")
        return "⚠️ No pude leer los datos ahora (Google puede estar ocupado). Intenta de nuevo en un minuto."


def atender(token: str, update: dict) -> None:
    msg = update.get("message") or update.get("edited_message")
    if not msg or "chat" not in msg:
        return
    if time.time() - float(msg.get("date", 0)) > MENSAJES_MAS_VIEJOS_QUE:
        return
    chat_id = msg["chat"]["id"]
    es_privado = msg["chat"].get("type", "private") == "private"
    respuesta = procesar_mensaje(
        chat_id, msg.get("text", ""), sh.telegram_chat_ids(), es_privado, NOMBRE_BOT, (msg.get("from") or {}).get("id")
    )
    if isinstance(respuesta, Tarjetas):
        enviar_tarjetas(token, chat_id, respuesta)
    elif isinstance(respuesta, MensajePagos):
        enviar_pagos(token, chat_id, respuesta)
    elif isinstance(respuesta, Documento):
        if not enviar_documento(token, chat_id, respuesta):
            enviar(token, chat_id, "⚠️ Armé el PDF pero Telegram no me dejó enviarlo. Intenta de nuevo en un minuto.")
    elif respuesta:
        enviar(token, chat_id, respuesta)


# ---------------------------------------------------------------------
# Botones de las alertas: AUTORIZAR o RECHAZAR una diferencia desde Telegram
#
# Solo pueden los ids de usuario de TELEGRAM_AUTORIZADORES (el resto del grupo ve las alertas, pero el boton le responde que no tiene
# permiso). Telegram dice quien toco el boton, asi que la autorizacion queda a su nombre y con su id en la hoja Auditoria.
#   ✅ Autorizar -> pregunta el motivo (4 opciones) -> guarda el MISMO ajuste que el Dashboard (la diferencia pasa a "Autorizada").
#   ❌ Rechazar  -> queda registrado que NO se autoriza: se descuenta.
# Siempre se mira el estado ACTUAL antes de decidir (otra persona pudo haberla resuelto) y la alerta se edita para mostrar el resultado.
# ---------------------------------------------------------------------
MARCA_MOTIVO = "\n\n¿Con qué motivo autorizas?"
QUITAR_BOTONES = {"inline_keyboard": []}


def _botones_originales(clase: str, id_cierre: str) -> dict:
    return {"inline_keyboard": [[
        {"text": "✅ Autorizar", "callback_data": f"aut|{clase}|{id_cierre}"},
        {"text": "❌ Rechazar", "callback_data": f"rec|{clase}|{id_cierre}"},
    ]]}


def _botones_motivos(clase: str, id_cierre: str) -> dict:
    filas = [[{"text": m, "callback_data": f"mot|{i}|{clase}|{id_cierre}"}] for i, m in enumerate(sh.MOTIVOS_AUTORIZACION)]
    filas.append([{"text": "↩️ Cancelar", "callback_data": f"cnl|{clase}|{id_cierre}"}])
    return {"inline_keyboard": filas}


def _nombre_de(usuario: dict) -> str:
    nombre = " ".join(x for x in (usuario.get("first_name"), usuario.get("last_name")) if x)
    return nombre or usuario.get("username") or str(usuario.get("id", ""))


def _partes_del_boton(data) -> tuple[str, str, str, str]:
    """(accion, indice del motivo, clase, id_cierre) de lo que trae un boton; vacios si no es valido."""
    partes = str(data or "").split("|")
    if partes[0] == "mot" and len(partes) == 4:
        return "mot", partes[1], partes[2], partes[3]
    if partes[0] in ("aut", "rec", "cnl") and len(partes) == 3:
        return partes[0], "", partes[1], partes[2]
    return "", "", "", ""


def _con_estado(texto: str, estado: str) -> str:
    """El mensaje de la alerta con su linea de estado al dia."""
    return "\n".join(f"{sh.MARCA_ESTADO} {estado}" if x.startswith(sh.MARCA_ESTADO) else x for x in texto.split("\n"))


def decidir_boton(data, usuario: dict, autorizadores: list[str], caso: dict | None, rechazada: bool, texto: str, ahora) -> dict:
    """Que hacer con un boton tocado. Devuelve {toast, alerta (ventana de aviso), editar (texto nuevo o None), botones (o None),
    efectos: [('ajuste', datos) | ('auditoria', datos)]}. No escribe nada: lo hace atender_boton con lo que devuelve esto."""
    accion, indice, clase, id_cierre = _partes_del_boton(data)
    uid = str(usuario.get("id", ""))
    nombre = _nombre_de(usuario)
    if not accion:
        return {"toast": "Ese botón ya no es válido.", "alerta": True}
    if uid not in autorizadores:
        return {"toast": "No tienes permiso para autorizar diferencias. Escribe /id y pásale tu id de usuario al administrador.",
                "alerta": True}
    if caso is None:
        return {"toast": "No encontré esa diferencia (¿se borró el registro?).", "alerta": True}
    base = str(texto or "").split(MARCA_MOTIVO)[0]
    resuelta = bool(caso["autorizado"]) or abs(caso["restante"]) <= sh.UMBRAL_VERDE
    hora = f"{ahora:%d/%m %H:%M}"
    if accion == "cnl":
        return {"toast": "Cancelado.", "editar": base, "botones": _botones_originales(clase, id_cierre)}
    if resuelta:
        if accion == "rec":
            return {"toast": "Esa diferencia ya está autorizada: no se puede rechazar desde aquí.", "alerta": True}
        return {"toast": "Ya estaba autorizada.", "editar": _con_estado(base, sh.DEC_AUTORIZADA) + "\n\nℹ️ Esta diferencia ya estaba autorizada.",
                "botones": QUITAR_BOTONES}
    if accion == "aut":
        return {"toast": "Elige el motivo.", "editar": base + MARCA_MOTIVO, "botones": _botones_motivos(clase, id_cierre)}
    if accion == "mot":
        try:
            motivo = sh.MOTIVOS_AUTORIZACION[int(indice)]
        except (ValueError, IndexError):
            return {"toast": "Ese motivo ya no es válido.", "alerta": True}
        ajuste = {
            **caso["ajuste"], "monto": caso["restante"], "motivo": f"{motivo} (desde Telegram)",
            "autorizado_por": f"{nombre} (Telegram)", "repuso": "", "id_caso": caso["id_cierre"], "quien_id": uid,
        }
        return {
            "toast": "Autorizada ✅", "editar": f"{_con_estado(base, sh.DEC_AUTORIZADA)}\n\n✅ Autorizada por {nombre} · {motivo} · {hora}",
            "botones": QUITAR_BOTONES,
            "efectos": [("ajuste", ajuste)],
        }
    # accion == "rec"
    if rechazada:
        return {"toast": "Ya estaba rechazada.", "editar": _con_estado(base, sh.DEC_RECHAZADA) + "\n\nℹ️ Esta diferencia ya estaba rechazada.",
                "botones": QUITAR_BOTONES}
    auditoria = {
        "accion": sh.ACCION_RECHAZO, "origen": "Telegram", "quien": nombre, "quien_id": uid, "tipo": caso["tipo"],
        "id_cierre": caso["id_cierre"], "local": caso["local"], "fecha": caso["fecha"].isoformat(), "monto": caso["diferencia"],
        "detalle": "No se autoriza: se descuenta (rechazada desde Telegram)",
    }
    # las grandes no entran solas al descuento (la politica las aparta): hay que decirlo
    grande = abs(float(caso["diferencia"])) >= rp.POL_GRANDE
    consecuencia = "monto grande, el descuento lo aplicas tú" if grande else "se descuenta"
    return {
        "toast": f"Rechazada: {consecuencia}.",
        "editar": f"{_con_estado(base, sh.DEC_RECHAZADA)}\n\n❌ Rechazada por {nombre}: {consecuencia} · {hora}",
        "botones": QUITAR_BOTONES, "efectos": [("auditoria", auditoria)],
    }


def _ejecutar_efectos(efectos: list, ahora) -> None:
    for tipo, datos in efectos:
        if tipo == "ajuste":
            sh.guardar_ajuste({"id": sh.nuevo_id(), "timestamp": ahora.isoformat(timespec="seconds"), **datos}, origen="Telegram")
        else:
            sh.registrar_auditoria(datos)


# ---------------------------------------------------------------------
# Botones de una SOLICITUD de dinero o de una INCIDENCIA nueva: Tomar / Rechazar (mismas personas que las diferencias)
#   🙋 Tomar    -> incidencia: pasa a "En gestión". Solicitud: queda anotado quien la atiende, pero sigue "Solicitada": pasar a
#                  "En proceso" exige verificar en camara, y eso se hace en el Dashboard.
#   ❌ Rechazar -> pregunta el motivo y la cancela; el local ve el motivo en la app.
# ---------------------------------------------------------------------
MARCA_RECHAZO = "\n\n¿Por qué la rechazas?"
MARCA_PEDIDO = "\n\n👉 "
MOTIVOS_RECHAZO = {
    sh.CLASE_SOLICITUD: ["Ya se atendió", "Por ahora no hay disponible", "Monto o datos incorrectos: vuelve a pedirla", "No corresponde"],
    sh.CLASE_INCIDENCIA: ["Ya se solucionó", "Reporte repetido", "Faltan datos: vuelve a reportarla", "No corresponde"],
}


def _partes_de_pedido(data) -> tuple[str, str, str, str]:
    """(accion, indice del motivo, clase, id) de un boton de solicitud o incidencia; vacios si no lo es."""
    p = str(data or "").split("|")
    if p[0] == "mnp" and len(p) == 4 and p[2] in MOTIVOS_RECHAZO:
        return p[0], p[1], p[2], p[3]
    if p[0] in ("tom", "nop", "vol") and len(p) == 3 and p[1] in MOTIVOS_RECHAZO:
        return p[0], "", p[1], p[2]
    return "", "", "", ""


def decidir_pedido(data, usuario: dict, autorizadores: list[str], fila: dict | None, texto: str, ahora) -> dict:
    """Que hacer con un boton de solicitud o incidencia. `fila`: como esta AHORA en la hoja. No escribe nada: devuelve lo mismo
    que decidir_boton, con 'efecto' = ('tomar', quien) | ('rechazar', quien, motivo)."""
    accion, indice, clase, id_ = _partes_de_pedido(data)
    if str(usuario.get("id", "")) not in autorizadores:
        return {"toast": "No tienes permiso para atender esto. Escribe /id y pásale tu id de usuario al administrador.", "alerta": True}
    if fila is None:
        return {"toast": "No lo encontré en la hoja (¿se borró la fila?).", "alerta": True}
    es_sol = clase == sh.CLASE_SOLICITUD
    base = str(texto or "").split(MARCA_RECHAZO)[0].split(MARCA_PEDIDO)[0]
    quien, hora = _nombre_de(usuario), f"{ahora:%d/%m %H:%M}"
    estado = str(fila["estado"]).strip()
    tomo = str(fila.get("tomada_por" if es_sol else "gestionado_por", "") or "").strip()
    abierta = estado in (("Solicitada",) if es_sol else ("Reportada", "En gestión"))
    con_nota = lambda nota: base + MARCA_PEDIDO + nota  # noqa: E731
    if not abierta:
        return {"toast": f"Ya está «{estado}»: no se cambió nada.", "alerta": True, "editar": con_nota(f"Estado: {estado}"),
                "botones": QUITAR_BOTONES}
    ya_tomada = bool(tomo) if es_sol else estado == "En gestión"
    if accion == "vol" or (accion == "tom" and ya_tomada):
        return {
            "toast": "Cancelado." if accion == "vol" else f"Ya la tomó {tomo or 'otra persona'}.", "alerta": accion == "tom",
            "editar": con_nota(f"La atiende {tomo or 'administración'}") if ya_tomada else base,
            "botones": sh.botones_de_pedido(clase, id_, tomar=not ya_tomada),
        }
    if accion == "tom":
        falta = "\nFalta verificar en cámara y completarla en Dashboard → 📨 Solicitudes." if es_sol else ""
        return {"toast": "La tomaste ✅", "editar": con_nota(f"La atiende {quien} · {hora}{falta}"),
                "botones": sh.botones_de_pedido(clase, id_, tomar=False), "efecto": ("tomar", quien)}
    motivos = MOTIVOS_RECHAZO[clase]
    if accion == "nop":
        filas = [[{"text": m, "callback_data": f"mnp|{n}|{clase}|{id_}"}] for n, m in enumerate(motivos)]
        filas.append([{"text": "↩️ Volver", "callback_data": f"vol|{clase}|{id_}"}])
        return {"toast": "Elige el motivo.", "editar": base + MARCA_RECHAZO, "botones": {"inline_keyboard": filas}}
    if not indice.isdigit() or int(indice) >= len(motivos):
        return {"toast": "Ese motivo ya no es válido.", "alerta": True}
    motivo = motivos[int(indice)]
    return {"toast": "Rechazada.", "editar": con_nota(f"❌ Rechazada por {quien}: {motivo} · {hora}"), "botones": QUITAR_BOTONES,
            "efecto": ("rechazar", quien, motivo)}


def _aplicar_pedido(clase: str, id_: str, efecto: tuple) -> None:
    accion, quien = efecto[0], f"{efecto[1]} (Telegram)"
    if clase == sh.CLASE_SOLICITUD:
        if accion == "tomar":
            sh.solicitud_tomar(id_, quien)
        else:
            sh.solicitud_cancelada(id_, f"Rechazada por {quien}: {efecto[2]}")
    elif accion == "tomar":
        sh.incidencia_tomar(id_, quien)
    else:
        sh.incidencia_cancelar(id_, quien, f"Rechazada: {efecto[2]}", por_local=False)


def atender_pedido(token: str, cq: dict) -> None:
    """Un boton tocado en el aviso de una solicitud o de una incidencia."""
    usuario, mensaje = cq.get("from") or {}, cq.get("message") or {}
    _, _, clase, id_ = _partes_de_pedido(cq.get("data"))
    autorizadores = sh.telegram_autorizadores()

    def responder(texto: str, alerta: bool = False) -> None:
        llamar(token, "answerCallbackQuery", {"callback_query_id": cq.get("id", ""), "text": texto, "show_alert": "true" if alerta else "false"})

    fila = None
    if str(usuario.get("id", "")) in autorizadores:
        try:  # siempre se mira como esta AHORA: otra persona pudo haberla atendido
            lector = sh.get_solicitudes_df if clase == sh.CLASE_SOLICITUD else sh.get_incidencias_df
            lector.clear()
            df = lector()
            propias = df[df["id"].astype(str) == id_] if not df.empty else df
            fila = None if propias.empty else propias.iloc[0].to_dict()
        except Exception as e:
            log(f"boton de pedido: no pude leer los datos ({type(e).__name__}: {e})")
            responder("No pude leer los datos (Google está ocupado). Intenta de nuevo en un momento.", True)
            return
    r = decidir_pedido(cq.get("data"), usuario, autorizadores, fila, mensaje.get("text", ""), sh.ahora_local().replace(tzinfo=None))
    if r.get("efecto"):
        try:
            _aplicar_pedido(clase, id_, r["efecto"])
        except Exception as e:
            log(f"boton de pedido: no pude guardar ({type(e).__name__}: {e})")
            responder("No se pudo guardar (Google está ocupado). Intenta de nuevo en un momento.", True)
            return
        log(f"pedido {clase} {id_}: {r['efecto'][0]} por {_nombre_de(usuario)} ({usuario.get('id')})")
    responder(r["toast"], bool(r.get("alerta")))
    chat_id, mensaje_id = (mensaje.get("chat") or {}).get("id"), mensaje.get("message_id")
    if r.get("editar") is not None and chat_id is not None and mensaje_id is not None:
        llamar(token, "editMessageText", {"chat_id": chat_id, "message_id": mensaje_id, "text": r["editar"],
                                          "reply_markup": json.dumps(r["botones"])})


def atender_boton(token: str, update: dict) -> None:
    """Un boton tocado en una alerta (update de tipo callback_query)."""
    cq = update.get("callback_query") or {}
    if pagos.partes_del_boton(cq.get("data"))[0]:
        atender_pago(token, cq)
        return
    if _partes_de_pedido(cq.get("data"))[0]:
        atender_pedido(token, cq)
        return
    usuario = cq.get("from") or {}
    mensaje = cq.get("message") or {}
    chat_id, mensaje_id = (mensaje.get("chat") or {}).get("id"), mensaje.get("message_id")
    _, _, clase, id_cierre = _partes_del_boton(cq.get("data"))

    def responder(texto: str, alerta: bool = False) -> None:
        llamar(token, "answerCallbackQuery", {"callback_query_id": cq.get("id", ""), "text": texto, "show_alert": "true" if alerta else "false"})

    ahora = sh.ahora_local().replace(tzinfo=None)
    caso, rechazada = None, False
    if str(usuario.get("id", "")) in sh.telegram_autorizadores() and clase and id_cierre:
        try:
            sh.get_ajustes_df.clear()
            sh.get_auditoria_df.clear()
            registros = _fresco(sh.get_registros_df)
            caso = sh.caso_de_diferencia(registros, sh.get_ajustes_df(), clase, id_cierre)
            rechazada = bool(caso) and (caso["tipo"], id_cierre) in sh.rechazadas_de(sh.get_auditoria_df())
        except Exception as e:
            log(f"boton: no pude leer los datos ({type(e).__name__}: {e})")
            responder("No pude leer los datos (Google está ocupado). Intenta de nuevo en un momento.", True)
            return
    r = decidir_boton(cq.get("data"), usuario, sh.telegram_autorizadores(), caso, rechazada, mensaje.get("text", ""), ahora)
    try:
        _ejecutar_efectos(r.get("efectos", []), ahora)
    except Exception as e:
        log(f"boton: no pude guardar ({type(e).__name__}: {e})")
        responder("No se pudo guardar (Google está ocupado). Intenta de nuevo en un momento.", True)
        return
    responder(r.get("toast", ""), bool(r.get("alerta")))
    if r.get("editar") is not None and chat_id is not None and mensaje_id is not None:
        llamar(token, "editMessageText", {
            "chat_id": chat_id, "message_id": mensaje_id, "text": r["editar"],
            "reply_markup": json.dumps(r.get("botones") if r.get("botones") is not None else QUITAR_BOTONES),
        })
    if r.get("efectos"):
        log(f"diferencia {r['efectos'][0][0]} por {_nombre_de(usuario)} ({usuario.get('id')}): caso {id_cierre}")


# ---------------------------------------------------------------------
# Avisos programados: resumen de cada noche y turnos sin cerrar
# ---------------------------------------------------------------------
REVISION_TURNOS_CADA = 900  # segundos (15 min)
REVISION_INCIDENCIAS_CADA = 300  # segundos (5 min): el plazo mas corto es de 15 min
REVISION_PAGOS_CADA = 900  # segundos (15 min)
HORAS_AVISO_PAGOS = (9, 21)  # los avisos de pagos salen entre las 9:00 y las 21:00
REVISION_NOTAS_CADA = 600  # segundos (10 min): las notas del correo no corren prisa


def enviar_a_todos(token: str, texto: str) -> None:
    for chat in sh.telegram_chat_ids():
        enviar(token, chat, texto)


def _clave_estado(base: str, grupo) -> str:
    """La clave del estado del bot para un ciclo: el de siempre conserva la de antes; los propios llevan su corte y pago."""
    return base if tuple(grupo) == cuadre.CICLO_POR_DEFECTO else f"{base}_c{grupo[0]}p{grupo[1]}"


def hora_resumen() -> int | None:
    """Minutos desde medianoche a los que se manda SOLO el resumen del dia (RESUMEN_DIARIO_HORA, 'HH:MM', por ejemplo
    '22:00'). Por defecto NO se manda solo: sale cuando alguien escribe /resumen."""
    valor = (sh._secreto("resumen_diario_hora", "RESUMEN_DIARIO_HORA") or "off").strip().lower()
    if valor in ("off", "no", "0", "apagado"):
        return None
    try:
        h, m = valor.split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return 22 * 60


def dia_liquidacion() -> int | None:
    """None si la liquidacion automatica (la de TODOS) esta apagada, que es lo normal: cada trabajador tiene su hoja el dia
    de corte. Con LIQUIDACION_DIA = 'auto' vuelve a salir la VISPERA del pago de
    cada ciclo (con el ciclo de siempre, el ultimo dia del mes, a las 21:30): cada trabajador con SU dia de pago."""
    valor = (sh._secreto("liquidacion_dia", "LIQUIDACION_DIA") or "off").strip().lower()
    return None if valor in ("off", "no", "0", "apagado") else 31


def dia_liquidacion_final() -> int | None:
    """Dia del mes en que se manda una SEGUNDA liquidacion del ciclo ya cerrado, con lo autorizado hasta entonces
    (LIQUIDACION_FINAL_DIA; apagada por defecto porque el descuento ya se aplico en el pago del dia 1; un numero la prende)."""
    valor = (sh._secreto("liquidacion_final_dia", "LIQUIDACION_FINAL_DIA") or "off").strip().lower()
    if valor in ("off", "no", "0", "apagado"):
        return None
    try:
        return min(max(int(valor), 1), 28)
    except ValueError:
        return 3


def hora_liquidacion_final() -> int:
    """Minutos desde medianoche (LIQUIDACION_FINAL_HORA, 'HH:MM'; 10:00 por defecto)."""
    valor = (sh._secreto("liquidacion_final_hora", "LIQUIDACION_FINAL_HORA") or "10:00").strip()
    try:
        h, m = valor.split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return 10 * 60


def hora_liquidacion() -> int:
    """Minutos desde medianoche (LIQUIDACION_HORA, 'HH:MM'; 21:30 por defecto)."""
    valor = (sh._secreto("liquidacion_hora", "LIQUIDACION_HORA") or "21:30").strip()
    try:
        h, m = valor.split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return 21 * 60 + 30


def silencio_incidencias():
    """Horas en las que el bot NO manda recordatorios de incidencias (INCIDENCIAS_SILENCIO, '22:00-07:00' por
    defecto; 'off' los manda a cualquier hora). Devuelve (desde, hasta) en minutos o None."""
    valor = (sh._secreto("incidencias_silencio", "INCIDENCIAS_SILENCIO") or "").strip().lower()
    if valor in ("off", "no", "0", "apagado"):
        return None
    try:
        a, b = valor.split("-")
        (h1, m1), (h2, m2) = a.split(":"), b.split(":")
        return int(h1) * 60 + int(m1), int(h2) * 60 + int(m2)
    except ValueError:
        return sh.SILENCIO_INCIDENCIAS


def hora_hojas_corte() -> int | None:
    """Minutos desde medianoche a los que, el DIA DE CORTE, se manda la hoja de cada cajero (HOJAS_CORTE_HORA, 'HH:MM';
    23:00 por defecto). None si es 'off'."""
    valor = (sh._secreto("hojas_corte_hora", "HOJAS_CORTE_HORA") or "23:00").strip().lower()
    if valor == "off":
        return None
    try:
        horas, minutos = valor.split(":")
        return int(horas) * 60 + int(minutos)
    except ValueError:
        return 23 * 60


def corte_que_toca(ahora, corte: int, minutos: int):
    """La fecha de corte cuyas hojas toca mandar ahora: hoy (desde la hora fijada) o ayer (si el bot estaba apagado).
    None si no es ninguna."""
    def es_corte(dia):
        siguiente = (dia.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        return dia.day == min(corte, (siguiente - dt.timedelta(days=1)).day)

    hoy = ahora.date()
    if es_corte(hoy) and ahora.hour * 60 + ahora.minute >= minutos:
        return hoy
    ayer = hoy - dt.timedelta(days=1)
    return ayer if es_corte(ayer) else None


def dia_pdf_diferencias() -> int | None:
    """None si el PDF automatico de diferencias de TODOS esta apagado, que es lo normal. Con PDF_DIFERENCIAS_DIA = 'auto'
    sale solo el DIA SIGUIENTE al
    corte de cada ciclo (con el ciclo de siempre, el 29), a la hora de PDF_DIFERENCIAS_HORA."""
    valor = (sh._secreto("pdf_diferencias_dia", "PDF_DIFERENCIAS_DIA") or "off").strip().lower()
    return None if valor in ("off", "no", "0", "apagado") else 29


def hora_pdf_diferencias() -> int:
    """Minutos desde medianoche (PDF_DIFERENCIAS_HORA, 'HH:MM'; 10:00 por defecto)."""
    valor = (sh._secreto("pdf_diferencias_hora", "PDF_DIFERENCIAS_HORA") or "10:00").strip()
    try:
        h, m = valor.split(":")
        return int(h) * 60 + int(m)
    except ValueError:
        return 10 * 60


def horas_turno_abierto() -> float:
    """Horas con la Apertura sin Cierre desde las que se avisa (ALERTA_TURNO_ABIERTO_HORAS; 8.5, igual
    que el Dashboard)."""
    try:
        return float(sh._secreto("alerta_turno_abierto_horas", "ALERTA_TURNO_ABIERTO_HORAS") or 8.5)
    except ValueError:
        return 8.5


class Programador:
    """Revisa cada vuelta del bot si toca mandar el resumen de la noche o avisar de un turno sin
    cerrar. Lo ya enviado se guarda en la hoja 'Bot' para que un reinicio no repita avisos."""

    def __init__(self, token: str):
        self.token = token
        self.estado: dict | None = None
        self.proxima_revision_turnos = 0.0
        self.proximo_intento_resumen = 0.0
        self.proximo_intento_liquidacion = 0.0
        self.proximo_intento_final = 0.0
        self.proxima_revision_incidencias = 0.0
        self.proxima_revision_solicitudes = 0.0
        self.proximo_intento_pdf = 0.0
        self.proximo_intento_hojas = 0.0
        self.proxima_revision_notas = 0.0
        self.proxima_revision_pagos = 0.0
        self.proximo_intento_informe_pagos = 0.0
        self.proximo_intento_odoo = 0.0
        self.proximo_intento_recordatorio = 0.0
        self.pagos_avisados: set = set()  # por si Telegram lo acepto pero la hoja no se pudo escribir: no repetir

    def _cargar(self) -> None:
        try:
            self.estado = sh.leer_estado_bot()
        except Exception as e:
            log(f"no se pudo leer el estado del bot ({type(e).__name__}); se reintenta")
            self.estado = None

    def tick(self, ahora=None) -> None:
        self._pagos(ahora or sh.ahora_local().replace(tzinfo=None))
        if not sh.telegram_chat_ids():
            return
        if self.estado is None:
            self._cargar()
            if self.estado is None:
                return
        ahora = ahora or sh.ahora_local().replace(tzinfo=None)
        self._calendario()
        self._resumen(ahora)
        self._liquidacion(ahora)
        self._liquidacion_final(ahora)
        self._turnos(ahora)
        self._incidencias(ahora)
        self._solicitudes(ahora)
        self._pdf_diferencias(ahora)
        self._hojas_corte(ahora)
        self._notas_correo(ahora)
        self._avance_odoo(ahora)
        self._recordatorio_pagos(ahora)
        self._informe_pagos(ahora)

    def _pagos(self, ahora) -> None:
        """Avisa al grupo de pagos lo que vence. Lo avisado se anota en la propia hoja, y solo si Telegram lo acepto."""
        if time.time() < self.proxima_revision_pagos or not HORAS_AVISO_PAGOS[0] <= ahora.hour < HORAS_AVISO_PAGOS[1]:
            return
        self.proxima_revision_pagos = time.time() + REVISION_PAGOS_CADA
        try:
            if not sh.pagos_configurado():
                return
            tocan = [(f, m) for f, m in pagos.por_avisar(_fresco(sh.get_pagos_df), ahora.date())
                     if (f["id"], m) not in self.pagos_avisados]
            if not tocan:
                return
            filas = [f for f, _ in tocan]
            mensaje = MensajePagos(pagos.texto_aviso(filas, ahora.date()), pagos.teclado(filas))
            llegaron = [enviar_pagos(self.token, chat, mensaje) for chat in sh.telegram_pagos_chat_ids()]
            if not any(llegaron):
                return
            self.pagos_avisados |= {(f["id"], m) for f, m in tocan}
            for f, marca in tocan:
                sh.actualizar_pago(f["id"], ultimo_aviso=marca)
            log(f"pagos avisados: {len(tocan)}")
        except Exception as e:
            log(f"avisos de pagos: {type(e).__name__}")

    def _avance_odoo(self, ahora) -> None:
        """Una vez por dia (desde las 23:00, o al volver si estuvo apagado) lee de Odoo las ventas y compras del mes. No manda
        mensajes, salvo que haya que arreglar la clave: eso se avisa una vez por dia al grupo de pagos."""
        fecha = odoo_avance.fecha_completa(ahora)
        if (fecha.isoformat() in self.estado.get("avance_odoo", []) or time.time() < self.proximo_intento_odoo
                or not sh.pagos_configurado() or not sh.odoo_configurado()):
            return
        self.proximo_intento_odoo = time.time() + 1800
        try:
            sh.actualizar_avance_odoo(fecha)
            self.estado["avance_odoo"] = [fecha.isoformat()]
            sh.guardar_estado_bot("avance_odoo", fecha.isoformat(), unico=True)
            log(f"avance leido de Odoo ({fecha})")
        except (odoo_avance.ClaveRechazada, odoo_avance.DatosIncompletos) as e:
            log(f"avance de Odoo: {type(e).__name__}")
            hoy = ahora.date().isoformat()
            if hoy in self.estado.get("aviso_odoo", []) or not HORAS_AVISO_PAGOS[0] <= ahora.hour < HORAS_AVISO_PAGOS[1]:
                return
            motivo = ("Odoo no aceptó la clave: puede haber vencido." if isinstance(e, odoo_avance.ClaveRechazada)
                      else "Odoo no mostró las ventas o las compras: revisa los permisos del usuario de la clave.")
            for chat in sh.telegram_pagos_chat_ids():
                enviar(self.token, chat, f"⚠️ No se actualizó el IGV y la renta. {motivo}")
            self.estado["aviso_odoo"] = [hoy]
            sh.guardar_estado_bot("aviso_odoo", hoy, unico=True)
        except Exception as e:
            log(f"avance de Odoo: {type(e).__name__}")

    def _recordatorio_pagos(self, ahora) -> None:
        """Los dias 8 y 23 recuerda al grupo de pagos actualizar los datos antes del informe."""
        fecha = pagos.recordatorio_que_toca(ahora.date())
        if (not fecha or fecha in self.estado.get("recordatorio_pagos", []) or time.time() < self.proximo_intento_recordatorio
                or not HORAS_AVISO_PAGOS[0] <= ahora.hour < HORAS_AVISO_PAGOS[1] or not sh.pagos_configurado()):
            return
        self.proximo_intento_recordatorio = time.time() + 600
        try:
            mensaje = MensajePagos(pagos.texto_recordatorio(ahora.date(), sh.odoo_configurado()), None)
            if not sum(enviar_pagos(self.token, chat, mensaje) for chat in sh.telegram_pagos_chat_ids()):
                return
            self.estado["recordatorio_pagos"] = [fecha]
            sh.guardar_estado_bot("recordatorio_pagos", fecha, unico=True)
        except Exception as e:
            log(f"recordatorio de pagos: {type(e).__name__}")

    def _informe_pagos(self, ahora) -> None:
        """El PDF de pagos de los dias 10 y 25, una vez por fecha, solo al grupo de pagos."""
        fecha = pagos.informe_que_toca(ahora.date())
        if (not fecha or fecha in self.estado.get("informe_pagos", []) or time.time() < self.proximo_intento_informe_pagos
                or not HORAS_AVISO_PAGOS[0] <= ahora.hour < HORAS_AVISO_PAGOS[1] or not sh.pagos_configurado()):
            return
        self.proximo_intento_informe_pagos = time.time() + 600
        try:
            doc = _documento_pagos(_fresco(sh.get_pagos_df), ahora)
            if not sum(enviar_documento(self.token, chat, doc) for chat in sh.telegram_pagos_chat_ids()):
                return
            self.estado["informe_pagos"] = [fecha]
            sh.guardar_estado_bot("informe_pagos", fecha, unico=True)
            log(f"informe de pagos enviado ({fecha})")
        except Exception as e:
            log(f"informe de pagos: {type(e).__name__}")

    def _calendario(self) -> None:
        """Antes de usar los ciclos, trae de Calendario los dias de pago (sin mandar mensajes; como mucho cada 5 min)."""
        try:
            resultado = sh.sincronizar_calendario()
            if resultado and resultado["error"]:
                log(resultado["error"])
        except Exception as e:
            log(f"calendario: {type(e).__name__}: {e}")

    def _resumen(self, ahora) -> None:
        minutos = hora_resumen()
        hoy = ahora.date().isoformat()
        if minutos is None or ahora.hour * 60 + ahora.minute < minutos:
            return
        if hoy in self.estado.get("ultimo_resumen", []) or time.time() < self.proximo_intento_resumen:
            return
        try:
            enviar_a_todos(self.token, generar_respuesta("resumen", ""))
            sh.guardar_estado_bot("ultimo_resumen", hoy, unico=True)
            self.estado["ultimo_resumen"] = [hoy]
            log("resumen del día enviado")
        except Exception as e:
            log(f"resumen del día: {type(e).__name__}: {e}")
            self.proximo_intento_resumen = time.time() + 600

    def _grupos_ciclo(self) -> list:
        """Los ciclos (corte, pago) distintos en uso entre las personas de la hoja Personal y de los registros; el de quienes no
        tienen ciclo (fin de mes, 1) va primero y solo sale si hay alguien con ese ciclo."""
        personal = _personal_df()
        nombres = set()
        if personal is not None and not personal.empty:
            nombres |= set(personal.loc[personal["nombre"] != "", "nombre"])
        try:
            registros = _fresco(sh.get_registros_df)
            if hasattr(registros, "columns") and "nombre" in registros.columns:
                nombres |= set(registros["nombre"].dropna().astype(str)) - {""}
        except Exception:
            pass
        return rp.grupos_de_ciclo(personal, nombres)

    def _liquidacion(self, ahora) -> None:
        """La liquidacion de DESCUENTOS (ciclo recien cerrado), una vez por ciclo, la VISPERA del pago a las 21:30 (con el
        ciclo de siempre, el ultimo dia del mes), para aplicarla en ese pago. Cada ciclo distinto (hoja Personal) sale por
        separado, con su propia fecha. Si el bot estaba apagado, sale en cuanto vuelve, hasta el dia del pago."""
        if dia_liquidacion() is None:
            return
        grupos = self._grupos_ciclo()
        hoy = ahora.date()
        for g in grupos:
            m = cuadre.momentos_del_ciclo(hoy, *g)
            if hoy < m["vispera"] or hoy > m["dia_pago"]:
                continue
            if hoy == m["vispera"] and ahora.hour * 60 + ahora.minute < hora_liquidacion():
                continue
            clave, mes = _clave_estado("ultima_liquidacion", g), m["fin"].strftime("%Y-%m")
            if mes in self.estado.get(clave, []) or time.time() < self.proximo_intento_liquidacion:
                continue
            try:
                solo_el_de_siempre = len(grupos) == 1 and g == cuadre.CICLO_POR_DEFECTO
                enviar_a_todos(self.token, generar_respuesta("liquidacion", "ciclo" if solo_el_de_siempre else f"ciclo @{g[0]}-{g[1]}"))
                sh.guardar_estado_bot(clave, mes, unico=True)
                self.estado[clave] = [mes]
                log(f"liquidación del ciclo enviada ({cuadre.etiqueta_grupo_ciclo(*g)})")
            except Exception as e:
                log(f"liquidación del ciclo: {type(e).__name__}: {e}")
                self.proximo_intento_liquidacion = time.time() + 600

    def _liquidacion_final(self, ahora) -> None:
        """Segunda liquidacion del ciclo ya cerrado (solo si LIQUIDACION_FINAL_DIA esta prendida), con lo
        autorizado hasta ese dia y la lista de lo que sigue sin autorizar. Si el bot estaba apagado, sale al volver,
        hasta 7 dias despues; luego ya no (seria una sorpresa tardia)."""
        dia = dia_liquidacion_final()
        if dia is None:
            return
        grupos = self._grupos_ciclo()
        for g in grupos:
            m = cuadre.momentos_del_ciclo(ahora.date(), *g)
            c_desde, c_hasta = m["desde"], m["fin"]
            objetivo = m["dia_pago"] + dt.timedelta(days=dia - 1)   # con el pago el dia 1, es el dia `dia` del mes
            if ahora.date() < objetivo or ahora.date() > objetivo + dt.timedelta(days=7):
                continue
            if ahora.date() == objetivo and ahora.hour * 60 + ahora.minute < hora_liquidacion_final():
                continue
            clave, mes = _clave_estado("ultima_liquidacion_final", g), c_hasta.strftime("%Y-%m")
            if mes in self.estado.get(clave, []) or time.time() < self.proximo_intento_final:
                continue
            try:
                registros = _fresco(sh.get_registros_df)
                hay_datos = not registros.empty and bool(
                    ((registros["fecha"] >= c_desde) & (registros["fecha"] <= c_hasta)).any()
                )
                if hay_datos:
                    solo_el_de_siempre = len(grupos) == 1 and g == cuadre.CICLO_POR_DEFECTO
                    enviar_a_todos(self.token, generar_respuesta("liquidacion", "ciclo" if solo_el_de_siempre else f"ciclo @{g[0]}-{g[1]}"))
                    log("liquidación final del ciclo enviada")
                sh.guardar_estado_bot(clave, mes, unico=True)
                self.estado[clave] = [mes]
            except Exception as e:
                log(f"liquidación final: {type(e).__name__}: {e}")
                self.proximo_intento_final = time.time() + 600

    def _turnos(self, ahora) -> None:
        if time.time() < self.proxima_revision_turnos:
            return
        self.proxima_revision_turnos = time.time() + REVISION_TURNOS_CADA
        try:
            avisados = set(self.estado.get("turno_avisado", []))
            registros = _fresco(sh.get_registros_df)
            for t in rp.turnos_sin_cerrar(registros, ahora, horas_turno_abierto()):
                if t["id"] in avisados:
                    continue
                enviar_a_todos(self.token, rp.texto_turno_sin_cerrar(t))
                sh.guardar_estado_bot("turno_avisado", t["id"], unico=False)
                self.estado.setdefault("turno_avisado", []).append(t["id"])
                log(f"aviso de turno sin cerrar: {t['local']} {t['turno']} {t['fecha']}")
        except Exception as e:
            log(f"revisión de turnos: {type(e).__name__}: {e}")

    def _pdf_diferencias(self, ahora) -> None:
        """El PDF de diferencias del ciclo recien cerrado, una vez por ciclo (el dia siguiente al corte, a las 10:00; con el
        ciclo de siempre, el 29), para revisar y autorizar antes de la liquidacion. Cada ciclo propio (hoja Personal) sale con
        su fecha y solo con su gente. Si el bot estaba apagado, sale en cuanto vuelve, hasta 7 dias despues."""
        if dia_pdf_diferencias() is None:
            return
        hoy = ahora.date()
        for g in self._grupos_ciclo():
            fin = cuadre.ciclo_cerrado(hoy, g[0])[1]
            toca = fin + dt.timedelta(days=1)   # el dia siguiente al corte
            if hoy < toca or hoy > toca + dt.timedelta(days=7):
                continue
            if hoy == toca and ahora.hour * 60 + ahora.minute < hora_pdf_diferencias():
                continue
            clave, mes = _clave_estado("ultimo_pdf_dif", g), fin.strftime("%Y-%m")
            if mes in self.estado.get(clave, []) or time.time() < self.proximo_intento_pdf:
                continue
            try:
                resultado = _pdf_diferencias("ciclo" if g == cuadre.CICLO_POR_DEFECTO else f"ciclo @{g[0]}-{g[1]}", hoy)
                if isinstance(resultado, Documento):
                    if enviar_documento_a_todos(self.token, resultado) == 0:
                        raise RuntimeError("Telegram no aceptó el archivo")
                else:  # por ejemplo, todavia no hay registros: se manda el aviso en texto
                    enviar_a_todos(self.token, resultado)
                sh.guardar_estado_bot(clave, mes, unico=True)
                self.estado[clave] = [mes]
                log(f"PDF de diferencias del ciclo enviado ({cuadre.etiqueta_grupo_ciclo(*g)})")
            except Exception as e:
                log(f"PDF de diferencias: {type(e).__name__}: {e}")
                self.proximo_intento_pdf = time.time() + 600

    def _hojas_corte(self, ahora) -> None:
        """El dia de corte de cada trabajador manda su hoja (PDF) del ciclo que cierra ese dia. Solo a quien tiene registros
        en el ciclo, una vez por persona y corte."""
        minutos = hora_hojas_corte()
        if minutos is None or time.time() < self.proximo_intento_hojas:
            return
        try:
            mapa = rp.ciclos_por_persona(_personal_df())
            grupos = {cuadre.CICLO_POR_DEFECTO, *mapa.values()}
            toca = {g: fin for g in grupos if (fin := corte_que_toca(ahora, g[0], minutos))}
            if not toca:
                return
            registros, ajustes = _fresco(sh.get_registros_df, sh.get_ajustes_df)
            if registros is None or registros.empty:
                return
            enviadas = set(self.estado.get("hoja_corte", []))
            for g, fin in sorted(toca.items()):
                desde, hasta, titulo = cuadre.ciclo_cerrado(fin + dt.timedelta(days=1), g[0])
                del_ciclo = registros[(registros["fecha"] >= desde) & (registros["fecha"] <= hasta)]
                for persona in hoja.nombres_de(del_ciclo):
                    marca = f"{rp._clave(persona)}|{hasta}"
                    if rp.ciclo_de_persona(mapa, persona) != g or marca in enviadas:
                        continue
                    resumen = _resumen_hoja(registros, ajustes, persona, desde, hasta)
                    doc = _documento_hoja(registros, ajustes, persona, desde, hasta, f"Ciclo {titulo}", resumen)
                    if enviar_documento_a_todos(self.token, doc) == 0:
                        raise RuntimeError("Telegram no aceptó el archivo")
                    sh.guardar_estado_bot("hoja_corte", marca, unico=False)
                    self.estado.setdefault("hoja_corte", []).append(marca)
                    enviadas.add(marca)
                    log(f"hoja del corte enviada: {persona} ({titulo})")
        except Exception as e:
            log(f"hojas del corte: {type(e).__name__}: {e}")
            self.proximo_intento_hojas = time.time() + 600

    def _notas_correo(self, ahora) -> None:
        """Avisa cuando el script del correo (apps_script/) cargo notas NPS nuevas o cambiadas en la hoja Notas, o
        dejo un terminal sin asignar. La marca de lo ya avisado es la hora de la ultima nota (hoja Bot)."""
        if time.time() < self.proxima_revision_notas:
            return
        self.proxima_revision_notas = time.time() + REVISION_NOTAS_CADA
        try:
            notas, sin_local = _fresco(sh.get_notas_df), _fresco(sh.get_notas_sin_local_df)
            marca = (self.estado.get("ultima_nota_correo") or [""])[-1]
            del_correo = notas[notas["cargado_por"].astype(str).str.startswith(sh.CARGADO_POR_CORREO)] if not notas.empty else notas
            nuevas = del_correo[del_correo["timestamp"].astype(str) > marca] if not del_correo.empty else del_correo
            sin = sin_local[sin_local["timestamp"].astype(str) > marca] if not sin_local.empty else sin_local
            if nuevas.empty and sin.empty:
                return
            enviar_a_todos(self.token, rp.texto_notas_correo(nuevas, sin))
            ultima = max(list(nuevas["timestamp"].astype(str)) + list(sin["timestamp"].astype(str)))
            sh.guardar_estado_bot("ultima_nota_correo", ultima, unico=True)
            self.estado["ultima_nota_correo"] = [ultima]
            log(f"notas del correo avisadas ({len(nuevas)} nota(s), {len(sin)} sin local)")
        except Exception as e:
            log(f"notas del correo: {type(e).__name__}: {e}")

    def _incidencias(self, ahora) -> None:
        """Recuerda, cada 24 h, las incidencias que siguen sin cambiar de estado (ver cuadre.incidencias_por_avisar).
        El ultimo recordatorio queda anotado en la propia hoja."""
        if time.time() < self.proxima_revision_incidencias:
            return
        self.proxima_revision_incidencias = time.time() + REVISION_INCIDENCIAS_CADA
        try:
            for i in sh.incidencias_por_avisar(_fresco(sh.get_incidencias_df), ahora, silencio_incidencias()):
                enviar_a_todos(self.token, rp.texto_recordatorio_incidencia(i))
                sh.incidencia_avisada(i["id"])
                log(f"recordatorio de incidencia: {i['local']} {i['tipo']} ({i['motivo']})")
        except Exception as e:
            log(f"revisión de incidencias: {type(e).__name__}: {e}")

    def _solicitudes(self, ahora) -> None:
        """Recuerda, cada 24 h, las solicitudes de efectivo o saldo que siguen sin cambiar de estado."""
        if time.time() < self.proxima_revision_solicitudes:
            return
        self.proxima_revision_solicitudes = time.time() + REVISION_INCIDENCIAS_CADA
        try:
            for s in sh.solicitudes_por_avisar(_fresco(sh.get_solicitudes_df), ahora, silencio_incidencias()):
                enviar_a_todos(self.token, rp.texto_recordatorio_solicitud(s))
                sh.solicitud_avisada(s["id"])
                log(f"recordatorio de solicitud: {s['local']} {s['tipo']}")
        except Exception as e:
            log(f"revisión de solicitudes: {type(e).__name__}: {e}")


# ---------------------------------------------------------------------
# Bucle principal
# ---------------------------------------------------------------------
def main() -> None:
    token = ""
    while not token:
        token = sh._secreto("telegram_token", "TELEGRAM_BOT_TOKEN")
        if not token:
            time.sleep(60)  # sin token no hay bot: se queda esperando a que lo configures
    llamar(token, "deleteWebhook")  # por si algun dia hubo uno: con webhook no se puede usar getUpdates
    llamar(token, "setMyCommands", {"commands": json.dumps([{"command": c, "description": d} for c, d in COMANDOS_MENU])})
    for chat in sh.telegram_pagos_chat_ids():
        propios = COMANDOS_PAGOS if chat not in sh.telegram_chat_ids() else COMANDOS_PAGOS[:3] + COMANDOS_MENU
        llamar(token, "setMyCommands", {"commands": json.dumps([{"command": c, "description": d} for c, d in propios]),
                                        "scope": json.dumps({"type": "chat", "chat_id": chat})})
    global NOMBRE_BOT
    info, _ = llamar(token, "getMe")
    NOMBRE_BOT = (info or {}).get("username", "")
    log(f"listo, escuchando comandos (@{NOMBRE_BOT or '?'})")
    offset = None
    programador = Programador(token)
    while True:
        try:
            programador.tick()
        except Exception as e:
            log(f"avisos programados: {type(e).__name__}: {e}")
        datos = {"timeout": 30, "allowed_updates": json.dumps(["message", "edited_message", "callback_query"])}
        if offset:
            datos["offset"] = offset
        actualizaciones, error = llamar(token, "getUpdates", datos, timeout=45)
        if error:
            log(f"getUpdates: {error}")
            time.sleep(15 if error == "HTTP 409" else 5)
            continue
        for upd in actualizaciones or []:
            offset = upd["update_id"] + 1
            try:
                if "callback_query" in upd:
                    atender_boton(token, upd)
                else:
                    atender(token, upd)
            except Exception as e:
                log(f"error atendiendo un mensaje: {type(e).__name__}: {e}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
