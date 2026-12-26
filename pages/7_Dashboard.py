"""
pages/7_Dashboard.py
---------------------
Vista consolidada de TODOS los locales, solo para uso interno (dueno /
administracion). Aqui se responde: "como van mis 6 agentes", "quien tiene
el fondo bajo ahora mismo", "que dias se mueve mas".

NOTA DE SEGURIDAD: esta app no tiene un sistema de usuarios real (eso es
mucho mas trabajo). Para que el personal de tienda no vea esta pagina,
le ponemos un PIN simple guardado en secrets.toml. No es seguridad de
nivel bancario, pero alcanza para "que no cualquiera con el link mire el
consolidado".
"""

import hashlib
from datetime import timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

import cuadre
import informe_cajero
import informe_diferencias as inf
import reportes as rp
import sheets_utils as sh

st.set_page_config(page_title="Dashboard - Agente BCP", page_icon="📊", layout="wide")
sh.aplicar_estilo()
st.title("📊 Dashboard consolidado")

# ---------------------------------------------------------------------
# PIN de acceso (opcional: si no configuras dashboard_pin en secrets,
# la pagina queda abierta para cualquiera con el link)
# ---------------------------------------------------------------------
pin_configurado = st.secrets.get("dashboard_pin")
if pin_configurado:
    if "dashboard_autenticado" not in st.session_state:
        st.session_state["dashboard_autenticado"] = False

    if not st.session_state["dashboard_autenticado"]:
        pin_ingresado = st.text_input("PIN de acceso", type="password")
        if pin_ingresado == pin_configurado:
            st.session_state["dashboard_autenticado"] = True
            st.rerun()
        elif pin_ingresado:
            st.error("PIN incorrecto.")
        st.stop()

# ---------------------------------------------------------------------
# Datos
# ---------------------------------------------------------------------
# Las hojas se leen todas A LA VEZ (si lo recordado caduco, una tras otra eran 11 lecturas seguidas).
sh.precalentar(
    sh.get_registros_df, sh.get_config_df, sh.get_ajustes_df, sh.get_solicitudes_df, sh.get_incidencias_df,
    sh.get_encuestas_df, sh.get_notas_df, sh.get_personal_df, sh.get_conformidades_df, sh.get_notas_sin_local_df,
    sh.get_soporte_contacto,
)
df = sh.get_registros_df()
config_df = sh.get_config_df()
try:
    solicitudes_df = sh.get_solicitudes_df()
except Exception:
    solicitudes_df = None  # Google ocupado: el resto del Dashboard sigue funcionando
try:
    incidencias_df = sh.get_incidencias_df()
except Exception:
    incidencias_df = None

if df.empty:
    st.info("Todavia no hay registros. Apenas se guarde el primero, aparecera aqui.")
    st.stop()

# --- Filtros ---
with st.sidebar:
    if st.button("🔄 Actualizar datos", key="actualizar_datos", width="stretch",
                 help="Vuelve a leer todo de Google Sheets ahora. Úsalo si editaste algo a mano en la hoja: la app recuerda los datos 10 minutos."):
        sh.limpiar_datos()
        st.rerun()
    st.header("Filtros")
    locales_sel = st.multiselect(
        "Locales", options=sorted(df["local"].unique()), default=list(df["local"].unique())
    )
    turnos_disponibles = sorted(df["turno"].dropna().unique()) if "turno" in df.columns else []
    turnos_sel = st.multiselect(
        "Turno", options=turnos_disponibles, default=turnos_disponibles
    )
    fecha_min, fecha_max = df["fecha"].min(), df["fecha"].max()
    def _ver_mes(anterior: bool) -> None:
        """Atajo del rango de fechas: el mes anterior completo (para revisar y autorizar el cierre) o el mes en curso."""
        hoy_ = sh.hoy_local()
        ini = hoy_.replace(day=1)
        if anterior:
            fin = ini - timedelta(days=1)
            ini = fin.replace(day=1)
        else:
            fin = hoy_
        ini, fin = max(ini, fecha_min), min(fin, fecha_max)
        st.session_state["rango_fechas"] = (ini, fin) if ini <= fin else (fecha_min, fecha_max)

    def _ver_ciclo(cerrado: bool) -> None:
        """Atajo del rango de fechas: el ciclo de descuentos de quien no tiene ciclo propio (por mes; el ultimo cerrado o el en curso)."""
        hoy_ = sh.hoy_local()
        ini, fin, _ = cuadre.ciclo_cerrado(hoy_) if cerrado else cuadre.ciclo_en_curso(hoy_)
        ini, fin = max(ini, fecha_min), min(fin, hoy_, fecha_max)
        st.session_state["rango_fechas"] = (ini, fin) if ini <= fin else (fecha_min, fecha_max)

    _hoy_side = sh.hoy_local()
    st.button(f"🧾 Ciclo cerrado ({cuadre.ciclo_cerrado(_hoy_side)[2].rsplit(' ', 1)[0]})", on_click=_ver_ciclo, args=(True,),
              key="rango_ciclo_cerrado", width="stretch",
              help="Cada trabajador tiene su ciclo (pestaña Personal). Estos botones usan el de quien no tiene uno propio: el mes calendario.")
    st.button(f"🧾 Ciclo en curso ({cuadre.ciclo_en_curso(_hoy_side)[2].rsplit(' ', 1)[0]})", on_click=_ver_ciclo, args=(False,),
              key="rango_ciclo_actual", width="stretch")
    st.button("⏮️ Ver el mes anterior completo", on_click=_ver_mes, args=(True,), key="rango_mes_anterior", width="stretch")
    st.button("📅 Ver el mes en curso", on_click=_ver_mes, args=(False,), key="rango_mes_actual", width="stretch")
    # Por defecto, desde el 1 del mes actual (sin salirse del rango con datos). El valor inicial solo se da la
    # primera vez: despues manda lo que haya en session_state (lo que elija la persona o los botones de arriba).
    _inicial = {} if "rango_fechas" in st.session_state else {
        "value": (max(fecha_min, min(sh.hoy_local().replace(day=1), fecha_max)), fecha_max)
    }
    rango = st.date_input(
        "Rango de fechas",
        min_value=fecha_min,
        max_value=fecha_max,
        key="rango_fechas",
        **_inicial,
    )

# st.date_input devuelve una tupla de 2 fechas cuando el rango esta completo, pero
# de 1 sola mientras se esta eligiendo (ya marcaste el inicio y falta el final) y
# vacia si se borro: sin esto, el Dashboard se caia a medio elegir.
if isinstance(rango, (tuple, list)):
    if len(rango) == 2:
        desde, hasta = rango
    elif len(rango) == 1:
        desde = hasta = rango[0]
        st.sidebar.caption("Elige también la fecha final del rango (por ahora se muestra solo ese día).")
    else:
        desde, hasta = fecha_min, fecha_max
else:
    desde = hasta = rango

if not locales_sel or not turnos_sel:
    st.warning(
        "⚠️ No hay ningún local o turno elegido en los **Filtros** (barra lateral): los reportes de "
        "abajo salen vacíos. Elige al menos uno de cada uno."
    )

if sh.hoy_local().day <= 5 and desde >= sh.hoy_local().replace(day=1):
    st.sidebar.info(
        "📌 Es inicio de mes: este rango NO incluye las diferencias del ciclo que acaba de cerrar. Toca "
        "«Ciclo cerrado» para revisarlas y autorizarlas."
    )

df_filtrado = df[
    df["local"].isin(locales_sel)
    & df["turno"].isin(turnos_sel)
    & df["fecha"].between(desde, hasta)
].sort_values("timestamp", ascending=False)

# Personal que registro algo en cada local en los ultimos 60 dias (para
# elegir quien "repuso" en un ajuste): solo gente de ESE local y reciente,
# no todo el historial de todos los locales.
_recientes = df[df["fecha"] >= sh.hoy_local() - timedelta(days=60)]
nombres_por_local = {
    loc: sorted(n for n in g["nombre"].unique() if str(n).strip())
    for loc, g in _recientes.groupby("local")
}

# Registro por id (para el "campo por campo" de abajo).
_registros_por_id = df.drop_duplicates("id").set_index("id")
_COLS_COMPARA = [col for _, col, _ in sh.DENOMINACIONES]


def _num(valor):
    x = pd.to_numeric(valor, errors="coerce")
    return 0.0 if pd.isna(x) else float(x)


def _comparar_par(row_izq, row_der, label_izq="Apertura", label_der="Cierre"):
    """Tabla comparando dos registros campo por campo (cada denominación +
    efectivo + tarjeta + total) + pistas de 'esto huele a error al
    registrar'. La usan la Continuidad entre días y el detalle por persona.
    La 'Diferencia' es (der - izq)."""
    filas = []
    campos = [(f"S/ {val:g}", col) for _e, col, val in sh.DENOMINACIONES]
    campos += [("Efectivo", "efectivo"), ("Tarjeta", "tarjeta"), ("Total", "total")]
    for etiqueta, col in campos:
        vi, vd = _num(row_izq.get(col)), _num(row_der.get(col))
        filas.append({"Campo": etiqueta, label_izq: vi, label_der: vd, "Diferencia": vd - vi})
    st.dataframe(sh.arrow_safe(pd.DataFrame(filas)), width="stretch", hide_index=True)

    obs_i = str(row_izq.get("observaciones", "") or "").strip()
    obs_d = str(row_der.get("observaciones", "") or "").strip()
    if obs_i:
        st.caption(f"📝 Observación en «{label_izq}»: {obs_i}")
    if obs_d:
        st.caption(f"📝 Observación en «{label_der}»: {obs_d}")

    n_i = str(row_izq.get("nombre", "")).strip() or "—"
    n_d = str(row_der.get("nombre", "")).strip() or "—"
    st.caption(f"Registró el «{label_izq}»: **{n_i}**  ·  el «{label_der}»: **{n_d}**")

    pistas = []
    ti, td = _num(row_izq.get("tarjeta")), _num(row_der.get("tarjeta"))
    if ti == 0 and td > 0:
        pistas.append(f"El **«{label_izq}» no tiene monto en Tarjeta** (quedó en 0).")
    if td == 0 and ti > 0:
        pistas.append(f"El **«{label_der}» no tiene monto en Tarjeta** (quedó en 0).")
    if _num(row_izq.get("total")) == 0:
        pistas.append(f"El **«{label_izq}» quedó en 0** — ¿no se registró el conteo?")
    if _num(row_der.get("total")) == 0:
        pistas.append(f"El **«{label_der}» quedó en 0** — ¿no se registró el conteo?")
    diferencia_total = _num(row_der.get("total")) - _num(row_izq.get("total"))
    for _e, col, val in sh.DENOMINACIONES:
        salto = _num(row_der.get(col)) - _num(row_izq.get(col))
        if abs(salto) >= 100 and abs(salto - diferencia_total) < 1:
            pistas.append(
                f"La denominación **S/ {val:g}** pasó de {_num(row_izq.get(col)):,.0f} a "
                f"{_num(row_der.get(col)):,.0f} y eso explica casi toda la diferencia → "
                f"probable error al escribir el monto."
            )
    if pistas:
        for p in pistas:
            st.warning(p)
    else:
        st.caption(
            "Sin señales obvias de error al registrar. Si aun así no cuadra: "
            "conteo físico mal hecho, o un retiro/ingreso de efectivo no anotado."
        )

# ---------------------------------------------------------------------
# Pestañas: el dashboard tenia todo en una sola pagina larga (12
# secciones seguidas) y se volvio dificil de navegar. Se agrupa en
# pestañas por tipo de pregunta que responde, sin tocar la logica de
# cada seccion -- el orden interno del codigo se mantiene igual (varias
# secciones reusan variables calculadas por la de arriba, por ejemplo
# "Cuadre por turno" calcula `cortes` y "Acumulado por persona" lo usa).
# ---------------------------------------------------------------------
(
    tab_resumen, tab_solicitudes, tab_soporte, tab_cuadre, tab_liquidacion, tab_sucursales, tab_operaciones, tab_metas,
    tab_comisiones, tab_incentivos, tab_registros, tab_personal, tab_respaldo,
) = st.tabs(
    [
        "🏠 Resumen", "📨 Solicitudes", "🛠️ Soporte", "🔍 Cuadre", "🧾 Liquidación", "🏪 Sucursales", "📈 Operaciones", "🎯 Metas",
        "💰 Comisiones", "⭐ Incentivos", "🗂️ Registros", "👥 Personal", "💾 Respaldo",
    ]
)

# La bandeja de Solicitudes va PRIMERO a proposito: Streamlit dibuja la pagina en el orden del
# codigo y todas las pestañas se calculan en cada clic. Si estuviera al final, quedaba en
# blanco hasta que terminara el cuadre, la liquidacion, los graficos, etc.
# ---------------------------------------------------------------------
# 📨 Solicitudes de efectivo / saldo: bandeja para atender los pedidos de los
# locales. Paso 1: verificar en camara el movimiento fisico -> "En proceso".
# Paso 2: registrar la referencia de la transferencia/deposito -> "Completada".
# El total del local (efectivo + tarjeta) no cambia, asi que no toca el cuadre.
# ---------------------------------------------------------------------
with tab_solicitudes:
    st.subheader("📨 Solicitudes de efectivo y saldo")
    if "dash_sol_msg" in st.session_state:
        st.success(st.session_state.pop("dash_sol_msg"))
    _tg_listo = sh.telegram_configurado()
    if not _tg_listo:
        st.warning(
            "⚠️ El aviso por Telegram **no está configurado**: las solicitudes llegan aquí, pero no te "
            "suena el celular. Abajo, en «⚙️ Configurar Telegram», están los pasos."
        )
    def _buscar_chats_ui():
        if st.button("🔎 Buscar mi chat id", key="tg_buscar"):
            _diag = sh.telegram_diagnostico()
            _chats = _diag["chats"]
            if _diag["bot"]:
                st.info(
                    f"🤖 Este token es del bot **@{_diag['bot']['usuario']}** ({_diag['bot']['nombre']}). "
                    "Tienes que escribirle a **ese** bot (búscalo por ese usuario), no a otro."
                )
            if _diag["error"]:
                st.error(
                    f"{_diag['error']}. "
                    + (
                        "Revisa que el token de Railway esté completo y sin espacios."
                        if "401" in _diag["error"] or "Unauthorized" in _diag["error"]
                        else (
                            "El bot ya está en marcha y atiende los mensajes, por eso esta búsqueda no puede "
                            "leerlos: escríbele **/id** al bot en Telegram y te responde tu chat id (en un grupo, escribe **/id** dentro del grupo)."
                            if "409" in _diag["error"]
                            else ""
                        )
                    )
                )
            elif not _chats:
                st.error(
                    "El token es válido, pero ese bot todavía no recibió ningún mensaje. Abre "
                    f"@{_diag['bot']['usuario']} en Telegram, toca Iniciar y escríbele *hola*; luego "
                    "vuelve a apretar el botón (Telegram solo guarda los últimos ~24 h)."
                )
            else:
                st.success("Estos chats le escribieron al bot. Copia el **id** del tuyo:")
                st.dataframe(
                    sh.arrow_safe(
                        pd.DataFrame(_chats).rename(columns={"id": "Chat id", "nombre": "Nombre", "tipo": "Tipo"})
                    ),
                    hide_index=True,
                )
                st.markdown(
                    "**Paso 4.** En Railway → *Variables*, crea `TELEGRAM_CHAT_ID` con el id de quien debe "
                    "recibir las alertas. Si son **varios** (tu familia), ponlos todos juntos, separados por "
                    "coma. Los grupos llevan un guion al inicio (por ejemplo `-100123…`): cópialo completo. "
                    "Si aparece alguien que no debe recibir, quítalo de la lista."
                )
                st.caption("Todos los chats de arriba, listos para copiar (borra los que no quieras):")
                st.code(",".join(str(c["id"]) for c in _chats), language=None)

    with st.expander("⚙️ Configurar Telegram", expanded=not _tg_listo):
        if not sh.telegram_token_configurado():
            st.markdown(
                "**Paso 1.** En Telegram abre **@BotFather**, escribe `/newbot`, elige un nombre y copia el "
                "*token* que te da.\n\n"
                "**Paso 2.** En Railway → tu servicio → *Variables*, crea `TELEGRAM_BOT_TOKEN` con ese token "
                "(el servicio se reinicia solo).\n\n"
                "Luego vuelve aquí."
            )
        elif not _tg_listo:
            st.markdown(
                "✅ El token ya está. **Paso 3.** Abre tu bot en Telegram y escríbele cualquier mensaje "
                "(por ejemplo *hola*). Si quieres que las alertas lleguen a un **grupo**, agrega el bot al "
                "grupo y escribe algo ahí. Luego aprieta el botón."
            )
            _buscar_chats_ui()
        else:
            _n_chats = len(sh.telegram_chat_ids())
            st.success(f"✅ Telegram está configurado: las alertas se envían a {_n_chats} chat(s).")
            st.caption("Esos mismos chats pueden escribirle comandos al bot: **/ayuda** muestra todos (fondo, corte, encuestas, operaciones, solicitudes, diferencias).")
            if st.button("📨 Enviar mensaje de prueba", key="tg_prueba"):
                _llegaron, _fallaron = sh.notificar_telegram_detalle(
                    "✅ Prueba: las alertas del Agente BCP llegan a este chat."
                )
                if _llegaron and not _fallaron:
                    st.success(f"Mensaje enviado a {len(_llegaron)} de {_n_chats}. Revisa tu Telegram.")
                elif _llegaron:
                    st.warning(
                        f"Llegó a {len(_llegaron)} de {_n_chats}. **No llegó a:** {', '.join(_fallaron)}. "
                        "Esa persona debe abrir el bot, tocar Iniciar y escribirle *hola* (o el id está mal "
                        "escrito); si es un grupo, el bot tiene que estar agregado."
                    )
                else:
                    st.error(
                        "Telegram no aceptó el mensaje. Revisa que el token y los chat id sean correctos y que "
                        "cada persona haya escrito al bot (en un grupo, que el bot esté agregado)."
                    )
            st.divider()
            st.caption(
                "¿Quieres agregar a otra persona? Que abra el bot, toque **Iniciar** y escriba *hola*; luego "
                "búscala aquí y agrega su id a `TELEGRAM_CHAT_ID`, separado por coma."
            )
            _buscar_chats_ui()
    if solicitudes_df is None:
        st.warning("Google está ocupado y no se pudo leer las solicitudes. Recarga en un momento.")
    else:
        _ahora_sol = sh.ahora_local().replace(tzinfo=None)
        _activas = sh.solicitudes_activas(solicitudes_df)

        _mes_ini = pd.Timestamp(sh.hoy_local().replace(day=1))
        _del_mes = (
            solicitudes_df[solicitudes_df["timestamp"] >= _mes_ini] if not solicitudes_df.empty else solicitudes_df
        )
        _hechas = _del_mes[_del_mes["estado"] == "Completada"] if not _del_mes.empty else _del_mes
        _mins = [sh.minutos_entre(a, b) for a, b in zip(_hechas["timestamp"], _hechas["ts_completado"])] if not _hechas.empty else []
        _mins = [m for m in _mins if m is not None]
        m1, m2, m3 = st.columns(3)
        m1.metric("Pendientes ahora", len(_activas))
        m2.metric("Completadas este mes", len(_hechas))
        m3.metric("Tiempo promedio de atención", sh.texto_espera(sum(_mins) / len(_mins)) if _mins else "—")

        if _activas.empty:
            st.success("No hay solicitudes pendientes. 🎉")

        for _, s in _activas.iterrows():
            pide_efectivo = s["tipo"] == "Falta efectivo"
            urg = "⚡ URGENTE · " if str(s["urgente"]).strip() == "Sí" else ""
            with st.container(border=True):
                st.markdown(f"### {urg}{s['local']} · {s['tipo']} · S/ {float(s['monto']):,.2f}")
                st.caption(
                    f"Pidió {s['solicitado_por']} · {s['timestamp']:%d/%m %H:%M} · "
                    f"hace {sh.texto_espera(sh.minutos_entre(s['timestamp'], _ahora_sol))}"
                    + (f" · Nota: {s['nota']}" if str(s["nota"]).strip() else "")
                )
                if s["estado"] == "Solicitada" and str(s["tomada_por"]).strip():
                    st.info(f"🙋 La atiende **{s['tomada_por']}**. Falta verificar en cámara.")
                try:
                    if s["estado"] == "Solicitada":
                        with st.form(f"sol_paso1_{s['id']}"):
                            st.markdown("**Paso 1 — verificar en cámara**")
                            st.caption(
                                "Confirma que el personal de confianza entregó el efectivo de la reserva al cajero."
                                if pide_efectivo
                                else "Confirma que el efectivo que le sobraba al local quedó guardado en la reserva."
                            )
                            personal_conf = st.text_input("Personal de confianza que intervino")
                            ok_camara = st.checkbox("Lo verifiqué en cámara")
                            motivo_cancel = st.text_input("Motivo (solo si la cancelas)")
                            b1, b2 = st.columns(2)
                            avanzar = b1.form_submit_button("Marcar en proceso", type="primary", width="stretch")
                            cancelar = b2.form_submit_button("Cancelar solicitud", width="stretch")
                        if avanzar:
                            if not personal_conf.strip() or not ok_camara:
                                st.error("Anota el personal de confianza y marca que lo verificaste en cámara.")
                            else:
                                sh.solicitud_en_proceso(s["id"], personal_conf)
                                st.session_state["dash_sol_msg"] = f"{s['local']}: en proceso."
                                st.rerun()
                        if cancelar:
                            sh.solicitud_cancelada(s["id"], motivo_cancel, local=s["local"], tipo=s["tipo"])
                            st.session_state["dash_sol_msg"] = f"{s['local']}: solicitud cancelada."
                            st.rerun()
                    else:  # En proceso
                        st.info(
                            f"✔ Verificado en cámara a las {s['ts_proceso']:%H:%M} · "
                            f"Personal de confianza: {s['personal_confianza']}"
                        )
                        with st.form(f"sol_paso2_{s['id']}"):
                            st.markdown(
                                "**Paso 2 — registrar el depósito**" if pide_efectivo else "**Paso 2 — registrar tu transferencia**"
                            )
                            referencia = st.text_input(
                                "N° de operación del depósito" if pide_efectivo else "N° de operación de tu transferencia"
                            )
                            cuenta = (
                                st.selectbox("Cuenta destino del depósito", sh.CUENTAS_DESTINO)
                                if pide_efectivo
                                else ""
                            )
                            motivo_cancel2 = st.text_input("Motivo (solo si la cancelas)")
                            b1, b2 = st.columns(2)
                            completar = b1.form_submit_button("Completar", type="primary", width="stretch")
                            cancelar2 = b2.form_submit_button("Cancelar solicitud", width="stretch")
                        if completar:
                            if not referencia.strip():
                                st.error("Escribe el N° de operación (es tu comprobante).")
                            else:
                                sh.solicitud_completada(s["id"], referencia, cuenta)
                                st.session_state["dash_sol_msg"] = f"{s['local']}: solicitud completada."
                                st.rerun()
                        if cancelar2:
                            sh.solicitud_cancelada(s["id"], motivo_cancel2, local=s["local"], tipo=s["tipo"])
                            st.session_state["dash_sol_msg"] = f"{s['local']}: solicitud cancelada."
                            st.rerun()
                except Exception as error:
                    st.error(f"No se pudo guardar el cambio: {error}")

        if not solicitudes_df.empty:
            st.subheader("🕘 Historial de solicitudes")
            _hist = solicitudes_df[~solicitudes_df["estado"].isin(sh.ESTADOS_SOLICITUD_ACTIVOS)].head(60)
            if _hist.empty:
                st.caption("Todavía no hay solicitudes cerradas.")
            else:
                _tabla_sol = pd.DataFrame(
                    {
                        "Fecha": _hist["timestamp"].dt.strftime("%d/%m %H:%M"),
                        "Local": _hist["local"],
                        "Tipo": _hist["tipo"],
                        "Monto (S/)": _hist["monto"],
                        "Estado": _hist["estado"],
                        "Pidió": _hist["solicitado_por"],
                        "Personal de confianza": _hist["personal_confianza"],
                        "Referencia": _hist["referencia"],
                        "Cuenta": _hist["cuenta_destino"],
                        "Tiempo": [
                            sh.texto_espera(sh.minutos_entre(a, b)) if e == "Completada" else ""
                            for a, b, e in zip(_hist["timestamp"], _hist["ts_completado"], _hist["estado"])
                        ],
                        "Motivo": _hist["observaciones_admin"],
                    }
                )
                st.dataframe(sh.arrow_safe(_tabla_sol), width="stretch", hide_index=True)


# ---------------------------------------------------------------------
# 🛠️ Soporte e incidencias de los agentes (internet, cargador, equipo, accesos...). Los locales las reportan
# en la pagina Soporte; aqui se toman (se gestionan con BCP o el proveedor), se resuelven y se ve la evidencia
# de lo que se repite. Reportada -> En gestión -> Resuelta -> Confirmada (la confirma el local).
# ---------------------------------------------------------------------
with tab_soporte:
    st.subheader("🛠️ Soporte e incidencias de los agentes")
    if "dash_sop_msg" in st.session_state:
        st.success(st.session_state.pop("dash_sop_msg"))
    if incidencias_df is None:
        st.warning("Google está ocupado y no se pudo leer las incidencias. Recarga en un momento.")
    else:
        _ahora_sop = sh.ahora_local().replace(tzinfo=None)
        _abiertas_sop = sh.incidencias_abiertas(incidencias_df)
        _mes_sop = pd.Timestamp(sh.hoy_local().replace(day=1))
        _del_mes_sop = incidencias_df[incidencias_df["timestamp"] >= _mes_sop] if not incidencias_df.empty else incidencias_df
        _resueltas_sop = (
            _del_mes_sop[_del_mes_sop["estado"].isin(["Resuelta", "Confirmada"])] if not _del_mes_sop.empty else _del_mes_sop
        )
        _mins_sop = [sh.minutos_entre(a, b) for a, b in zip(_resueltas_sop["timestamp"], _resueltas_sop["ts_resuelto"])] if not _resueltas_sop.empty else []
        _mins_sop = [m for m in _mins_sop if m is not None]
        _parados = 0 if _abiertas_sop.empty else int((_abiertas_sop["gravedad"] == "No puedo operar").sum())
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Abiertas ahora", len(_abiertas_sop))
        s2.metric("🔴 No pueden operar", _parados)
        s3.metric("Resueltas este mes", len(_resueltas_sop))
        s4.metric("Tiempo promedio de solución", sh.texto_espera(sum(_mins_sop) / len(_mins_sop)) if _mins_sop else "—")

        if _abiertas_sop.empty:
            st.success("No hay incidencias abiertas. 🎉")

        for _, i in _abiertas_sop.iterrows():
            _plazo = sh.MINUTOS_PARA_TOMAR.get(i["gravedad"], 120)
            _espera = sh.minutos_entre(i["timestamp"], _ahora_sop)
            _vencido = i["estado"] == "Reportada" and _espera is not None and _espera > _plazo
            _quien_adm = str(i["gestionado_por"]).strip() or "Administración"
            with st.container(border=True):
                st.markdown(f"### {sh.ICONO_GRAVEDAD.get(i['gravedad'], '⚪')} {i['local']} · {sh.etiqueta_tipo_incidencia(i['tipo'])}")
                st.caption(
                    f"{i['gravedad']} · Reportó {i['reportado_por']} · {i['timestamp']:%d/%m %H:%M} · "
                    f"hace {sh.texto_espera(_espera)} · Estado: **{i['estado']}**"
                    + (f" · ⏰ pasó el plazo de {sh.texto_espera(_plazo)} para tomarla" if _vencido else "")
                )
                if str(i["descripcion"]).strip():
                    st.write(f"📝 {i['descripcion']}")
                if str(i["ticket_bcp"]).strip() or str(i["gestionado_por"]).strip():
                    st.caption(
                        (f"🔧 Lo lleva: {i['gestionado_por']}  " if str(i["gestionado_por"]).strip() else "")
                        + (f"🎫 Ticket: {i['ticket_bcp']}" if str(i["ticket_bcp"]).strip() else "")
                    )
                with st.expander("Historial del caso (el local también lo ve)"):
                    st.text("\n".join(sh.lineas_bitacora(i["bitacora"])) or "Sin movimientos.")
                try:
                    if i["estado"] == "Reportada":
                        with st.form(f"sop_tomar_{i['id']}"):
                            st.markdown("**Tomar el caso**")
                            _quien_t = st.text_input("¿Quién lo gestiona?", key=f"sop_quien_{i['id']}")
                            _ticket_t = st.text_input("N° de ticket de BCP o del proveedor (si ya lo tienes)", key=f"sop_ticket_{i['id']}")
                            _nota_t = st.text_input("Nota (opcional)", key=f"sop_nota_{i['id']}")
                            _motivo_c = st.text_input("Motivo (solo si cancelas el reporte)", key=f"sop_mot_{i['id']}")
                            c1, c2 = st.columns(2)
                            _tomar = c1.form_submit_button("Tomar el caso", type="primary", width="stretch")
                            _cancelar = c2.form_submit_button("Cancelar reporte", width="stretch")
                        if _tomar:
                            if not _quien_t.strip():
                                st.error("Escribe quién lo gestiona.")
                            else:
                                sh.incidencia_tomar(i["id"], _quien_t, _ticket_t, _nota_t)
                                st.session_state["dash_sop_msg"] = f"{i['local']}: caso tomado."
                                st.rerun()
                        if _cancelar:
                            sh.incidencia_cancelar(i["id"], "Administración", _motivo_c, por_local=False)
                            st.session_state["dash_sop_msg"] = f"{i['local']}: reporte cancelado."
                            st.rerun()
                    elif i["estado"] == "En gestión":
                        with st.form(f"sop_gest_{i['id']}"):
                            st.markdown("**Seguimiento**")
                            _nov = st.text_input("Novedad o gestión realizada", key=f"sop_nov_{i['id']}", placeholder="Ej: BCP dice que envían técnico mañana")
                            _tk = st.text_input("N° de ticket", value=str(i["ticket_bcp"]), key=f"sop_tk_{i['id']}")
                            _sol = st.text_input("Qué se hizo (solo para marcarla resuelta)", key=f"sop_sol_{i['id']}")
                            c1, c2 = st.columns(2)
                            _guardar_nov = c1.form_submit_button("Guardar novedad", width="stretch")
                            _resolver = c2.form_submit_button("✅ Marcar resuelta", type="primary", width="stretch")
                        _tk_nuevo = _tk.strip() if _tk.strip() != str(i["ticket_bcp"]).strip() else ""
                        if _guardar_nov:
                            if not _nov.strip() and not _tk_nuevo:
                                st.error("Escribe la novedad o cambia el ticket.")
                            else:
                                sh.incidencia_novedad(i["id"], _quien_adm, _nov or "Actualizó el ticket", _tk_nuevo)
                                st.session_state["dash_sop_msg"] = f"{i['local']}: novedad guardada."
                                st.rerun()
                        if _resolver:
                            if not _sol.strip():
                                st.error("Escribe qué se hizo para resolverla.")
                            else:
                                sh.incidencia_resolver(i["id"], _quien_adm, _sol)
                                st.session_state["dash_sop_msg"] = f"{i['local']}: marcada como resuelta (espera la confirmación del local)."
                                st.rerun()
                    else:  # Resuelta
                        st.info(f"✅ Resuelta: {i['solucion']}. Falta que el local confirme que ya funciona.")
                        if st.button("Cerrar sin esperar al local", key=f"sop_cerrar_{i['id']}"):
                            sh.incidencia_confirmar(i["id"], "Administración", por_local=False)
                            st.session_state["dash_sop_msg"] = f"{i['local']}: caso cerrado."
                            st.rerun()
                except Exception as error:
                    st.error(f"No se pudo guardar el cambio: {error}")

        # --- lo que se repite: evidencia para reclamar al proveedor o a BCP
        _reinc = sh.reincidencias(incidencias_df, _ahora_sop - timedelta(days=90))
        if not _reinc.empty:
            st.subheader("🔁 Fallas que se repiten (últimos 90 días)")
            st.caption("Sirve de evidencia para reclamar al proveedor de internet o a BCP.")
            st.dataframe(
                sh.arrow_safe(
                    pd.DataFrame(
                        {
                            "Local": _reinc["local"],
                            "Falla": [sh.etiqueta_tipo_incidencia(t) for t in _reinc["tipo"]],
                            "Veces": _reinc["veces"],
                            "Última vez": _reinc["ultima"].dt.strftime("%d/%m %H:%M"),
                        }
                    )
                ),
                width="stretch",
                hide_index=True,
            )

        # --- historial
        if not incidencias_df.empty:
            st.subheader("🕘 Historial de incidencias")
            _hist_sop = incidencias_df[~incidencias_df["estado"].isin(sh.ESTADOS_INCIDENCIA_ABIERTOS)].head(60)
            if _hist_sop.empty:
                st.caption("Todavía no hay incidencias cerradas.")
            else:
                st.dataframe(
                    sh.arrow_safe(
                        pd.DataFrame(
                            {
                                "Fecha": _hist_sop["timestamp"].dt.strftime("%d/%m %H:%M"),
                                "Local": _hist_sop["local"],
                                "Falla": _hist_sop["tipo"],
                                "Gravedad": _hist_sop["gravedad"],
                                "Estado": _hist_sop["estado"],
                                "Reportó": _hist_sop["reportado_por"],
                                "Lo llevó": _hist_sop["gestionado_por"],
                                "Ticket": _hist_sop["ticket_bcp"],
                                "Solución": _hist_sop["solucion"],
                                "Tiempo de solución": [
                                    sh.texto_espera(sh.minutos_entre(a, b)) for a, b in zip(_hist_sop["timestamp"], _hist_sop["ts_resuelto"])
                                ],
                            }
                        )
                    ),
                    width="stretch",
                    hide_index=True,
                )

    with st.expander("📞 Datos de soporte que ven los cajeros"):
        st.caption("Teléfono y horario de soporte de BCP, WhatsApp, proveedor de internet de cada local... Aparece en la página Soporte.")
        try:
            _contacto_actual = sh.get_soporte_contacto()
        except Exception:
            _contacto_actual = ""
        with st.form("sop_contacto"):
            _contacto_nuevo = st.text_area("Datos de contacto", value=_contacto_actual, height=160)
            _guardar_contacto = st.form_submit_button("Guardar")
        if _guardar_contacto:
            try:
                sh.guardar_soporte_contacto(_contacto_nuevo)
                st.session_state["dash_sop_msg"] = "Datos de soporte guardados."
                st.rerun()
            except Exception as error:
                st.error(f"No se pudo guardar: {error}")


with tab_resumen:
    # -------------------------------------------------------------
    # Alertas de fondo bajo (usa el ULTIMO cierre de cada local, sin
    # importar el filtro de fecha, porque queremos saber la situacion HOY)
    #
    # IMPORTANTE: el "fondo" del agente rota entre efectivo y tarjeta segun
    # las operaciones del dia (si entra mucho efectivo, la tarjeta baja, y
    # viceversa). Por eso la alerta compara el TOTAL (efectivo + tarjeta),
    # no solo el efectivo -- comparar solo efectivo dispararia alertas
    # falsas cuando el fondo simplemente se movio hacia el lado tarjeta.
    # -------------------------------------------------------------
    _n_sol = 0 if solicitudes_df is None else len(sh.solicitudes_activas(solicitudes_df))
    if _n_sol:
        st.warning(
            f"📨 Hay **{_n_sol}** solicitud(es) de efectivo o saldo pendiente(s). "
            "Atiéndelas en la pestaña **📨 Solicitudes**."
        )
    _n_inc = 0 if incidencias_df is None else len(sh.incidencias_abiertas(incidencias_df))
    if _n_inc:
        _n_parados = int((sh.incidencias_abiertas(incidencias_df)["gravedad"] == "No puedo operar").sum())
        st.warning(
            f"🛠️ Hay **{_n_inc}** incidencia(s) abierta(s)"
            + (f", **{_n_parados}** de un local que no puede operar 🔴" if _n_parados else "")
            + ". Atiéndelas en la pestaña **🛠️ Soporte**."
        )
    st.subheader("🚨 Alertas de fondo")

    # ultimo_registro_por_local: el registro mas reciente de cada local,
    # sea Apertura o Cierre -- lo usan tanto la alerta como el KPI de
    # "Fondo total actual" mas abajo. Si alguien acaba de abrir con plata
    # nueva agregada, eso ya es real y debe contar, sin esperar a que
    # cierren.
    ultimo_registro_por_local = df.sort_values("timestamp").groupby("local").tail(1).set_index("local")

    # Se muestran TODOS los locales (no solo los que estan bajos), asi de
    # un vistazo se ve el fondo de cada uno -- en rojo los que estan bajo
    # el minimo, en verde el resto. Antes un local por encima del minimo
    # simplemente no aparecia por ningun lado en esta lista.
    estado_locales = []
    for _, fila in config_df.iterrows():
        local = fila["local"]
        fondo_minimo = fila["fondo_minimo"]
        if local not in ultimo_registro_por_local.index:
            continue
        fondo_actual = ultimo_registro_por_local.loc[local, "total"]
        if pd.isna(fondo_actual):
            continue
        bajo_minimo = fondo_actual < fondo_minimo
        estado_locales.append((local, fondo_actual, fondo_minimo, bajo_minimo))

    # Los que estan bajos primero (lo mas urgente arriba).
    estado_locales.sort(key=lambda x: x[3], reverse=True)

    for local, fondo_actual, fondo_minimo, bajo_minimo in estado_locales:
        detalle_ultimo = ""
        ur = ultimo_registro_por_local.loc[local]
        hora_ur = ""
        if pd.notna(ur.get("timestamp")):
            hora_ur = pd.to_datetime(ur["timestamp"]).strftime("%H:%M")
        nombre_ur = str(ur.get("nombre", "")).strip() or "—"
        detalle_ultimo = (
            f"  \nÚltimo corte: **{ur.get('tipo', '')}** por **{nombre_ur}** "
            f"— {ur.get('fecha', '')} {hora_ur}"
        )
        mensaje = (
            f"**{local}**: fondo total en S/ {fondo_actual:,.2f} "
            f"(minimo configurado: S/ {fondo_minimo:,.2f}){detalle_ultimo}"
        )
        if bajo_minimo:
            st.error(mensaje)
        else:
            st.success(mensaje)

    if not estado_locales:
        st.caption("Todavía no hay registros para calcular el fondo de ningún local.")

    st.caption(
        "El fondo minimo de cada local se edita directamente en la hoja "
        "'Config' del Google Sheet, sin tocar codigo."
    )

    # -------------------------------------------------------------
    # Caja de emergencia: monto fijo aparte de la caja (no entra en el cuadre ni en la liquidacion)
    # -------------------------------------------------------------
    _con_emergencia = config_df[config_df["caja_emergencia"] > 0]
    _conteos_em = sh.conteos_emergencia(df)
    if "msg_emergencia" in st.session_state:
        st.success(st.session_state.pop("msg_emergencia"))
    if not _con_emergencia.empty:
        st.subheader("🧰 Caja de emergencia")
        for _, _ce in _con_emergencia.iterrows():
            _propios = _conteos_em[_conteos_em["local"] == _ce["local"]]
            if _propios.empty:
                st.info(
                    f"**{_ce['local']}**: debe tener S/ {_ce['caja_emergencia']:,.2f}. Todavía nadie la contó: "
                    "se pide en la próxima Apertura o Cierre."
                )
                continue
            _u = _propios.iloc[0]
            _dif_em = sh.diferencia_emergencia(_u["emergencia_contada"], _ce["caja_emergencia"])
            _txt_em = (
                f"**{_ce['local']}**: hay S/ {_u['emergencia_contada']:,.2f} de S/ {_ce['caja_emergencia']:,.2f}"
                + (f" — **{'FALTAN' if _dif_em < 0 else 'sobran'} S/ {abs(_dif_em):,.2f}**" if _dif_em else " — completa")
                + f"  \nÚltimo conteo: **{_u['tipo']}** por **{_u['nombre'] or '—'}** — {_u['timestamp']:%d/%m/%Y %H:%M}"
                + (f"  \nExplicación: {_u['emergencia_detalle']}" if _u["emergencia_detalle"] else "")
            )
            (st.error if _dif_em else st.success)(_txt_em)
        _hist_em = _conteos_em[
            _conteos_em["local"].isin(locales_sel) & _conteos_em["fecha"].between(desde, hasta)
        ]
        with st.expander(f"Historial de conteos ({int((_hist_em['dif_emergencia'] != 0).sum())} con diferencia en el rango)"):
            if _hist_em.empty:
                st.caption("Sin conteos en el rango de fechas elegido.")
            else:
                _tabla_em = _hist_em[
                    ["timestamp", "local", "turno", "tipo", "nombre", "emergencia_debe", "emergencia_contada",
                     "dif_emergencia", "emergencia_detalle"]
                ].copy()
                _tabla_em["timestamp"] = _tabla_em["timestamp"].dt.strftime("%d/%m/%Y %H:%M")
                st.dataframe(
                    sh.arrow_safe(
                        _tabla_em.rename(
                            columns={"timestamp": "Fecha", "local": "Local", "turno": "Turno", "tipo": "Registro",
                                     "nombre": "Contó", "emergencia_debe": "Debe haber", "emergencia_contada": "Contado",
                                     "dif_emergencia": "Diferencia", "emergencia_detalle": "Explicación"}
                        )
                    ),
                    width="stretch",
                    hide_index=True,
                )
        st.caption("Va aparte: no se suma al fondo, no cambia el cuadre de la caja y no se descuenta en la Liquidación.")

    with st.expander("⚙️ Ajustes: ¿qué locales manejan caja de emergencia?"):
        st.caption("Marca el local y pon el monto que siempre debe tener. Se pedirá contarla en cada Apertura y Cierre.")
        with st.form("form_emergencia"):
            _montos_em = {}
            for _, _ce in config_df.iterrows():
                _c1, _c2 = st.columns([2, 1])
                _maneja = _c1.checkbox(
                    f"{_ce['local']} maneja caja de emergencia", value=bool(_ce["caja_emergencia"] > 0),
                    key=f"em_si_{_ce['local']}",
                )
                _monto_em = _c2.number_input(
                    f"Monto fijo de {_ce['local']} (S/)", min_value=1, step=100,
                    value=int(_ce["caja_emergencia"]) if _ce["caja_emergencia"] >= 1 else 1000, key=f"em_monto_{_ce['local']}",
                )
                _montos_em[_ce["local"]] = _monto_em if _maneja else 0
            _guardar_em = st.form_submit_button("💾 Guardar", type="primary")
        if _guardar_em:
            try:
                sh.guardar_cajas_emergencia(_montos_em)
            except Exception as error:
                st.error(f"No se pudo confirmar el cambio: {error}")
            else:
                _activos = [f"{l} (S/ {m:,.0f})" for l, m in _montos_em.items() if m]
                st.session_state["msg_emergencia"] = "✅ Caja de emergencia guardada: " + (", ".join(_activos) or "ningún local") + "."
                st.rerun()

    # -------------------------------------------------------------
    # Turnos que debieron cerrar y no cerraron (posible olvido)
    # -------------------------------------------------------------
    # La app no tiene un horario de turno configurado (Config solo trae
    # fondo_minimo/pin/etc.), asi que se usa un umbral generico: un turno
    # cuya Apertura lleva mas de UMBRAL_HORAS_TURNO_ABIERTO horas sin su
    # Cierre probablemente ya no sigue en curso -- se quedo sin cerrar por
    # olvido. Esto tambien atrapa turnos abiertos de un dia anterior (las
    # horas transcurridas ya son varias decenas).
    UMBRAL_HORAS_TURNO_ABIERTO = 8.5

    ultimo_por_turno = (
        df[df["local"].isin(locales_sel) & (df["fecha"] >= sh.hoy_local() - timedelta(days=1))]
        .sort_values("timestamp")
        .groupby(["local", "fecha", "turno"])
        .tail(1)
    )
    turnos_abiertos = ultimo_por_turno[ultimo_por_turno["tipo"] == "Apertura"].copy()
    if not turnos_abiertos.empty:
        _ahora_naive = sh.ahora_local().replace(tzinfo=None)
        turnos_abiertos["horas_abierto"] = (
            _ahora_naive - turnos_abiertos["timestamp"]
        ).dt.total_seconds() / 3600
        turnos_abiertos = turnos_abiertos[
            turnos_abiertos["horas_abierto"] >= UMBRAL_HORAS_TURNO_ABIERTO
        ].sort_values("horas_abierto", ascending=False)

    if not turnos_abiertos.empty:
        st.subheader("⏰ Turnos sin cerrar")
        for _, t in turnos_abiertos.iterrows():
            hora_ap = t["timestamp"].strftime("%H:%M") if pd.notna(t["timestamp"]) else ""
            st.warning(
                f"**{t['local']}** · turno **{t['turno']}** del {t['fecha']}: "
                f"Apertura de **{t['nombre']}** a las {hora_ap} "
                f"(hace {t['horas_abierto']:.1f} horas) sin Cierre registrado."
            )
        st.caption(
            "Puede ser que se olvidaron de registrar el Cierre, o que el "
            "Cierre se hizo pero no se guardo bien -- conviene revisar con "
            "el local."
        )

    # -------------------------------------------------------------
    # KPIs rapidos
    # -------------------------------------------------------------
    col1, col2, col3 = st.columns(3)
    col1.metric("Registros en el rango", len(df_filtrado))

    # Fondo total AHORA = suma del ULTIMO REGISTRO (Apertura o Cierre, el
    # que sea mas reciente) de cada local -- misma logica que Alertas de
    # fondo, mas arriba: si alguien acaba de abrir con plata agregada,
    # eso ya es real y debe contar, sin esperar a que cierren. Usa
    # ultimo_registro_por_local, sin el filtro de fechas, pero
    # respetando el filtro de locales.
    fondo_actual_total = ultimo_registro_por_local.loc[
        ultimo_registro_por_local.index.isin(locales_sel), "total"
    ].sum()
    col2.metric(
        "Fondo total actual (último registro de cada local)",
        f"S/ {fondo_actual_total:,.2f}",
        help="Suma del total (efectivo + tarjeta) del último registro (Apertura o Cierre) de cada local seleccionado.",
    )
    col3.metric(
        "Operaciones totales",
        int(df_filtrado["num_operaciones"].fillna(0).sum()),
    )

# Las pestañas que NO dependen de los calculos de Cuadre/Operaciones/Liquidacion van antes que
# ellos a proposito: Streamlit dibuja la pagina en el orden del codigo y todas las pestañas se
# calculan en cada clic; asi Personal, Incentivos, Comisiones, Registros y Respaldo no esperan a
# que termine el cuadre.

with tab_comisiones:
    # -------------------------------------------------------------
    # Comisiones estimadas (antes pages/8_Comisiones.py, movido acá
    # como pestaña para no tener una pagina de administracion aparte).
    #
    # Estima cuanto genera cada local en comision, a partir del numero
    # de operaciones registradas en los Cierres, multiplicado por una
    # tarifa PROMEDIO por operacion (configurable por local en la hoja
    # 'Config', columna 'soles_por_operacion'). La comision real del
    # BCP varia por tipo de operacion y por contrato, asi que esto es
    # un ESTIMADO, para tener una idea del mes, no el numero exacto.
    #
    # Usa los mismos filtros de Locales / Rango de fechas del sidebar
    # que el resto del Dashboard (no un sidebar aparte, para no
    # duplicar los mismos widgets dos veces en la misma pagina).
    # -------------------------------------------------------------
    st.subheader("💰 Comisiones estimadas")

    cierres_comision = df[
        (df["tipo"] == "Cierre")
        & (df["local"].isin(locales_sel))
        & (df["fecha"].between(desde, hasta))
    ].copy()
    cierres_comision["num_operaciones"] = pd.to_numeric(
        cierres_comision["num_operaciones"], errors="coerce"
    ).fillna(0)

    ops_por_local = (
        cierres_comision.groupby("local")["num_operaciones"].sum().rename("operaciones").reset_index()
    )

    cfg = config_df.drop_duplicates("local").set_index("local")
    # Tolerante a que Config todavia no tenga las columnas nuevas (caché vieja
    # tras un deploy): si faltan, se cae al tipo por nombre y la tarifa default.
    tipo_por_local = cfg["tipo_agente"].to_dict() if "tipo_agente" in cfg.columns else {}
    tarifa_por_local = (
        pd.to_numeric(cfg["soles_por_operacion"], errors="coerce").to_dict()
        if "soles_por_operacion" in cfg.columns
        else {}
    )


    def _tipo_comision(local):
        return tipo_por_local.get(local) or sh._tipo_agente_por_nombre(local)


    def _tarifa_comision(local):
        valor = tarifa_por_local.get(local)
        if valor is None or pd.isna(valor) or valor <= 0:
            return sh.TARIFA_DEFAULT.get(_tipo_comision(local), sh.TARIFA_DEFAULT["normal"])
        return float(valor)


    ops_por_local["tipo_agente"] = ops_por_local["local"].map(_tipo_comision)
    # astype(float): sin ningun Cierre en el rango (p. ej. el dia 1 del mes) la tabla
    # queda vacia y estas columnas salian como texto, lo que rompia la multiplicacion.
    ops_por_local["operaciones"] = ops_por_local["operaciones"].astype(float)
    ops_por_local["soles_por_operacion"] = ops_por_local["local"].map(_tarifa_comision).astype(float)
    ops_por_local["comision"] = (
        ops_por_local["operaciones"] * ops_por_local["soles_por_operacion"]
    )
    ops_por_local = ops_por_local.sort_values("comision", ascending=False)

    st.caption(
        f"Rango: **{desde}** a **{hasta}**. Comisión = operaciones × tarifa promedio por "
        "operación (configurable por local en la hoja `Config`, columna "
        "`soles_por_operacion`). Es un **estimado**."
    )

    # --- KPIs ---
    total_ops_comision = int(ops_por_local["operaciones"].sum())
    total_comision = float(ops_por_local["comision"].sum())
    col1, col2, col3 = st.columns(3)
    col1.metric("Operaciones totales", f"{total_ops_comision:,}")
    col2.metric("Comisión estimada total", f"S/ {total_comision:,.2f}")
    dias_rango = max((hasta - desde).days + 1, 1)
    col3.metric("Promedio por día", f"S/ {total_comision / dias_rango:,.2f}")

    # --- Por tipo de agente ---
    por_tipo = (
        ops_por_local.groupby("tipo_agente")
        .agg(operaciones=("operaciones", "sum"), comision=("comision", "sum"))
        .reset_index()
    )
    st.markdown("**Por tipo de agente**")
    st.dataframe(
        sh.arrow_safe(
            por_tipo.rename(
                columns={
                    "tipo_agente": "Tipo",
                    "operaciones": "Operaciones",
                    "comision": "Comisión estimada (S/)",
                }
            )
        ),
        width="stretch",
        hide_index=True,
    )

    # --- Por local ---
    st.markdown("**Por local**")
    st.dataframe(
        sh.arrow_safe(
            ops_por_local.rename(
                columns={
                    "local": "Local",
                    "tipo_agente": "Tipo",
                    "soles_por_operacion": "Tarifa (S/ x op)",
                    "operaciones": "Operaciones",
                    "comision": "Comisión estimada (S/)",
                }
            )
        ),
        width="stretch",
        hide_index=True,
    )

    if not ops_por_local.empty:
        fig_comision = px.bar(
            ops_por_local,
            x="local",
            y="comision",
            color="tipo_agente",
            labels={"local": "Local", "comision": "Comisión estimada (S/)", "tipo_agente": "Tipo"},
        )
        st.plotly_chart(fig_comision, width="stretch")

    st.caption(
        "Para ajustar una tarifa: en la hoja `Config` del Google Sheet, escribe el "
        "valor en la columna `soles_por_operacion` de ese local (y `tipo_agente` = "
        "superagente / normal). Si lo dejas vacío, se usa el promedio por defecto "
        f"(superagente S/ {sh.TARIFA_DEFAULT['superagente']:.3f}, normal "
        f"S/ {sh.TARIFA_DEFAULT['normal']:.3f})."
    )

    st.divider()
    st.subheader("🧮 Calibrar la tarifa real por local")
    st.caption(
        "El banco no da el detalle, así que se calibra con lo que sí tienes: lo que te pagó de "
        "comisión y las operaciones que registra la app (las de los Cierres). "
        "**Pon el rango de fechas de la izquierda igual al mes de esa comisión** (por ejemplo, el "
        "mes pasado completo)."
    )
    _cierres_cal = df_filtrado[df_filtrado["tipo"] == "Cierre"].copy()
    _cierres_cal["num_operaciones"] = pd.to_numeric(_cierres_cal["num_operaciones"], errors="coerce").fillna(0)
    _ops_app = _cierres_cal.groupby("local")["num_operaciones"].sum()
    base_cal = config_df[["local", "tipo_agente", "soles_por_operacion"]].rename(
        columns={"local": "Local", "tipo_agente": "Tipo", "soles_por_operacion": "Tarifa vigente (S/)"}
    )
    base_cal["Operaciones en la app"] = base_cal["Local"].map(_ops_app).fillna(0).astype(int)
    base_cal["Comisión estimada hoy (S/)"] = base_cal["Operaciones en la app"] * base_cal["Tarifa vigente (S/)"]

    modo_cal = st.radio(
        "¿Qué dato tienes?",
        ["Solo el total de la comisión (todos los locales)", "La comisión de cada local"],
        horizontal=True,
        key="cal_modo",
    )
    cal_resultado = None   # DataFrame con Local y Tarifa nueva
    if modo_cal.startswith("Solo el total"):
        total_pagado = st.number_input(
            "Comisión total que te pagó BCP en ese mes (S/)", min_value=0.0, value=0.0, step=100.0,
            key="cal_total",
        )
        estimada = float(base_cal["Comisión estimada hoy (S/)"].sum())
        st.caption(
            f"Con las tarifas vigentes, la app estima **S/ {estimada:,.2f}** para este rango. "
            "Se escala la tarifa de todos los locales por igual (respetando su diferencia entre "
            "superagente y normal) para que la suma coincida con lo que realmente te pagaron."
        )
        if total_pagado > 0 and estimada > 0:
            factor_cal = total_pagado / estimada
            cal_resultado = base_cal.assign(**{"Tarifa nueva (S/)": base_cal["Tarifa vigente (S/)"] * factor_cal})
            st.metric("Ajuste a las tarifas", f"{(factor_cal - 1) * 100:+.1f}%", f"S/ {total_pagado:,.2f} reales vs S/ {estimada:,.2f} estimados")
    else:
        por_local = base_cal.copy()
        por_local["Comisión pagada (S/)"] = 0.0
        cal_editado = st.data_editor(
            por_local[["Local", "Tipo", "Tarifa vigente (S/)", "Operaciones en la app", "Comisión pagada (S/)"]],
            hide_index=True,
            width="stretch",
            disabled=["Local", "Tipo", "Tarifa vigente (S/)", "Operaciones en la app"],
            column_config={
                "Tarifa vigente (S/)": st.column_config.NumberColumn(format="%.3f"),
                "Comisión pagada (S/)": st.column_config.NumberColumn(min_value=0.0, step=10.0, format="%.2f"),
            },
            key="cal_tarifas_editor",
        )
        validas = cal_editado[
            (cal_editado["Comisión pagada (S/)"] > 0) & (cal_editado["Operaciones en la app"] > 0)
        ]
        if validas.empty:
            st.caption("Escribe la comisión pagada de al menos un local (con operaciones en el rango).")
        else:
            cal_resultado = validas.assign(
                **{"Tarifa nueva (S/)": validas["Comisión pagada (S/)"] / validas["Operaciones en la app"]}
            )

    if cal_resultado is not None and not cal_resultado.empty:
        cal_resultado = cal_resultado.assign(
            **{"Cambio (%)": (cal_resultado["Tarifa nueva (S/)"] / cal_resultado["Tarifa vigente (S/)"] - 1) * 100}
        )
        st.dataframe(
            sh.arrow_safe(cal_resultado[["Local", "Tipo", "Tarifa vigente (S/)", "Tarifa nueva (S/)", "Cambio (%)"]]),
            width="stretch",
            hide_index=True,
            column_config={
                "Tarifa vigente (S/)": st.column_config.NumberColumn(format="%.3f"),
                "Tarifa nueva (S/)": st.column_config.NumberColumn(format="%.3f"),
                "Cambio (%)": st.column_config.NumberColumn(format="%+.1f%%"),
            },
        )
        st.caption(
            "La tarifa se calcula sobre las operaciones que registra la app: es justo la que usan las "
            "proyecciones, así que quedan en la misma vara. Si el personal anota de menos o de más, "
            "la tarifa compensa (por eso es una tarifa «efectiva»)."
        )
        if st.button("💾 Guardar estas tarifas en Config", key="cal_guardar"):
            try:
                sh.guardar_tarifas(dict(zip(cal_resultado["Local"], cal_resultado["Tarifa nueva (S/)"])))
                st.success("Tarifas guardadas en la hoja Config. Comisiones y Metas ya las usan.")
            except (ValueError, RuntimeError) as error:
                st.error(f"No se guardaron las tarifas: {error}")

with tab_registros:
    # -------------------------------------------------------------
    # Tabla consolidada
    # -------------------------------------------------------------
    st.subheader("🗂️ Registros")
    columnas_fotos = [c for c in df_filtrado.columns if c.startswith("foto_")]
    st.dataframe(
        sh.arrow_safe(df_filtrado.drop(columns=columnas_fotos)),
        width="stretch",
        hide_index=True,
    )

    with st.expander("Ver links de fotos de un registro"):
        if not df_filtrado.empty:
            id_elegido = st.selectbox("ID de registro", df_filtrado["id"])
            fila = df_filtrado[df_filtrado["id"] == id_elegido].iloc[0]
            for col in columnas_fotos:
                if fila[col]:
                    st.markdown(f"- [{col}]({fila[col]})")

with tab_respaldo:
    # -------------------------------------------------------------
    # Respaldo: una copia del Google Sheet en Drive (con fecha y hora) y/o un
    # ZIP de CSV para guardar en tu computador. Se hace a pedido, para no gastar
    # lecturas de Google Sheets en cada recarga.
    # -------------------------------------------------------------
    st.subheader("💾 Respaldo de los datos")
    st.caption(
        "Haz una copia antes de cambios grandes y, como hábito, al cerrar cada mes. "
        "El respaldo en Drive es una copia completa del Google Sheet; el ZIP trae los registros, "
        "ajustes, encuestas, notas y personal en CSV (no incluye los PIN de los locales)."
    )
    rb1, rb2 = st.columns(2)
    if rb1.button("Crear respaldo en Drive ahora", key="respaldo_drive"):
        try:
            with st.spinner("Copiando el Google Sheet…"):
                _copia = sh.crear_respaldo_drive()
            st.success(f"Respaldo creado: {_copia['name']}")
            if _copia.get("webViewLink"):
                st.markdown(f"[Abrir el respaldo]({_copia['webViewLink']})")
        except Exception as error:
            st.error(f"No se pudo crear el respaldo: {error}")
    if rb2.button("Preparar descarga (ZIP de CSV)", key="respaldo_zip"):
        try:
            with st.spinner("Armando el ZIP…"):
                st.session_state["respaldo_zip_bytes"] = sh.respaldo_zip_csv()
        except Exception as error:
            st.error(f"No se pudo preparar el ZIP: {error}")
    if "respaldo_zip_bytes" in st.session_state:
        st.download_button(
            "Descargar respaldo (ZIP)",
            data=st.session_state["respaldo_zip_bytes"],
            file_name=f"respaldo_agente_bcp_{sh.hoy_local()}.zip",
            mime="application/zip",
        )


with tab_incentivos:
    # -------------------------------------------------------------
    # Incentivos por encuestas NPS (S/ 10 por encuesta calificada 9 o 10)
    #
    # Viene del incentivo interno del negocio: reemplaza el Google Form
    # aparte que se usaba para esto. El personal registra cada encuesta
    # desde pages/4_Encuestas.py (con el PIN de su local); cambiar el
    # estado de pago SOLO se hace aca, protegido con tu PIN de dueno, para
    # que nadie pueda marcar su propio incentivo como pagado (o invalidarlo)
    # sin que tu lo hayas revisado.
    # -------------------------------------------------------------
    st.subheader("⭐ Incentivos por encuestas NPS (S/ 10 c/u)")
    if "msg_enc_guardada" in st.session_state:
        st.toast(st.session_state.pop("msg_enc_guardada"), icon="✅")

    ESTADOS_PAGO_ENCUESTA = ["Pendiente", "Pagada", "No válido"]

    encuestas_df = sh.get_encuestas_df()
    notas_df = sh.get_notas_df()
    encuestas_df = sh.con_estado_nota(encuestas_df, notas_df)

    # El incentivo solo se paga si la nota del LOCAL en ese mes (la manda el
    # ejecutivo de BCP al cerrar el mes) es de UMBRAL_NOTA_LOCAL o mas.
    st.markdown(
        f"**Nota mensual de cada local (BCP)** — el incentivo se paga solo si es de {sh.UMBRAL_NOTA_LOCAL} o más (nota mínima)"
    )
    _mes_actual = sh.hoy_local().strftime("%Y-%m")
    meses_nota = sorted(
        ({_mes_actual} | set(encuestas_df["mes"].dropna())) if not encuestas_df.empty else {_mes_actual},
        reverse=True,
    )
    st.caption(
        "Una nota **Parcial** (avance del mes que te da BCP) solo informa al personal: no habilita "
        "pagos. La **Final** (al cerrar el mes) es la que decide el incentivo. Cargar de nuevo el "
        "mismo mes y local reemplaza la anterior del mismo tipo. Si instalaste el script del correo "
        "(carpeta apps_script, ver LEEME.md), las notas que manda BCP se cargan solas y aparecen abajo como «Correo BCP»."
    )
    try:
        _notas_sin_local = sh.get_notas_sin_local_df()
    except Exception:
        _notas_sin_local = None
    if _notas_sin_local is not None and not _notas_sin_local.empty:
        st.warning(
            "📬 Hay notas del correo de BCP de un **terminal que no coincide con ningún local** (el nombre del local debe "
            "terminar en -H más los 4 últimos dígitos del terminal). Corrige el nombre en la hoja Config o carga la nota a mano:"
        )
        st.dataframe(sh.arrow_safe(_notas_sin_local), width="stretch", hide_index=True)
    with st.form("form_nota_local", clear_on_submit=True):
        n1, n2, n3 = st.columns(3)
        tipo_nota = n1.selectbox("Tipo", ["Final", "Parcial"])
        mes_nota = n2.selectbox("Mes", meses_nota)
        local_nota = n3.selectbox("Local", config_df["local"].tolist())
        n4, n5, n6 = st.columns(3)
        valor_nota = n4.number_input("Nota", min_value=0.0, max_value=100.0, value=0.0, step=1.0)
        fecha_corte_nota = n5.date_input("Al (solo para Parcial)", value=sh.hoy_local())
        quien_nota = n6.text_input("Cargado por")
        if st.form_submit_button("Guardar nota"):
            if not quien_nota.strip():
                st.error("Escribe quién carga la nota.")
            else:
                sh.guardar_nota(
                    {
                        "mes": mes_nota,
                        "local": local_nota,
                        "nota": valor_nota,
                        "cargado_por": quien_nota.strip(),
                        "timestamp": sh.ahora_local().replace(tzinfo=None).isoformat(timespec="seconds"),
                        "tipo": tipo_nota,
                        "fecha_corte": fecha_corte_nota.strftime("%d/%m") if tipo_nota == "Parcial" else "",
                    }
                )
                st.success("Nota guardada.")
                st.rerun()
    if notas_df.empty:
        st.caption("Todavía no hay notas cargadas: los incentivos quedan «Condicionados».")
    else:
        notas_vista = notas_df.sort_values(["mes", "local"], ascending=[False, True]).copy()
        notas_vista["Estado"] = [
            sh.estado_parcial(n) if t == "Parcial" else sh.estado_nota(n)
            for n, t in zip(notas_vista["nota"], notas_vista["tipo"])
        ]
        st.dataframe(
            sh.arrow_safe(
                notas_vista[["mes", "local", "tipo", "nota", "Estado", "fecha_corte", "cargado_por"]].rename(
                    columns={"mes": "Mes", "local": "Local", "tipo": "Tipo", "nota": "Nota",
                             "fecha_corte": "Al", "cargado_por": "Cargado por"}
                )
            ),
            width="stretch",
            hide_index=True,
        )

    if encuestas_df.empty:
        st.caption("Todavia no se ha registrado ninguna encuesta NPS.")
    else:
        pendientes_todas_df = encuestas_df[encuestas_df["estado_pago"] == "Pendiente"]
        pendientes_df = pendientes_todas_df[pendientes_todas_df["estado_nota"] == "Aprobado"]
        condicionadas_df = pendientes_todas_df[pendientes_todas_df["estado_nota"] == "Condicionado"]
        no_aprobadas_df = pendientes_todas_df[pendientes_todas_df["estado_nota"] == "No aprobado"]
        pagadas_df = encuestas_df[encuestas_df["estado_pago"] == "Pagada"]
        no_validas_df = encuestas_df[encuestas_df["estado_pago"] == "No válido"]

        colA, colB, colC, colD = st.columns(4)
        colA.metric("Encuestas totales", len(encuestas_df))
        colB.metric(
            "Por pagar (local aprobado)",
            f"{len(pendientes_df)} (S/ {pendientes_df['incentivo'].sum():,.2f})",
        )
        colC.metric(
            "Ya pagadas",
            f"{len(pagadas_df)} (S/ {pagadas_df['incentivo'].sum():,.2f})",
        )
        colD.metric("No validas", len(no_validas_df))
        colE, colF = st.columns(2)
        colE.metric(
            "Condicionadas (falta la nota del local)",
            f"{len(condicionadas_df)} (S/ {condicionadas_df['incentivo'].sum():,.2f})",
        )
        colF.metric(
            "No se pagan (nota del local no aprobada)",
            f"{len(no_aprobadas_df)} (S/ {no_aprobadas_df['incentivo'].sum():,.2f})",
        )

        st.caption("Cuanto se le debe a cada trabajador (solo lo pendiente y con local aprobado):")
        if pendientes_df.empty:
            st.success("No hay incentivos por pagar ahora. 👍")
        else:
            resumen_por_nombre = (
                pendientes_df.assign(medio_pago=pendientes_df["medio_pago"].replace("", "Sin definir"))
                .groupby(["local", "nombre", "medio_pago"])["incentivo"]
                .agg(["count", "sum"])
                .reset_index()
                .rename(
                    columns={
                        "local": "Local",
                        "nombre": "Nombre",
                        "medio_pago": "Forma de pago",
                        "count": "Encuestas pendientes",
                        "sum": "Monto pendiente (S/)",
                    }
                )
                .sort_values("Monto pendiente (S/)", ascending=False)
            )
            st.dataframe(sh.arrow_safe(resumen_por_nombre), width="stretch", hide_index=True)

        # ---- Filtro y cambio de estado de varias a la vez
        st.markdown("**Encuestas: filtra, elige varias y cambia su estado**")
        _vistas = {
            "✅ Por pagar (habilitadas)": pendientes_df,
            "⏳ En espera de la nota": condicionadas_df,
            "🚫 No se abonan": no_aprobadas_df,
            "💵 Pagadas": pagadas_df,
            "❌ No válidas": no_validas_df,
            "Todas": encuestas_df,
        }
        _vista = st.radio("Mostrar", list(_vistas), horizontal=True, key="enc_vista")
        _f1, _f2, _f3 = st.columns(3)
        _f_mes = _f1.selectbox("Mes", ["Todos"] + sorted(encuestas_df["mes"].dropna().unique(), reverse=True), key="enc_f_mes")
        _f_local = _f2.selectbox("Local", ["Todos"] + sorted(encuestas_df["local"].unique()), key="enc_f_local")
        _f_nombre = _f3.selectbox("Trabajador", ["Todos"] + sorted(encuestas_df["nombre"].unique()), key="enc_f_nombre")
        encuestas_vista = _vistas[_vista]
        for _col, _valor in (("mes", _f_mes), ("local", _f_local), ("nombre", _f_nombre)):
            if _valor != "Todos":
                encuestas_vista = encuestas_vista[encuestas_vista[_col] == _valor]
        encuestas_vista = encuestas_vista.sort_values("timestamp", ascending=False)

        if encuestas_vista.empty:
            st.info("No hay encuestas con ese filtro.")
        else:
            st.caption(
                f"{len(encuestas_vista)} encuesta(s) · S/ {encuestas_vista['incentivo'].sum():,.2f}. Marca las filas en la "
                "columna de la izquierda; la casilla del encabezado las marca todas."
            )
            _tabla_enc = encuestas_vista[["fecha", "local", "nombre", "incentivo", "medio_pago", "estado_visible"]].copy()
            _tabla_enc["medio_pago"] = _tabla_enc["medio_pago"].replace("", "Sin definir")
            # La seleccion son POSICIONES de fila: la clave lleva los ids mostrados para que, si la lista cambia, la
            # seleccion anterior se descarte y no termine apuntando a otras encuestas.
            _sel = st.dataframe(
                sh.arrow_safe(
                    _tabla_enc.rename(
                        columns={"fecha": "Fecha", "local": "Local", "nombre": "Nombre", "incentivo": "S/",
                                 "medio_pago": "Forma de pago", "estado_visible": "Estado"}
                    )
                ),
                width="stretch",
                hide_index=True,
                on_select="rerun",
                selection_mode="multi-row",
                key="enc_sel_" + hashlib.md5("|".join(encuestas_vista["id"].astype(str)).encode()).hexdigest(),
            )
            elegidas_df = encuestas_vista.iloc[[i for i in _sel.selection.rows if i < len(encuestas_vista)]]
            if not elegidas_df.empty:
                st.markdown(
                    f"**{len(elegidas_df)} elegida(s) · S/ {elegidas_df['incentivo'].sum():,.2f}** — "
                    + ", ".join(f"{n}: S/ {m:,.2f}" for n, m in elegidas_df.groupby("nombre")["incentivo"].sum().items())
                )
                _l1, _l2 = st.columns(2)
                _lote_estado = _l1.selectbox(
                    "Cambiar estado a", ESTADOS_PAGO_ENCUESTA, index=ESTADOS_PAGO_ENCUESTA.index("Pagada"), key="enc_lote_estado"
                )
                _lote_medio = _l2.selectbox(
                    "Forma de pago", ["No cambiar"] + sh.MEDIOS_PAGO_ENCUESTA, key="enc_lote_medio"
                )
                # Misma regla que al cambiar una sola: no se paga sin nota Final aprobada del local en ese mes.
                _bloqueadas = elegidas_df[
                    (elegidas_df["estado_pago"] != "Pagada") & (elegidas_df["estado_nota"] != "Aprobado")
                ] if _lote_estado == "Pagada" else elegidas_df.iloc[0:0]
                if not _bloqueadas.empty:
                    st.error(
                        f"{len(_bloqueadas)} de las elegidas no se pueden pagar porque su local no tiene nota Final aprobada "
                        f"ese mes (mínimo {sh.UMBRAL_NOTA_LOCAL}): "
                        + ", ".join(sorted({f"{r['local']} {r['mes']}" for _, r in _bloqueadas.iterrows()}))
                        + ". Quítalas de la selección."
                    )
                if st.button(
                    f"Cambiar {len(elegidas_df)} a «{_lote_estado}»", type="primary",
                    disabled=not _bloqueadas.empty, key="enc_lote_guardar",
                ):
                    try:
                        _n = sh.actualizar_encuestas(
                            elegidas_df["id"].tolist(),
                            estado_pago=_lote_estado,
                            medio_pago=None if _lote_medio == "No cambiar" else _lote_medio,
                        )
                    except Exception as error:
                        st.error(f"No se pudo confirmar el cambio: {error} Toca «🔄 Actualizar datos» y revisa.")
                    else:
                        st.session_state["msg_enc_guardada"] = f"{_n} encuesta(s) guardadas como «{_lote_estado}»."
                        st.rerun()

        st.markdown("**Detalle de esas encuestas (ver capturas y corregir una por una):**")
        for _, fila_encuesta in encuestas_vista.iterrows():
            _sube = fila_encuesta["timestamp"]
            _otro_mes = pd.notna(_sube) and (_sube.year, _sube.month) != (
                fila_encuesta["fecha"].year, fila_encuesta["fecha"].month
            )
            titulo_encuesta = (
                f"{'⚠️ ' if _otro_mes else ''}{fila_encuesta['fecha']} · {fila_encuesta['local']} · "
                f"{fila_encuesta['nombre']} "
                f"· Nota {fila_encuesta['nota']} · {fila_encuesta['estado_visible']} "
                f"· {fila_encuesta['medio_pago'] or 'Sin forma de pago'}"
            )
            with st.expander(titulo_encuesta):
                # Chicas por defecto; con el check se ven a ancho completo. Las
                # sirve la app (no un link de Drive), asi funciona aunque la
                # carpeta de Drive no este compartida.
                id_enc = fila_encuesta["id"]
                for campo, etiqueta in [
                    ("captura_correo", "Correo"),
                    ("captura_mensaje_exito", "Mensaje de éxito"),
                ]:
                    imagen = sh.descargar_imagen_drive(fila_encuesta[campo])
                    if imagen:
                        grande = st.checkbox(
                            f"🔍 Ver «{etiqueta}» más grande", key=f"zoom_{id_enc}_{campo}"
                        )
                        sh.mostrar_imagen(
                            imagen, ancho_px=None if grande else 260, caption=etiqueta
                        )
                    else:
                        st.caption(f"{etiqueta}: no se pudo cargar.")

                st.caption(
                    f"Fecha de la encuesta (la que declaró quien la subió): **{fila_encuesta['fecha']}** · "
                    f"subida el {_sube:%Y-%m-%d %H:%M}"
                    + (
                        " · ⚠️ **es de un mes distinto al de la subida: verifícala con la captura del correo**"
                        if _otro_mes
                        else ""
                    )
                )
                medios_opc = ["Sin definir"] + sh.MEDIOS_PAGO_ENCUESTA
                medio_actual = fila_encuesta["medio_pago"] or "Sin definir"
                estado_actual = fila_encuesta["estado_pago"]
                if estado_actual not in ESTADOS_PAGO_ENCUESTA:
                    estado_actual = "Pendiente"

                # Los dos campos se guardan JUNTOS con un solo boton: asi cambiar
                # uno no recarga toda la pagina (ni vuelve a leer Google Sheets)
                # antes de poder cambiar el otro.
                with st.form(f"form_enc_{fila_encuesta['id']}"):
                    nueva_fecha = st.date_input(
                        "Fecha de la encuesta",
                        value=fila_encuesta["fecha"],
                        max_value=sh.hoy_local(),
                        key=f"fecha_{fila_encuesta['id']}",
                        help="Corrígela si quien subió la encuesta puso la fecha de subida en vez de la fecha real "
                        "del correo: de ella depende a qué mes y a qué nota NPS pertenece.",
                    )
                    nuevo_medio = st.selectbox(
                        "Forma de pago",
                        medios_opc,
                        index=medios_opc.index(medio_actual) if medio_actual in medios_opc else 0,
                        key=f"medio_{fila_encuesta['id']}",
                    )
                    nuevo_estado = st.selectbox(
                        "Estado",
                        ESTADOS_PAGO_ENCUESTA,
                        index=ESTADOS_PAGO_ENCUESTA.index(estado_actual),
                        key=f"estado_{fila_encuesta['id']}",
                    )
                    guardar_enc = st.form_submit_button("Guardar cambios")
                if guardar_enc:
                    cambio_medio = nuevo_medio != medio_actual and nuevo_medio != "Sin definir"
                    cambio_estado = nuevo_estado != estado_actual
                    cambio_fecha = nueva_fecha != fila_encuesta["fecha"]
                    # Si se corrige la fecha, el pago se evalua con la nota del mes NUEVO.
                    _estado_nota_nuevo = (
                        sh.con_estado_nota(
                            pd.DataFrame([{"fecha": nueva_fecha, "local": fila_encuesta["local"]}]),
                            notas_df,
                        )["estado_nota"].iloc[0]
                        if cambio_fecha
                        else fila_encuesta["estado_nota"]
                    )
                    if nuevo_estado == "Pagada" and (cambio_estado or cambio_fecha) and _estado_nota_nuevo != "Aprobado":
                        st.error(
                            "No se puede marcar como pagada: la nota del local en "
                            f"{nueva_fecha:%Y-%m} está «{_estado_nota_nuevo}» "
                            f"(la nota mínima para pagar es {sh.UMBRAL_NOTA_LOCAL})."
                        )
                    elif cambio_medio or cambio_estado or cambio_fecha:
                        try:
                            sh.actualizar_encuesta(
                                fila_encuesta["id"],
                                estado_pago=nuevo_estado if cambio_estado else None,
                                medio_pago=nuevo_medio if cambio_medio else None,
                                fecha=nueva_fecha.isoformat() if cambio_fecha else None,
                                observaciones=(
                                    (str(fila_encuesta["observaciones"] or "").strip() + " | ").lstrip(" |")
                                    + f"Fecha corregida por administración de {fila_encuesta['fecha']} a {nueva_fecha}"
                                    if cambio_fecha
                                    else None
                                ),
                            )
                        except (ValueError, RuntimeError) as error:
                            st.error(f"No se guardó: {error}")
                        else:
                            _partes = []
                            if cambio_medio:
                                _partes.append(f"forma de pago: {nuevo_medio}")
                            if cambio_estado:
                                _partes.append(f"estado: {nuevo_estado}")
                            if cambio_fecha:
                                _partes.append(f"fecha: {nueva_fecha}")
                            st.session_state["msg_enc_guardada"] = (
                                f"Guardado y confirmado en la hoja ({', '.join(_partes)})."
                            )
                            st.rerun()
                    else:
                        st.info("No hay cambios para guardar.")


with tab_personal:
    # -------------------------------------------------------------
    # Personal: une las distintas formas en que alguien firmo su nombre y
    # desambigua nombres repetidos por local (p. ej. "Ana" en Colon es una
    # persona y en Fer213 otra). Lo que se cargue aca se aplica a TODOS los
    # reportes (Cuadre, Liquidacion, Historial...).
    # -------------------------------------------------------------
    st.subheader("👥 Personal")
    st.caption(
        "Cada persona tiene un nombre oficial, su local habitual y los nombres con los que "
        "firmó antes (alias). Los registros se unifican por alias; si un alias lo comparten "
        "dos personas (p. ej. «Ana»), se usa el local del registro para decidir cuál es."
    )

    _cal = sh.sincronizar_calendario()   # el dia de pago de cada trabajador viene de la app Calendario
    if _cal is not None:
        if _cal["error"]:
            st.warning(f"📅 Calendario: {_cal['error']} Se mantienen los días de pago que ya estaban.")
        else:
            st.caption(
                f"📅 Los días de pago vienen de Calendario (Gastos → Planilla). Última revisión: {_cal['hora']}. "
                "El corte queda un día antes del pago. Cámbialos allá: lo que cambies aquí se reemplaza."
            )
        for _c in _cal["cambios"]:
            _corte_txt = "fin de mes" if _c["dia_corte"] == 31 else f"el {_c['dia_corte']}"
            st.success(f"{_c['nombre']}: día de pago {_c['antes'] or 'sin fijar'} → {_c['dia_pago']}, corte {_corte_txt}.")
        for _a in _cal["avisos"]:
            st.warning(_a)
        if st.button("🔄 Sincronizar con Calendario ahora", key="cal_sync"):
            sh.sincronizar_calendario.clear()
            st.rerun()

    personal_df = sh.get_personal_df()
    if personal_df.empty:
        st.info("Todavía no hay personal cargado. Agrega a la primera persona abajo.")
    else:
        st.dataframe(
            sh.arrow_safe(
                personal_df.rename(
                    columns={"nombre": "Nombre oficial", "local": "Local habitual",
                             "alias": "Alias (separados por |)", "activo": "Activo",
                             "dia_corte": "Día de corte", "dia_pago": "Día de pago"}
                )
            ),
            width="stretch",
            hide_index=True,
        )
        st.caption("Para editar o desactivar a alguien, cambia su fila directo en la hoja «Personal» del Google Sheet.")

    @st.fragment
    def _ciclo_de_pago():
        with st.expander("📅 Ciclo de pago de cada trabajador (corte y día de cobro)"):
            st.caption(
                "Cada trabajador se liquida con su propio ciclo: fija aquí su día de corte (el último día que cuenta; 31 = fin de mes) "
                "y el día en que cobra. La liquidación, la hoja del cajero y los avisos del bot usan su ciclo solos."
            )
            _libres = rp.sin_ciclo_configurado(personal_df)
            if _libres:
                st.warning(
                    f"Sin ciclo configurado ({len(_libres)}): {', '.join(_libres)}. Mientras tanto se les liquida por mes calendario "
                    "(corte a fin de mes, pago el día 1)."
                )
            if "ciclo_pers_msg" in st.session_state:
                st.success(st.session_state.pop("ciclo_pers_msg"))
            _con_nombre = personal_df[personal_df["nombre"] != ""].reset_index(drop=True)
            if _con_nombre.empty:
                st.info("Primero agrega a alguien al personal.")
                return
            _etiquetas = [f"{r['nombre']} · {r['local']}".rstrip(" ·") for _, r in _con_nombre.iterrows()]
            _i = st.selectbox("Trabajador", range(len(_etiquetas)), format_func=lambda k: _etiquetas[k], key="ciclo_pers_eleg")
            _fila = _con_nombre.iloc[_i]
            _tiene = bool(str(_fila.get("dia_corte", "")).strip() or str(_fila.get("dia_pago", "")).strip())
            _c0, _p0 = cuadre.normalizar_ciclo(_fila.get("dia_corte", ""), _fila.get("dia_pago", ""))
            _cc, _cp = st.columns(2)
            _corte = _cc.number_input("Día de corte", 1, 31, _c0, key=f"ciclo_pers_corte_{_i}",
                                      help="El último día que cuenta en el ciclo. 31 = el último día del mes (ciclo = mes completo).")
            _pago = _cp.number_input("Día de pago", 1, 31, _p0, key=f"ciclo_pers_pago_{_i}",
                                     help="El día del mes en que cobra. 31 = fin de mes. Siempre es después del corte.")
            _m = cuadre.momentos_del_ciclo(sh.hoy_local(), int(_corte), int(_pago))
            _ec = cuadre.ciclo_en_curso(sh.hoy_local(), int(_corte))
            st.info(
                f"Último ciclo cerrado: **{_m['etiqueta']}** → se le paga el **{_m['dia_pago']:%d/%m/%Y}**.  \n"
                f"Ciclo en curso: **{_ec[2]}**."
            )
            _b1, _b2 = st.columns(2)
            if _b1.button("💾 Guardar este ciclo", key=f"ciclo_pers_guardar_{_i}", type="primary"):
                try:
                    sh.guardar_ciclo_persona(_fila["nombre"], _fila["local"], int(_corte), int(_pago))
                except Exception as _e_c:
                    st.error(f"No se pudo guardar: {_e_c}")
                else:
                    st.session_state["ciclo_pers_msg"] = (
                        f"✅ {_fila['nombre']}: corte el {int(_corte)}, cobra el {int(_pago)}."
                    )
                    st.rerun()
            if _tiene and _b2.button("↩️ Quitar su ciclo (vuelve a mes calendario)", key=f"ciclo_pers_quitar_{_i}"):
                try:
                    sh.guardar_ciclo_persona(_fila["nombre"], _fila["local"], "", "")
                except Exception as _e_c:
                    st.error(f"No se pudo guardar: {_e_c}")
                else:
                    st.session_state["ciclo_pers_msg"] = f"✅ {_fila['nombre']} ya no tiene ciclo propio (se liquida por mes calendario)."
                    st.rerun()

    if not personal_df.empty:
        _ciclo_de_pago()

    _conflictos = sh.conflictos_alias(personal_df)
    if _conflictos:
        st.error(
            "Hay nombres que apuntan a más de una persona y la app no puede decidir cuál es "
            "(por eso a veces salen separados en Liquidación). Usa «Fusionar personas duplicadas» "
            "o «Reasignar un nombre registrado» para dejar una sola:"
        )
        for c in _conflictos:
            st.markdown(f"- **{c['nombre']}** → " + " · ".join(c["personas"]))

    # Todos los nombres que aparecen en la app, de DONDE vengan: registros de
    # caja, encuestas y reposiciones (campo "Repuso" de los ajustes). Una
    # persona puede estar solo en las encuestas, y de ahi sale "otra persona"
    # en Liquidacion aunque no tenga registros de caja.
    _fuentes_nombres = [
        df[["nombre_original", "local", "nombre", "fecha"]].assign(Origen="Registros")
    ]
    _enc_nombres = sh.get_encuestas_df()
    if not _enc_nombres.empty:
        _fuentes_nombres.append(
            _enc_nombres[["nombre_original", "local", "nombre", "fecha"]].assign(Origen="Encuestas")
        )
    _aj_nombres = sh.get_ajustes_df()
    if not _aj_nombres.empty and (_aj_nombres["repuso_original"] != "").any():
        _aj_rep = _aj_nombres[_aj_nombres["repuso_original"] != ""]
        _fuentes_nombres.append(
            _aj_rep[["repuso_original", "local", "repuso", "fecha"]]
            .rename(columns={"repuso_original": "nombre_original", "repuso": "nombre"})
            .assign(Origen="Reposiciones")
        )
    todos_nombres = pd.concat(_fuentes_nombres, ignore_index=True)

    # Nombres que NO coinciden con ninguna persona/alias de la hoja Personal:
    # son los que hacen aparecer "mas nombres" en Liquidacion y los reportes.
    _mapa_pers = sh.mapa_alias(personal_df)
    sin_asignar = (
        todos_nombres.groupby(["nombre_original", "local"])
        .agg(Apariciones=("nombre", "size"), Origen=("Origen", lambda s: ", ".join(sorted(set(s)))))
        .reset_index()
    )
    sin_asignar = sin_asignar[
        [sh.clave_alias(n) not in _mapa_pers for n in sin_asignar["nombre_original"]]
    ]
    if sin_asignar.empty:
        st.success("Todos los nombres registrados están asignados a una persona del Personal.")
    else:
        oficiales_pers = sorted(set(personal_df["nombre"])) if not personal_df.empty else []
        sin_asignar = sin_asignar.assign(
            Sugerencia=[sh.sugerir_oficial(n, oficiales_pers) for n in sin_asignar["nombre_original"]]
        ).rename(columns={"nombre_original": "Nombre registrado", "local": "Local"})
        st.warning(
            f"{len(sin_asignar)} nombre(s) registrado(s) no están asignados a nadie del Personal, "
            "por eso salen como personas aparte en Liquidación y en los reportes."
        )
        st.dataframe(sh.arrow_safe(sin_asignar), width="stretch", hide_index=True)
        if oficiales_pers:
            u1, u2, u3 = st.columns([2, 2, 1])
            nombre_sin = u1.selectbox(
                "Nombre registrado", sin_asignar["Nombre registrado"].tolist(), key="alias_nombre_sin"
            )
            sugerido = sin_asignar.loc[sin_asignar["Nombre registrado"] == nombre_sin, "Sugerencia"].iloc[0]
            etiquetas_pers = [f"{r['nombre']} · {r['local']}" for _, r in personal_df.iterrows()]
            idx_sug = next(
                (i for i, r in enumerate(personal_df.itertuples()) if r.nombre == sugerido), 0
            )
            destino = u2.selectbox(
                "Es en realidad…", range(len(etiquetas_pers)),
                format_func=lambda i: etiquetas_pers[i], index=idx_sug,
                key=f"alias_destino_{nombre_sin}",
            )
            u3.write("")
            if u3.button("Unir", key="alias_unir"):
                fila_dest = personal_df.iloc[destino]
                alias_nuevos = [a for a in fila_dest["alias"].split("|") if a.strip()]
                if nombre_sin not in alias_nuevos:
                    alias_nuevos.append(nombre_sin)
                sh.actualizar_persona(
                    fila_dest["nombre"], fila_dest["local"],
                    {"nombre": fila_dest["nombre"], "local": fila_dest["local"],
                     "alias": "|".join(alias_nuevos), "activo": fila_dest["activo"] or "Sí"},
                )
                st.success(f"«{nombre_sin}» ahora se cuenta como {fila_dest['nombre']}.")
                st.rerun()
        st.caption("Si es una persona nueva, agrégala más abajo en «Agregar persona».")

    if not personal_df.empty:
        st.markdown("**Reasignar un nombre registrado**")
        st.caption(
            "Para cualquier nombre (de registros de caja, encuestas o reposiciones), esté ya asignado o no: se muestra a quién "
            "se cuenta hoy y puedes cambiarlo. Sirve cuando un nombre quedó unido a la persona "
            "equivocada."
        )
        cuenta_hoy = todos_nombres.drop_duplicates("nombre_original").set_index("nombre_original")["nombre"].to_dict()
        etiquetas_reas = [f"{r['nombre']} · {r['local']}" for _, r in personal_df.iterrows()]
        ra, rb, rc = st.columns([2, 2, 1])
        nombre_reas = ra.selectbox(
            "Nombre registrado",
            sorted(cuenta_hoy),
            format_func=lambda n: f"{n}  →  hoy cuenta como {cuenta_hoy.get(n, n)}",
            key="reasignar_nombre",
        )
        destino_reas = rb.selectbox(
            "Contarlo como…", range(len(etiquetas_reas)),
            format_func=lambda i: etiquetas_reas[i], key=f"reasignar_destino_{nombre_reas}",
        )
        rc.write("")
        if rc.button("Reasignar", key="reasignar_btn"):
            clave_reas = sh.clave_alias(nombre_reas)
            oficial_de = [p["nombre"] for _, p in personal_df.iterrows() if sh.clave_alias(p["nombre"]) == clave_reas]
            if oficial_de and sh.clave_alias(personal_df.iloc[destino_reas]["nombre"]) != clave_reas:
                st.error(
                    f"«{nombre_reas}» es el nombre oficial de una persona cargada: para unirla con "
                    "otra usa «Fusionar personas duplicadas»."
                )
            else:
                nuevos_alias = {}
                for pos, (_, p) in enumerate(personal_df.iterrows()):
                    lista = [a for a in p["alias"].split("|") if a.strip() and sh.clave_alias(a) != clave_reas]
                    nuevos_alias[pos] = lista
                if sh.clave_alias(personal_df.iloc[destino_reas]["nombre"]) != clave_reas:
                    nuevos_alias[destino_reas].append(nombre_reas)
                for pos, (_, p) in enumerate(personal_df.iterrows()):
                    if "|".join(nuevos_alias[pos]) != p["alias"]:
                        sh.actualizar_persona(
                            p["nombre"], p["local"],
                            {"nombre": p["nombre"], "local": p["local"],
                             "alias": "|".join(nuevos_alias[pos]), "activo": p["activo"] or "Sí"},
                        )
                st.success(f"«{nombre_reas}» ahora se cuenta como {personal_df.iloc[destino_reas]['nombre']}.")
                st.rerun()

    st.markdown("**Nombres tal como se registraron**")
    detectados = (
        todos_nombres.groupby(["nombre_original", "local"])
        .agg(Apariciones=("nombre", "size"), Ultimo=("fecha", "max"), Se_muestra_como=("nombre", "first"),
             Origen=("Origen", lambda s: ", ".join(sorted(set(s)))))
        .reset_index()
        .rename(columns={"nombre_original": "Nombre registrado", "local": "Local",
                         "Ultimo": "Última vez", "Se_muestra_como": "Se muestra como"})
        .sort_values(["Nombre registrado", "Local"])
    )
    st.dataframe(sh.arrow_safe(detectados), width="stretch", hide_index=True)

    st.markdown("**Días fuera de su local habitual (rotaciones)**")
    habituales = (
        personal_df[personal_df["nombre"] != ""]
        .drop_duplicates("nombre")[["nombre", "local"]]
        .rename(columns={"local": "Local habitual"})
    )
    rotaciones = df[df["fecha"].between(desde, hasta)].merge(habituales, on="nombre", how="inner")
    # Se compara la TIENDA donde registro: que se mude un equipo no es una rotacion.
    rotaciones["local"] = rotaciones["local_original"]
    rotaciones = rotaciones[
        [not cuadre.misma_tienda(a, b) for a, b in zip(rotaciones["local"], rotaciones["Local habitual"])]
    ]
    if rotaciones.empty:
        st.caption("Sin rotaciones en el rango de fechas seleccionado (o falta cargar el Personal).")
    else:
        st.dataframe(
            sh.arrow_safe(
                rotaciones.groupby(["fecha", "nombre", "local", "Local habitual", "turno"])
                .agg(Registros=("id", "count"))
                .reset_index()
                .sort_values(["fecha", "nombre"], ascending=[False, True])
                .rename(columns={"fecha": "Fecha", "nombre": "Persona",
                                 "local": "Registró en", "turno": "Turno"})
            ),
            width="stretch",
            hide_index=True,
        )

    if len(personal_df) >= 2:
        st.markdown("**Fusionar personas duplicadas**")
        st.caption(
            "Si una misma persona quedó cargada dos o más veces (por ejemplo «Yovana», «Yovana Sumir» "
            "y «Yovana Sumiri»), elige cuál se queda y cuáles se unen a ella. Los nombres de las "
            "unidas pasan a ser alias de la que se queda, así que sus registros se cuentan juntos."
        )
        etiquetas_fus = [f"{r['nombre']} · {r['local']}" for _, r in personal_df.iterrows()]
        quedan = st.selectbox(
            "Persona que se queda (nombre oficial correcto)", range(len(etiquetas_fus)),
            format_func=lambda i: etiquetas_fus[i], key="fusion_destino",
        )
        a_unir = st.multiselect(
            "Personas que se unen a ella (se quitan de la lista)",
            [i for i in range(len(etiquetas_fus)) if i != quedan],
            format_func=lambda i: etiquetas_fus[i], key=f"fusion_origen_{quedan}",
        )
        confirma_fusion = st.checkbox(
            "Confirmo que son la misma persona", key=f"fusion_confirma_{quedan}"
        )
        if st.button("Fusionar", key="fusion_btn"):
            if not a_unir:
                st.error("Elige al menos una persona para unir.")
            elif not confirma_fusion:
                st.error("Marca la casilla de confirmación.")
            else:
                destino_f = personal_df.iloc[quedan]
                alias_f = [a for a in destino_f["alias"].split("|") if a.strip()]
                for i in a_unir:
                    origen = personal_df.iloc[i]
                    for a in [origen["nombre"]] + [x for x in origen["alias"].split("|") if x.strip()]:
                        if a != destino_f["nombre"] and a not in alias_f:
                            alias_f.append(a)
                sh.actualizar_persona(
                    destino_f["nombre"], destino_f["local"],
                    {"nombre": destino_f["nombre"], "local": destino_f["local"],
                     "alias": "|".join(alias_f), "activo": destino_f["activo"] or "Sí"},
                )
                for i in a_unir:
                    origen = personal_df.iloc[i]
                    sh.eliminar_persona(origen["nombre"], origen["local"])
                st.success(f"Listo: ahora se cuentan juntos como {destino_f['nombre']}.")
                st.rerun()

    st.markdown("**Agregar persona**")
    if "msg_persona" in st.session_state:
        st.success(st.session_state.pop("msg_persona"))
    with st.form("form_persona", clear_on_submit=True):
        c1, c2 = st.columns(2)
        oficiales_existentes = sorted(set(personal_df["nombre"])) if not personal_df.empty else []
        nombre_existente = c1.selectbox(
            "Nombre oficial (elige uno ya cargado)", ["— Nueva persona —"] + oficiales_existentes,
            help="Útil si la misma persona trabaja en otro local o quieres evitar errores al escribirlo.",
        )
        nombre_nuevo = c1.text_input(
            "…o escribe el nombre oficial de una persona nueva", placeholder="Ej: Ana León"
        )
        nombre_oficial = nombre_nuevo.strip() or (
            "" if nombre_existente == "— Nueva persona —" else nombre_existente
        )
        local_habitual = c2.selectbox("Local habitual", config_df["local"].tolist())
        alias_sel = st.multiselect(
            "Alias (nombres con los que ha firmado)",
            sorted(todos_nombres["nombre_original"].unique()),
            help="Elige todas las formas en que aparece su nombre en los registros.",
        )
        activa = st.checkbox("Sigue trabajando", value=True)
        if st.form_submit_button("Agregar persona"):
            if not nombre_oficial.strip():
                st.error("Elige un nombre oficial de la lista o escribe el de una persona nueva.")
            elif (
                not personal_df.empty
                and ((personal_df["nombre"].str.lower() == nombre_oficial.strip().lower())
                     & (personal_df["local"] == local_habitual)).any()
            ):
                st.error("Esa persona ya está cargada en ese local.")
            else:
                try:
                    _fila_nueva = sh.guardar_persona(
                        {
                            "nombre": nombre_oficial.strip(),
                            "local": local_habitual,
                            "alias": "|".join(alias_sel),
                            "activo": "Sí" if activa else "No",
                        }
                    )
                except Exception as error:
                    st.error(
                        f"No se pudo confirmar que {nombre_oficial.strip()} ({local_habitual}) quedó guardado: {error} "
                        "Toca «🔄 Actualizar datos» y búscalo en la tabla antes de agregarlo otra vez."
                    )
                else:
                    st.session_state["msg_persona"] = (
                        f"✅ {nombre_oficial.strip()} quedó guardado en {local_habitual} "
                        f"(fila {_fila_nueva} de la hoja Personal)."
                    )
                    st.rerun()

    if not personal_df.empty:
        st.markdown("**Editar persona**")
        etiquetas_personal = [f"{r['nombre']} · {r['local']}" for _, r in personal_df.iterrows()]
        idx_edit = st.selectbox(
            "Persona a editar", range(len(etiquetas_personal)),
            format_func=lambda i: etiquetas_personal[i], key="persona_a_editar",
        )
        actual = personal_df.iloc[idx_edit]
        alias_actuales = [a for a in actual["alias"].split("|") if a.strip()]
        opciones_alias = sorted(set(todos_nombres["nombre_original"].unique()) | set(alias_actuales))
        locales_cfg = config_df["local"].tolist()
        with st.form(f"form_editar_persona_{idx_edit}"):
            e1, e2 = st.columns(2)
            nuevo_nombre = e1.text_input("Nombre oficial", value=actual["nombre"])
            nuevo_local = e2.selectbox(
                "Local habitual", locales_cfg,
                index=locales_cfg.index(actual["local"]) if actual["local"] in locales_cfg else 0,
            )
            nuevos_alias = st.multiselect("Alias", opciones_alias, default=alias_actuales)
            sigue = st.checkbox("Sigue trabajando", value=actual["activo"].lower() not in {"no", "false", "0"})
            if st.form_submit_button("Guardar cambios"):
                if not nuevo_nombre.strip():
                    st.error("Escribe el nombre oficial.")
                else:
                    sh.actualizar_persona(
                        actual["nombre"], actual["local"],
                        {
                            "nombre": nuevo_nombre.strip(),
                            "local": nuevo_local,
                            "alias": "|".join(nuevos_alias),
                            "activo": "Sí" if sigue else "No",
                        },
                    )
                    st.success("Cambios guardados.")
                    st.rerun()

with tab_operaciones:
    # -------------------------------------------------------------
    # Graficos
    # -------------------------------------------------------------
    _cierres_ops = df_filtrado[df_filtrado["tipo"] == "Cierre"].copy()
    _cierres_ops["num_operaciones"] = pd.to_numeric(
        _cierres_ops["num_operaciones"], errors="coerce"
    ).fillna(0)

    # -------------------------------------------------------------
    # Meta de operaciones por turno: estadistica para decidir (y exigir) un
    # minimo por turno. Un "turno" aca es local + fecha + Mañana/Tarde, con sus
    # operaciones sumadas de TODOS sus Cierres. Solo cuentan turnos ya cerrados
    # (si el ultimo registro es una Apertura, las operaciones estan a medias).
    # -------------------------------------------------------------
    st.subheader("🎯 Mínimo de operaciones por turno")
    st.caption(
        "Cuántas operaciones hace cada turno de cada local, para fijar un mínimo realista. "
        "Usa el rango de fechas de la izquierda: con más días (por ejemplo 2 o 3 meses) la "
        "estadística es más confiable. Solo cuenta turnos ya cerrados."
    )
    _ultimo_por_turno = (
        df_filtrado.sort_values("timestamp").groupby(["local", "fecha", "turno"]).tail(1)
    )
    _turnos_cerrados = _ultimo_por_turno[_ultimo_por_turno["tipo"] == "Cierre"][
        ["local", "fecha", "turno"]
    ]
    ops_turnos = (
        _cierres_ops.groupby(["local", "fecha", "turno"])
        .agg(
            operaciones=("num_operaciones", "sum"),
            personas=("nombre", lambda s: ", ".join(sorted(set(x for x in s if str(x).strip())))),
        )
        .reset_index()
        .merge(_turnos_cerrados, on=["local", "fecha", "turno"], how="inner")
    )
    tarifa_local = config_df.set_index("local")["soles_por_operacion"].to_dict()
    if ops_turnos.empty:
        st.caption("Todavía no hay turnos cerrados con operaciones en el rango seleccionado.")
    else:
        ops_turnos["comision"] = ops_turnos["operaciones"] * ops_turnos["local"].map(tarifa_local).fillna(0)

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Turnos analizados", f"{len(ops_turnos):,}")
        k2.metric("Mediana de operaciones", f"{ops_turnos['operaciones'].median():,.0f}")
        k3.metric("Promedio", f"{ops_turnos['operaciones'].mean():,.0f}")
        k4.metric(
            "Comisión estimada promedio por turno",
            f"S/ {ops_turnos['comision'].mean():,.2f}",
            help="Operaciones × tarifa por operación de cada local (hoja Config).",
        )

        def _resumen_ops(g):
            o = g["operaciones"]
            return pd.Series(
                {
                    "Turnos": len(o),
                    "Mínimo": o.min(),
                    "25% (cuartil bajo)": o.quantile(0.25),
                    "Mediana": o.median(),
                    "Promedio": o.mean(),
                    "75%": o.quantile(0.75),
                    "Máximo": o.max(),
                    "Comisión prom. (S/)": g["comision"].mean(),
                }
            )

        distribucion = (
            ops_turnos.groupby(["local", "turno"])[["operaciones", "comision"]]
            .apply(_resumen_ops)
            .reset_index()
            .rename(columns={"local": "Local", "turno": "Turno"})
            .sort_values(["Turno", "Local"])
        )
        st.markdown("**Distribución de operaciones por local y turno**")
        st.dataframe(
            sh.arrow_safe(distribucion),
            width="stretch",
            hide_index=True,
            column_config={
                c: st.column_config.NumberColumn(format="%.0f")
                for c in ["Mínimo", "25% (cuartil bajo)", "Mediana", "Promedio", "75%", "Máximo"]
            }
            | {"Comisión prom. (S/)": st.column_config.NumberColumn(format="%.2f")},
        )

        # La meta se DEFINE en la pestaña 🎯 Metas; aca solo se ve cuanto la cumple
        # cada turno historicamente.
        _metas_vig = {}
        for _, _c in config_df.iterrows():
            _metas_vig[(_c["local"], "Mañana")] = int(_c["meta_ops_manana"])
            _metas_vig[(_c["local"], "Tarde")] = int(_c["meta_ops_tarde"])
        ops_turnos["meta"] = [_metas_vig.get((l, t), 0) for l, t in zip(ops_turnos["local"], ops_turnos["turno"])]
        con_meta = ops_turnos[ops_turnos["meta"] > 0]
        st.markdown("**Cumplimiento de la meta vigente**")
        if con_meta.empty:
            st.info("Todavía no hay metas definidas: créalas en la pestaña **🎯 Metas**.")
        else:
            con_meta = con_meta.assign(cumple=con_meta["operaciones"] >= con_meta["meta"])
            cumpl = (
                con_meta.groupby(["turno", "local"])
                .agg(Meta=("meta", "first"), Turnos=("cumple", "size"), Cumplen=("cumple", "sum"))
                .reset_index()
                .sort_values(["turno", "local"])
                .rename(columns={"turno": "Turno", "local": "Local"})
            )
            cumpl["% que cumple"] = cumpl["Cumplen"] / cumpl["Turnos"] * 100
            st.dataframe(
                sh.arrow_safe(cumpl),
                width="stretch",
                hide_index=True,
                column_config={"% que cumple": st.column_config.NumberColumn(format="%.0f%%")},
            )

        fig_hist = px.histogram(
            ops_turnos,
            x="operaciones",
            color="turno",
            facet_col="local",
            facet_col_wrap=3,
            nbins=15,
            labels={"operaciones": "Operaciones en el turno", "turno": "Turno", "count": "Turnos", "local": "Local"},
        )
        st.plotly_chart(fig_hist, width="stretch")

    st.divider()
    st.subheader("🕐 Movimientos por turno")
    st.caption(
        "Operaciones registradas en los Cierres, agrupadas por turno "
        "(Mañana / Tarde), en el rango de fechas filtrado."
    )

    if _cierres_ops.empty or _cierres_ops["num_operaciones"].sum() == 0:
        st.caption("No hay operaciones registradas en el rango seleccionado.")
    else:
        orden_turnos = sorted(_cierres_ops["turno"].dropna().unique())
        ops_turno = (
            _cierres_ops.groupby("turno")["num_operaciones"]
            .sum()
            .reindex(orden_turnos)
            .fillna(0)
            .reset_index()
        )

        # KPIs grandes: promedio TOTAL DIARIO de operaciones por turno --
        # para cada dia se suma el total de operaciones de Mañana (todos
        # los locales seleccionados juntos) y el de Tarde, y despues se
        # promedia esa suma diaria a lo largo del rango. Asi "Promedio
        # diario" responde "en un dia cualquiera, cuanto se mueve en
        # Mañana vs en Tarde", no "cuanto mueve un local en un turno".
        ops_dia_turno = (
            _cierres_ops.groupby(["fecha", "turno"])["num_operaciones"].sum().reset_index()
        )
        prom_diario_manana = ops_dia_turno.loc[
            ops_dia_turno["turno"] == "Mañana", "num_operaciones"
        ].mean()
        prom_diario_tarde = ops_dia_turno.loc[
            ops_dia_turno["turno"] == "Tarde", "num_operaciones"
        ].mean()
        suma_promedios = (prom_diario_manana or 0) + (prom_diario_tarde or 0)
        pct_manana = prom_diario_manana / suma_promedios * 100 if suma_promedios else 0
        pct_tarde = prom_diario_tarde / suma_promedios * 100 if suma_promedios else 0

        col_km, col_kt = st.columns(2)
        col_km.metric(
            "Promedio diario — Mañana",
            f"{prom_diario_manana:,.0f}" if pd.notna(prom_diario_manana) else "—",
            f"{pct_manana:.0f}% del total diario" if suma_promedios else None,
        )
        col_kt.metric(
            "Promedio diario — Tarde",
            f"{prom_diario_tarde:,.0f}" if pd.notna(prom_diario_tarde) else "—",
            f"{pct_tarde:.0f}% del total diario" if suma_promedios else None,
        )

        fig_ops_turno = px.bar(
            ops_turno,
            x="turno",
            y="num_operaciones",
            labels={"turno": "Turno", "num_operaciones": "N° de operaciones"},
        )
        st.plotly_chart(fig_ops_turno, width="stretch")

        total_ops_turnos = ops_turno["num_operaciones"].sum()
        if total_ops_turnos:
            for _, fila_t in ops_turno.iterrows():
                pct = fila_t["num_operaciones"] / total_ops_turnos * 100
                st.caption(
                    f"**{fila_t['turno']}**: {int(fila_t['num_operaciones']):,} "
                    f"operaciones ({pct:.0f}% del total)."
                )

        with st.expander("Ver turno por local"):
            ops_turno_local = (
                _cierres_ops.groupby(["turno", "local"])["num_operaciones"].sum().reset_index()
            )
            fig_ops_turno_local = px.bar(
                ops_turno_local,
                x="turno",
                y="num_operaciones",
                color="local",
                barmode="group",
                labels={"turno": "Turno", "num_operaciones": "N° de operaciones", "local": "Local"},
            )
            st.plotly_chart(fig_ops_turno_local, width="stretch")

    st.subheader("📅 Operaciones por día")
    st.caption(
        "Número de operaciones registradas en los Cierres, día a día (suma de "
        "todos los locales seleccionados)."
    )

    if _cierres_ops.empty or _cierres_ops["num_operaciones"].sum() == 0:
        st.caption("No hay operaciones registradas en el rango seleccionado.")
    else:
        ops_dia = (
            _cierres_ops.groupby("fecha")["num_operaciones"].sum().rename_axis("fecha").reset_index()
        ).sort_values("fecha")
        fig_ops_dia = px.bar(
            ops_dia,
            x="fecha",
            y="num_operaciones",
            labels={"fecha": "Fecha", "num_operaciones": "N° de operaciones"},
        )
        fig_ops_dia.update_traces(hovertemplate="%{x}<br>%{y:,.0f} operaciones<extra></extra>")
        st.plotly_chart(fig_ops_dia, width="stretch")

        prom_dia = ops_dia["num_operaciones"].mean()
        mejor = ops_dia.loc[ops_dia["num_operaciones"].idxmax()]
        st.caption(
            f"Promedio: **{prom_dia:,.0f}** operaciones/día. "
            f"Día más alto: **{mejor['fecha']}** con **{int(mejor['num_operaciones']):,}**."
        )

        with st.expander("Ver por local"):
            ops_dia_local = (
                _cierres_ops.groupby(["fecha", "local"])["num_operaciones"].sum().reset_index()
            ).sort_values("fecha")
            fig_ops_local = px.bar(
                ops_dia_local,
                x="fecha",
                y="num_operaciones",
                color="local",
                barmode="group",
                labels={"fecha": "Fecha", "num_operaciones": "N° de operaciones", "local": "Local"},
            )
            st.plotly_chart(fig_ops_local, width="stretch")

    st.subheader("👥 Operaciones por persona")
    st.caption(
        "Operaciones atribuidas a quien registró el Cierre. En el rango de fechas "
        "filtrado."
    )

    if _cierres_ops.empty or _cierres_ops["num_operaciones"].sum() == 0:
        st.caption("No hay operaciones registradas en el rango seleccionado.")
    else:
        ops_persona = (
            _cierres_ops[_cierres_ops["nombre"].astype(str).str.strip() != ""]
            .groupby("nombre")["num_operaciones"]
            .agg(operaciones="sum", cierres="count")
            .reset_index()
            .sort_values("operaciones", ascending=False)
        )
        ops_persona["prom_por_cierre"] = (
            (ops_persona["operaciones"] / ops_persona["cierres"].replace(0, pd.NA))
            .fillna(0)
            .round()
            .astype(int)
        )
        st.dataframe(
            sh.arrow_safe(
                ops_persona.rename(
                    columns={
                        "nombre": "Persona",
                        "operaciones": "Operaciones",
                        "cierres": "Cierres",
                        "prom_por_cierre": "Prom. por cierre",
                    }
                )
            ),
            width="stretch",
            hide_index=True,
        )
        fig_ops_persona = px.bar(
            ops_persona,
            x="nombre",
            y="operaciones",
            labels={"nombre": "Persona", "operaciones": "N° de operaciones"},
        )
        st.plotly_chart(fig_ops_persona, width="stretch")

    st.subheader("📈 Movimientos por dia de la semana")

    dias_es = {
        "Monday": "Lunes",
        "Tuesday": "Martes",
        "Wednesday": "Miercoles",
        "Thursday": "Jueves",
        "Friday": "Viernes",
        "Saturday": "Sabado",
        "Sunday": "Domingo",
    }
    orden_dias = ["Lunes", "Martes", "Miercoles", "Jueves", "Viernes", "Sabado", "Domingo"]

    cierres_filtrados = df_filtrado[df_filtrado["tipo"] == "Cierre"].copy()
    if not cierres_filtrados.empty:
        cierres_filtrados["dia_semana"] = pd.to_datetime(cierres_filtrados["fecha"]).dt.day_name().map(dias_es)
        resumen_dias = (
            cierres_filtrados.groupby("dia_semana")["num_operaciones"]
            .sum()
            .reindex(orden_dias)
            .fillna(0)
            .reset_index()
        )
        fig_dias = px.bar(
            resumen_dias,
            x="dia_semana",
            y="num_operaciones",
            labels={"dia_semana": "Dia", "num_operaciones": "N° de operaciones"},
        )
        st.plotly_chart(fig_dias, width="stretch")
    else:
        st.caption("No hay cierres en el rango seleccionado para graficar.")

    st.subheader("📉 Evolucion del fondo total (efectivo + tarjeta) por local")
    st.caption(
        "Se grafica el TOTAL, no solo el efectivo, porque el fondo rota entre "
        "efectivo y tarjeta segun las operaciones del dia."
    )
    if not cierres_filtrados.empty:
        fig_evol = px.line(
            cierres_filtrados.sort_values("fecha"),
            x="fecha",
            y="total",
            color="local",
            markers=True,
            labels={"fecha": "Fecha", "total": "Fondo total al cierre (S/)"},
        )
        st.plotly_chart(fig_evol, width="stretch")

with tab_resumen:
    # -------------------------------------------------------------
    # Fondo CONSOLIDADO por dia: la sumatoria de todos los locales y como
    # va variando dia a dia. Para cada dia se toma el ULTIMO Cierre de cada
    # local ese dia; si un local no cerro ese dia, se arrastra su ultimo
    # cierre anterior (ffill). Asi la linea es el "cuanto dinero hay en
    # total" al cierre de cada dia, no un promedio ni una suma de flujos.
    # -------------------------------------------------------------
    st.subheader("📊 Fondo consolidado (todos los locales) por día")
    st.caption(
        "Suma del fondo total (efectivo + tarjeta) del último Cierre de cada "
        "local seleccionado, día a día. Si un local no cerró un día, se arrastra "
        "su cierre anterior."
    )

    cierres_sel = df[
        (df["tipo"] == "Cierre") & (df["local"].isin(locales_sel))
    ].sort_values("timestamp")

    if cierres_sel.empty:
        st.caption("Todavía no hay cierres para consolidar.")
    else:
        ultimo_del_dia = cierres_sel.groupby(["local", "fecha"], sort=False).tail(1)
        pivote = ultimo_del_dia.pivot(index="fecha", columns="local", values="total").sort_index()
        # Rango de días: del primer cierre hasta el final del filtro de fechas.
        dias = pd.date_range(pivote.index.min(), max(pivote.index.max(), hasta)).date
        pivote = pivote.reindex(dias).ffill()
        serie = pivote.sum(axis=1).rename_axis("fecha").reset_index(name="fondo_total")
        serie = serie[(serie["fecha"] >= desde) & (serie["fecha"] <= hasta)]
        if serie.empty:
            st.caption("No hay días con datos en el rango seleccionado.")
        else:
            fig_consol = px.area(
                serie,
                x="fecha",
                y="fondo_total",
                labels={"fecha": "Fecha", "fondo_total": "Fondo consolidado (S/)"},
            )
            fig_consol.update_traces(hovertemplate="%{x}<br>S/ %{y:,.2f}<extra></extra>")
            st.plotly_chart(fig_consol, width="stretch")
            ultimo_valor = serie.iloc[-1]["fondo_total"]
            primer_valor = serie.iloc[0]["fondo_total"]
            st.caption(
                f"En el rango: de S/ {primer_valor:,.2f} a S/ {ultimo_valor:,.2f} "
                f"(variación S/ {ultimo_valor - primer_valor:+,.2f})."
            )

with tab_metas:
    # -------------------------------------------------------------
    # Metas de operaciones por turno: aca se PROYECTA y se DEFINE la meta de
    # cada local y turno (ZolA Mañana, ZolB Mañana, ZolA Tarde...). Parte de lo
    # que dice la estadistica, pero la meta final la decides tu (puede ser mas
    # ambiciosa). Lo que guardes va a la hoja Config y el personal lo ve.
    # -------------------------------------------------------------
    st.subheader("🎯 Metas de operaciones por turno")
    st.caption(
        "Define la meta de cada local y turno. Puedes partir del **sugerido estadístico** (botón) y "
        "subirlo con la ambición que quieras, o escribir tu meta a mano en cada fila. Abajo ves qué "
        "significa para el volumen y la comisión (con la tarifa actual). Usa el rango de fechas de la izquierda (2 o 3 meses "
        "da una estadística más confiable)."
    )
    if ops_turnos.empty:
        st.caption("Todavía no hay turnos cerrados con operaciones en el rango seleccionado.")
    else:
        mc1, mc2 = st.columns(2)
        base_meta = mc1.selectbox(
            "Sugerido estadístico",
            ["Mediana", "Promedio", "Cuartil bajo", "Cuartil alto"],
            help="Cuartil bajo: lo superan 3 de cada 4 turnos. Mediana: la mitad. Cuartil alto: 1 de cada 4.",
            key="meta_base",
        )
        ambicion = mc2.number_input(
            "Ambición sobre el sugerido (%)", min_value=-50, max_value=300, value=0, step=5, key="meta_ambicion",
            help="0% = el sugerido tal cual. 20% = una meta 20% más alta que el sugerido.",
        )

        if "meta_modo" not in st.session_state:
            st.session_state["meta_modo"] = "guardada"
            st.session_state["meta_version"] = 0
        bb1, bb2 = st.columns(2)
        if bb1.button("📊 Usar el sugerido estadístico (con la ambición)", key="meta_btn_sugerido"):
            st.session_state["meta_modo"] = "sugerido"
            st.session_state["meta_version"] += 1
        if bb2.button("↩️ Volver a las metas guardadas", key="meta_btn_guardada"):
            st.session_state["meta_modo"] = "guardada"
            st.session_state["meta_version"] += 1

        def _stat(x):
            return {
                "Mediana": x.median(), "Promedio": x.mean(),
                "Cuartil bajo": x.quantile(0.25), "Cuartil alto": x.quantile(0.75),
            }[base_meta]

        hist = (
            ops_turnos.groupby(["turno", "local"])["operaciones"]
            .agg(Turnos="size", Promedio="mean", Mediana="median", Maximo="max", sugerido=_stat)
            .reset_index()
            .sort_values(["turno", "local"])
        )
        hist["Sugerido"] = (hist["sugerido"] * (1 + ambicion / 100)).round().astype(int)
        _guard = {}
        for _, _c in config_df.iterrows():
            _guard[(_c["local"], "Mañana")] = int(_c["meta_ops_manana"])
            _guard[(_c["local"], "Tarde")] = int(_c["meta_ops_tarde"])
        hist["Meta guardada"] = [_guard.get((l, t), 0) for l, t in zip(hist["local"], hist["turno"])]
        if st.session_state["meta_modo"] == "sugerido":
            hist["Mi meta"] = hist["Sugerido"]
        else:
            hist["Mi meta"] = hist["Meta guardada"].where(hist["Meta guardada"] > 0, hist["Sugerido"])
        hist["Activa"] = hist["Meta guardada"] > 0
        tabla_meta = hist.rename(columns={"turno": "Turno", "local": "Local", "Maximo": "Máximo"})[
            ["Turno", "Local", "Turnos", "Promedio", "Mediana", "Máximo", "Sugerido", "Meta guardada",
             "Activa", "Mi meta"]
        ].copy()
        for c in ["Promedio", "Mediana", "Máximo"]:
            tabla_meta[c] = tabla_meta[c].round(0)
        editada = st.data_editor(
            tabla_meta,
            hide_index=True,
            width="stretch",
            disabled=["Turno", "Local", "Turnos", "Promedio", "Mediana", "Máximo", "Sugerido", "Meta guardada"],
            column_config={
                "Activa": st.column_config.CheckboxColumn(
                    help="Marca los locales y turnos donde la meta YA se muestra al personal (piloto). "
                    "Sin marcar = sin meta: no se ve en Registro ni en Historial."
                ),
                "Mi meta": st.column_config.NumberColumn(min_value=0, step=1, format="%d"),
                "Promedio": st.column_config.NumberColumn(format="%.0f"),
                "Mediana": st.column_config.NumberColumn(format="%.0f"),
                "Máximo": st.column_config.NumberColumn(format="%.0f"),
            },
            key=f"metas_editor_{st.session_state['meta_version']}_{base_meta}_{ambicion}",
        )

        # ---- Proyeccion: que significa la meta (llevado a 30 dias)
        _dias_meta = max(int(ops_turnos["fecha"].nunique()), 1)
        proy = editada.copy()
        proy["Mi meta"] = proy["Mi meta"].where(proy["Activa"], proy["Promedio"])
        proy["tarifa"] = proy["Local"].map(tarifa_local).fillna(0)
        proy["turnos_mes"] = proy["Turnos"] / _dias_meta * 30
        proy["ops_hoy"] = proy["Promedio"] * proy["turnos_mes"]
        proy["ops_meta"] = proy["Mi meta"] * proy["turnos_mes"]
        proy["com_hoy"] = proy["ops_hoy"] * proy["tarifa"]
        proy["com_meta"] = proy["ops_meta"] * proy["tarifa"]
        proy["brecha"] = proy["Mi meta"] - proy["Promedio"]

        # % de turnos que hoy ya llegarian a la meta definida
        _meta_por_fila = {
            (r["Turno"], r["Local"]): (r["Mi meta"] if r["Activa"] else 0) for _, r in editada.iterrows()
        }
        ops_turnos["_meta_prop"] = [_meta_por_fila.get((t, l), 0) for t, l in zip(ops_turnos["turno"], ops_turnos["local"])]
        _ya = (ops_turnos["operaciones"] >= ops_turnos["_meta_prop"]).groupby(
            [ops_turnos["turno"], ops_turnos["local"]]
        ).mean() * 100
        proy["llegan_hoy"] = [_ya.get((t, l), 0) for t, l in zip(proy["Turno"], proy["Local"])]

        tot_hoy, tot_meta = proy["com_hoy"].sum(), proy["com_meta"].sum()
        st.markdown("**Qué significa esta meta (por mes de 30 días)**")
        p1, p2 = st.columns(2)
        p1.metric(
            "Operaciones al mes",
            f"{proy['ops_meta'].sum():,.0f}",
            f"{proy['ops_meta'].sum() - proy['ops_hoy'].sum():+,.0f} vs hoy ({proy['ops_hoy'].sum():,.0f})",
        )
        p2.metric(
            "Comisión con la meta (tarifa actual)",
            f"S/ {tot_meta:,.0f}",
            f"{tot_meta - tot_hoy:+,.0f} vs hoy (S/ {tot_hoy:,.0f})",
        )

        vista_proy = proy.rename(
            columns={"ops_hoy": "Ops/mes hoy", "ops_meta": "Ops/mes con meta", "brecha": "Brecha por turno",
                     "llegan_hoy": "% turnos que hoy llegan", "com_hoy": "Comisión hoy (S/ mes)",
                     "com_meta": "Con meta (S/ mes)"}
        )[["Turno", "Local", "Mi meta", "Promedio", "Brecha por turno", "% turnos que hoy llegan",
           "Ops/mes hoy", "Ops/mes con meta", "Comisión hoy (S/ mes)", "Con meta (S/ mes)"]]
        st.dataframe(
            sh.arrow_safe(vista_proy),
            width="stretch",
            hide_index=True,
            column_config={
                c: st.column_config.NumberColumn(format="%.0f")
                for c in vista_proy.columns if c not in ("Turno", "Local")
            },
        )
        st.markdown("**Transacciones por día con la meta (escalón de pago de servicios)**")
        _tipo_loc = config_df.set_index("local")["tipo_agente"].to_dict()
        diario = (
            proy.groupby("Local")
            .agg(Meta_dia=("Mi meta", "sum"), Hoy_dia=("Promedio", "sum"))
            .reset_index()
        )
        diario["Tipo"] = diario["Local"].map(_tipo_loc)

        def _escalon_servicios(tr, tipo):
            if tipo != "superagente":
                return "tarifa fija (agente normal)"
            if tr < 75:
                return "0.50 (menos de 75)"
            if tr <= 110:
                return "0.75 (75 a 110)"
            return "1.00 (más de 110)"

        diario["Escalón hoy"] = [_escalon_servicios(t, k) for t, k in zip(diario["Hoy_dia"], diario["Tipo"])]
        diario["Escalón con la meta"] = [_escalon_servicios(t, k) for t, k in zip(diario["Meta_dia"], diario["Tipo"])]
        st.dataframe(
            sh.arrow_safe(
                diario.rename(columns={"Meta_dia": "TR/día con la meta", "Hoy_dia": "TR/día hoy"})[
                    ["Local", "Tipo", "TR/día hoy", "TR/día con la meta", "Escalón hoy", "Escalón con la meta"]
                ]
            ),
            width="stretch",
            hide_index=True,
            column_config={
                "TR/día hoy": st.column_config.NumberColumn(format="%.0f"),
                "TR/día con la meta": st.column_config.NumberColumn(format="%.0f"),
            },
        )
        st.caption(
            "TR/día = meta de Mañana + meta de Tarde del local. En superagentes, el pago de servicios sube "
            "con las transacciones por día (0.50, 0.75 y 1.00 por operación): una meta que cruce el 110 "
            "duplica ese ítem. Los locales normales pagan tarifa fija."
        )

        fig_meta = px.bar(
            proy.assign(Etiqueta=proy["Local"] + " · " + proy["Turno"])
            .melt(id_vars="Etiqueta", value_vars=["Promedio", "Mi meta"], var_name="Serie", value_name="Operaciones"),
            x="Etiqueta", y="Operaciones", color="Serie", barmode="group",
            labels={"Etiqueta": ""},
        )
        st.plotly_chart(fig_meta, width="stretch")
        _activas = proy[proy["Activa"]]
        _mas_dificil = (_activas if not _activas.empty else proy).sort_values("llegan_hoy").iloc[0]
        st.caption(
            f"La meta más exigente respecto a hoy es **{_mas_dificil['Local']} · {_mas_dificil['Turno']}**: "
            f"hoy solo {_mas_dificil['llegan_hoy']:.0f}% de sus turnos la alcanza. Una meta ambiciosa suele "
            "ser alcanzable por entre 30% y 60% de los turnos actuales; mucho menos que eso, conviene "
            "acompañarla de un plan para llegar."
        )

        if st.button("💾 Guardar estas metas", key="meta_guardar", type="primary"):
            try:
                sh.guardar_metas(
                    {
                        (r["Local"], r["Turno"]): int(r["Mi meta"]) if r["Activa"] else 0
                        for _, r in editada.iterrows()
                    }
                )
                st.session_state["meta_modo"] = "guardada"
                st.success(
                    "Metas guardadas en la hoja Config. El personal las ve en Registro e Historial "
                    "solo en los locales y turnos marcados como «Activa»."
                )
            except (ValueError, RuntimeError) as error:
                st.error(f"No se guardaron las metas: {error}")


with tab_resumen:
    # Cumplimiento de metas de operaciones por local y turno (rango del filtro).
    # Se dibuja aca porque ops_turnos se calcula mas arriba, en Operaciones.
    st.subheader("🎯 Cumplimiento de metas de operaciones")
    if ops_turnos.empty or "meta" not in ops_turnos.columns or (ops_turnos["meta"] <= 0).all():
        st.caption("Todavía no hay metas definidas: créalas en la pestaña **🎯 Metas**.")
    else:
        _cm = ops_turnos[ops_turnos["meta"] > 0].assign(
            cumple=lambda d: d["operaciones"] >= d["meta"]
        )
        _res = (
            _cm.groupby(["turno", "local"])
            .agg(Meta=("meta", "first"), Promedio=("operaciones", "mean"),
                 Turnos=("cumple", "size"), Cumplen=("cumple", "sum"))
            .reset_index()
            .sort_values(["turno", "local"])
        )
        _res["% que cumple"] = _res["Cumplen"] / _res["Turnos"] * 100
        _bajo = _res[_res["% que cumple"] < 50]
        if not _bajo.empty:
            st.warning(
                "Por debajo del 50% de cumplimiento: "
                + ", ".join(
                    f"{l} · {t} ({p:.0f}%)"
                    for l, t, p in zip(_bajo["local"], _bajo["turno"], _bajo["% que cumple"])
                )
            )
        st.dataframe(
            sh.arrow_safe(_res.rename(columns={"turno": "Turno", "local": "Local"})),
            width="stretch",
            hide_index=True,
            column_config={
                "Promedio": st.column_config.NumberColumn(format="%.0f"),
                "% que cumple": st.column_config.NumberColumn(format="%.0f%%"),
            },
        )


with tab_cuadre:
    # Lugar RESERVADO para la linea de tiempo: va primero en la pestaña, pero
    # se llena mas abajo, cuando cortes/saltos/estados ya estan calculados.
    bloque_linea = st.container()

    # -------------------------------------------------------------
    # Continuidad: CUALQUIER salto Cierre -> Apertura siguiente, por
    # local, en orden cronologico -- sea dentro del mismo turno (corte
    # parcial), entre Mañana y Tarde del mismo día, o entre un día y el
    # siguiente. El fondo debería quedar guardado de un salto a otro; si
    # no, alguien movió la caja entre medio (o hubo un error).
    #
    # Antes esto solo miraba el cruce entre días; "Cuadre por turno" (mas
    # abajo) ya revisa cada corte contra su propia Apertura, pero a
    # proposito deja pasar SIN avisar lo que cambia ENTRE cortes -- este
    # es justo el control que faltaba para ese hueco.
    # -------------------------------------------------------------

    def _semaforo_continuidad(diferencia: float) -> str:
        # Binario, sin estado intermedio: entre un salto y el siguiente no
        # hay operaciones que muevan el fondo por si solas, asi que
        # cualquier diferencia mayor a redondeos normales (S/1) ya se
        # marca como sospechosa.
        dif_abs = abs(diferencia)
        if dif_abs <= 1.0:
            return "✅ Coincide"
        return "🔴 Diferencia"


    # Retiros/ingresos que la administración ya autorizó (ver más abajo, se
    # registran desde esta misma sección). Se restan de la diferencia antes
    # de poner el semáforo -- así un retiro tuyo no sale como faltante.
    # Dos esquemas conviven (ver sheets_utils.COLUMNAS_AJUSTES):
    # - Nuevo (salto_id_cierre != ""): apunta a UN salto especifico.
    # - Viejo (turno=="" y salto_id_cierre==""): ajustes guardados antes
    #   de que existiera esta sección ampliada, por local+fecha -- solo
    #   pueden explicar saltos "Entre días" (lo unico que existia antes).
    ajustes_df = sh.get_ajustes_df()
    if ajustes_df.empty:
        ajustes_continuidad = ajustes_df
        ajuste_por_salto = {}
        ajuste_viejo_por_local_fecha = {}
    else:
        ajustes_continuidad = ajustes_df[ajustes_df["salto_id_cierre"] != ""]
        ajuste_por_salto = ajustes_continuidad.groupby("salto_id_cierre")["monto"].sum().to_dict()
        ajustes_viejo_estilo = ajustes_df[
            (ajustes_df["turno"] == "") & (ajustes_df["salto_id_cierre"] == "")
        ]
        ajuste_viejo_por_local_fecha = (
            ajustes_viejo_estilo.groupby(["local", "fecha"])["monto"].sum().to_dict()
        )

    registros_sel = df[df["local"].isin(locales_sel)]
    saltos = sh.calcular_saltos_cache(registros_sel)

    filas_continuidad = []
    for _, s in saltos.iterrows():
        ajuste_nuevo = float(ajuste_por_salto.get(s["id_cierre"], 0.0))
        ajuste_viejo = 0.0
        if s["tipo_salto"] == "Entre días":
            ajuste_viejo = float(
                ajuste_viejo_por_local_fecha.get((s["local"], s["fecha_cierre"]), 0.0)
            )
        ajuste_total = ajuste_nuevo + ajuste_viejo
        diferencia = s["diferencia"]
        if pd.isna(diferencia):
            continue
        restante = diferencia - ajuste_total
        if ajuste_total != 0 and abs(restante) <= 1.0:
            estado = "🔷 Autorizado"
        else:
            estado = _semaforo_continuidad(restante)
        filas_continuidad.append(
            {
                "_fecha_cierre": s["fecha_cierre"],
                "_id_cierre": s["id_cierre"],
                "_id_apertura": s["id_apertura"],
                "_local": s["local"],
                "_ajuste_total": ajuste_total,
                "_restante": restante,
                "Local": s["local"],
                "Tipo": s["tipo_salto"],
                "Cierre": f"{s['fecha_cierre']} {s['turno_cierre']} {s['hora_cierre']} — {s['nombre_cierre']}",
                "Apertura": f"{s['fecha_apertura']} {s['turno_apertura']} {s['hora_apertura']} — {s['nombre_apertura']}",
                "Cierre (S/)": round(s["cierre"], 2) if pd.notna(s["cierre"]) else None,
                "Apertura (S/)": round(s["apertura"], 2) if pd.notna(s["apertura"]) else None,
                "Diferencia (S/)": f"{diferencia:+,.2f}",
                "Ajuste autorizado (S/)": f"{ajuste_total:+,.2f}" if ajuste_total else "",
                "Restante (S/)": f"{restante:+,.2f}",
                "Estado": estado,
            }
        )

    cont_df = pd.DataFrame(filas_continuidad)
    if not cont_df.empty:
        cont_df = cont_df[
            (cont_df["_fecha_cierre"] >= desde) & (cont_df["_fecha_cierre"] <= hasta)
        ].sort_values("_fecha_cierre", ascending=False)


    def _form_ajuste_salto(fila):
        """Ajustes ya registrados de una entrega (salto Cierre -> Apertura) y, si todavia
        falta explicar algo, el formulario para autorizar un retiro/ingreso. `fila` es una
        fila de cont_df. Se muestra en el detalle de la Linea de tiempo."""
        # Ajustes ya registrados para este salto especifico, si hay
        # (nuevo esquema por id_cierre, mas el viejo por local+fecha
        # si este salto es "Entre días").
        clave_ajuste = f"salto|{fila['_id_cierre']}"
        _candidatos = list(nombres_por_local.get(fila["_local"], []))
        _quien_abrio = (
            str(_registros_por_id.loc[fila["_id_apertura"], "nombre"])
            if fila["_id_apertura"] in _registros_por_id.index
            else ""
        )
        if _quien_abrio in _candidatos:
            _candidatos.remove(_quien_abrio)
            _candidatos.insert(0, _quien_abrio)
        previos = pd.DataFrame()
        if not ajustes_continuidad.empty:
            previos = ajustes_continuidad[
                ajustes_continuidad["salto_id_cierre"] == fila["_id_cierre"]
            ]
        if fila["Tipo"] == "Entre días" and not ajustes_df.empty:
            previos_viejo = ajustes_df[
                (ajustes_df["turno"] == "")
                & (ajustes_df["salto_id_cierre"] == "")
                & (ajustes_df["local"] == fila["_local"])
                & (ajustes_df["fecha"] == fila["_fecha_cierre"])
            ]
            previos = pd.concat([previos, previos_viejo]) if not previos.empty else previos_viejo
        if not previos.empty:
            st.markdown("**Ajustes ya registrados para este salto:**")
            for _, aj in previos.iterrows():
                _repuso_txt = f" · repuso: {aj['repuso']}" if aj.get("repuso") else ""
                st.caption(
                    f"S/ {aj['monto']:+,.2f} — {aj['motivo']} "
                    f"(autorizó: {aj['autorizado_por'] or '—'}){_repuso_txt}"
                )
                # Permite marcar/corregir quien repuso en un ajuste YA
                # guardado (p. ej. uno hecho antes de que existiera el
                # campo, o con la persona equivocada).
                if aj["monto"] > 0 and aj.get("id"):
                    _opc = ["— Nadie —"] + _candidatos
                    if aj.get("repuso") and aj["repuso"] not in _opc:
                        _opc.append(aj["repuso"])
                    _c1, _c2 = st.columns([3, 1])
                    _nuevo = _c1.selectbox(
                        "Repuso (quién puso la plata)",
                        _opc,
                        index=_opc.index(aj["repuso"]) if aj.get("repuso") in _opc else 0,
                        key=f"repuso_prev_{aj['id']}",
                    )
                    _c2.write("")
                    if _c2.button("Guardar repuso", key=f"repuso_prev_btn_{aj['id']}"):
                        sh.actualizar_repuso_ajuste(
                            aj["id"], "" if _nuevo == "— Nadie —" else _nuevo
                        )
                        st.success("Listo.")
                        st.rerun()

        # Si ya quedó "Autorizado" (el/los ajuste(s) ya registrados
        # explican toda la diferencia), no tiene sentido seguir
        # mostrando el formulario para registrar OTRO ajuste -- ya
        # está resuelto. Solo se ofrece el formulario mientras
        # falte explicar algo (🔴).
        if fila["Estado"] != "🔷 Autorizado":
            st.markdown("**Registrar retiro/ingreso autorizado por administración**")
            st.caption(
                "Esto queda guardado con motivo y quién lo autorizó, y se resta de la "
                "diferencia de este salto específico en adelante."
            )
            col_monto, col_quien, col_repuso = st.columns(3)
            monto_ajuste = col_monto.number_input(
                "Monto (negativo = retiro, positivo = ingreso)",
                value=round(fila["_restante"], 2),
                step=10.0,
                key=f"ajuste_monto_{clave_ajuste}",
            )
            autorizo = col_quien.text_input(
                "Quién autoriza", key=f"ajuste_quien_{clave_ajuste}"
            )
            repuso_sel = col_repuso.selectbox(
                "Repuso (quién puso la plata)",
                ["— Nadie —"] + _candidatos,
                key=f"ajuste_repuso_{clave_ajuste}",
                help="Opcional. Si alguien puso plata de su bolsillo para cubrir la diferencia, "
                "queda a su favor en la Liquidación.",
            )
            motivo_ajuste = st.text_area(
                "Motivo", key=f"ajuste_motivo_{clave_ajuste}",
                placeholder="Ej: retiro de efectivo para depósito en banco",
            )
            if st.button("✅ Registrar ajuste", key=f"ajuste_btn_{clave_ajuste}"):
                if not motivo_ajuste.strip() or not autorizo.strip():
                    st.error("Completa quién autoriza y el motivo antes de guardar.")
                elif repuso_sel != "— Nadie —" and monto_ajuste <= 0:
                    st.error("«Repuso» solo aplica a un ingreso: el monto debe ser positivo.")
                else:
                    ahora_aj = sh.ahora_local()
                    sh.guardar_ajuste(
                        {
                            "id": sh.nuevo_id(),
                            "timestamp": ahora_aj.replace(tzinfo=None).isoformat(timespec="seconds"),
                            "local": fila["_local"],
                            "fecha": fila["_fecha_cierre"].isoformat(),
                            "monto": monto_ajuste,
                            "motivo": motivo_ajuste.strip(),
                            "autorizado_por": autorizo.strip(),
                            "turno": "",
                            "salto_id_cierre": fila["_id_cierre"],
                            "repuso": "" if repuso_sel == "— Nadie —" else repuso_sel,
                        }
                    )
                    st.success("Ajuste guardado.")
                    st.rerun()

    # -------------------------------------------------------------
    # Cuadre por turno (cortes Apertura -> Cierre)
    #
    # Un turno puede tener VARIOS cortes (cierres parciales: se cierra, se
    # retira/ingresa efectivo a proposito, se vuelve a abrir). Cada corte se
    # mide contra su propia Apertura, asi que lo que se mueve a proposito
    # entre cortes no ensucia el calculo. Ver cuadre.py.
    # -------------------------------------------------------------

    INDICE_TURNO = ["local", "fecha", "turno"]
    cortes = sh.calcular_cortes_cache(df_filtrado, INDICE_TURNO)
    resumen = sh.resumen_turnos(cortes, INDICE_TURNO)
    resumen = resumen.sort_values(["fecha", "local", "turno"], ascending=[False, True, True])

    # Ajustes de UN turno especifico (turno != "", a diferencia de los que
    # usa Continuidad -- turno == "" con salto_id_cierre) ya autorizados
    # por administración: se restan de la diferencia de ESE turno antes
    # del semáforo. Si explican todo -> "🔷 Autorizado"; los estados de
    # secuencia (⚠️) no se tocan, esos son problemas estructurales, no de
    # monto.
    if ajustes_df.empty:
        ajustes_turno = ajustes_df
        ajuste_turno_por_clave = {}
    else:
        ajustes_turno = ajustes_df[ajustes_df["turno"] != ""]
        ajuste_turno_por_clave = (
            ajustes_turno.groupby(["local", "fecha", "turno"])["monto"].sum().to_dict()
        )


    def _con_ajuste_turno(fila):
        ajuste_total = float(
            ajuste_turno_por_clave.get((fila["local"], fila["fecha"], fila["turno"]), 0.0)
        )
        diferencia = fila["diferencia"]
        if ajuste_total == 0 or pd.isna(diferencia):
            return pd.Series(
                {"estado": fila["estado"], "_ajuste_total": ajuste_total,
                 "_restante": diferencia, "_explicado": False}
            )
        restante = diferencia - ajuste_total
        explicado = abs(restante) <= sh.UMBRAL_VERDE
        if str(fila["estado"]).startswith("⚠️ Revisar secuencia"):
            # El problema de secuencia (corte abierto / Cierre suelto) sigue
            # ahi y se sigue mostrando, pero el MONTO si puede quedar
            # autorizado (_explicado) para que no se le cargue a nadie.
            nuevo_estado = fila["estado"]
        elif explicado:
            nuevo_estado = "🔷 Autorizado"
        else:
            nuevo_estado = "🔴 Diferencia"
        return pd.Series(
            {"estado": nuevo_estado, "_ajuste_total": ajuste_total,
             "_restante": restante, "_explicado": explicado}
        )


    if resumen.empty:
        # Sin turnos (p. ej. ningun local o turno elegido en los filtros): apply() sobre una
        # tabla vacia no devuelve columnas y la linea siguiente fallaba con KeyError.
        _ajustado_turno = pd.DataFrame(
            {
                "estado": pd.Series(dtype=object),
                "_ajuste_total": pd.Series(dtype=float),
                "_restante": pd.Series(dtype=float),
                "_explicado": pd.Series(dtype=bool),
            },
            index=resumen.index,
        )
    else:
        _ajustado_turno = resumen.apply(_con_ajuste_turno, axis=1)
    resumen["estado"] = _ajustado_turno["estado"]
    resumen["_ajuste_total"] = _ajustado_turno["_ajuste_total"]
    resumen["_restante"] = _ajustado_turno["_restante"]
    resumen["_explicado"] = _ajustado_turno["_explicado"].astype(bool)

    # Turnos ya "🔷 Autorizado": se pisa el Estado de los cortes de ese
    # turno que YA estaban en "🔴 Diferencia" (en "cortes" mismo, asi que
    # se ve igual en "Ver corte por corte" y en el detalle por persona,
    # mas abajo). Un corte que ya estaba "✅ Cuadrado" por si solo NO se
    # toca -- el ajuste se calcula sobre la SUMA del turno, y si el turno
    # tiene varios cortes, marcar el que ya estaba bien como "Autorizado"
    # daria a entender que tenia algo que explicar cuando no era asi.
    # Tambien los de "⚠️ Cerró otro nombre" que tengan una diferencia real
    # (> S/1): ese aviso solo dice que cerro otra persona, pero la plata
    # que falta/sobra igual necesita (y ahora puede tener) su ajuste.
    _turnos_autorizados = set(
        resumen.loc[resumen["_explicado"], ["local", "fecha", "turno"]]
        .itertuples(index=False, name=None)
    )
    if _turnos_autorizados:
        cortes.loc[
            [
                (l, f, t) in _turnos_autorizados
                and (
                    est == "🔴 Diferencia"
                    or (est.startswith("⚠️ Cerró otro nombre") and abs(dif) > sh.UMBRAL_VERDE)
                )
                for l, f, t, est, dif in zip(
                    cortes["local"], cortes["fecha"], cortes["turno"],
                    cortes["estado"], cortes["diferencia"].fillna(0),
                )
            ],
            "estado",
        ] = "🔷 Autorizado"

    def _form_ajuste_turno(fila, permitir_nuevo=True):
        """Ajustes ya registrados de un turno y, si falta explicar algo, el formulario
        para autorizar un retiro/ingreso. `fila` es una fila de `resumen`."""
        clave_t = f"turno|{fila['local']}|{fila['fecha']}|{fila['turno']}"
        if not ajustes_turno.empty:
            previos_t = ajustes_turno[
                (ajustes_turno["local"] == fila["local"])
                & (ajustes_turno["fecha"] == fila["fecha"])
                & (ajustes_turno["turno"] == fila["turno"])
            ]
            if not previos_t.empty:
                st.markdown("**Ajustes ya registrados para este turno:**")
                for _, aj in previos_t.iterrows():
                    st.caption(
                        f"S/ {aj['monto']:+,.2f} — {aj['motivo']} "
                        f"(autorizó: {aj['autorizado_por'] or '—'})"
                    )
        if not permitir_nuevo:
            return
        col_m, col_q = st.columns(2)
        monto_t = col_m.number_input(
            "Monto (negativo = retiro, positivo = ingreso)",
            value=round(float(fila["_restante"]), 2),
            step=10.0,
            key=f"aj_t_monto_{clave_t}",
        )
        quien_t = col_q.text_input("Quién autoriza", key=f"aj_t_quien_{clave_t}")
        motivo_t = st.text_area(
            "Motivo",
            key=f"aj_t_motivo_{clave_t}",
            placeholder="Ej: retiro de efectivo a media tarde",
        )
        if st.button("✅ Registrar ajuste", key=f"aj_t_btn_{clave_t}"):
            if not motivo_t.strip() or not quien_t.strip():
                st.error("Completa quién autoriza y el motivo antes de guardar.")
            else:
                ahora_t = sh.ahora_local()
                sh.guardar_ajuste(
                    {
                        "id": sh.nuevo_id(),
                        "timestamp": ahora_t.replace(tzinfo=None).isoformat(timespec="seconds"),
                        "local": fila["local"],
                        "fecha": fila["fecha"].isoformat(),
                        "monto": monto_t,
                        "motivo": motivo_t.strip(),
                        "autorizado_por": quien_t.strip(),
                        "turno": fila["turno"],
                    }
                )
                st.success("Ajuste guardado.")
                st.rerun()


    # -------------------------------------------------------------
    # Linea de tiempo por sucursal (se dibuja ARRIBA, en bloque_linea):
    # cortes y entregas intercalados en orden cronologico. Solo lectura: la
    # autorizacion sigue en los formularios de Continuidad y Cuadre por turno.
    # -------------------------------------------------------------
    # Fragmento: los selectores de la Linea de tiempo (sucursal, tipo, solo con diferencia, fila a autorizar) vuelven a
    # dibujar solo este bloque, no toda la pagina. Guardar un ajuste hace st.rerun() (pagina completa) para refrescar estados.
    @st.fragment
    def _dibujar_linea_de_tiempo():
        st.subheader("🧭 Línea de tiempo por sucursal")
        st.caption(
            "Los cortes (lo que pasa dentro de un turno) y las entregas (el hueco entre un Cierre y la "
            "siguiente Apertura), del más reciente al más antiguo. El corte se le carga a quien abrió; la entrega, a "
            "quien cerró. Para autorizar una diferencia usa los formularios de más abajo."
        )
        _estado_por_salto = (
            dict(zip(cont_df["_id_cierre"], cont_df["Estado"])) if not cont_df.empty else {}
        )
        linea = sh.linea_de_tiempo(cortes, saltos, _estado_por_salto)
        if linea.empty:
            st.caption("No hay cortes ni entregas en el rango seleccionado.")
        else:
            tl1, tl2, tl3 = st.columns([2, 3, 2])
            local_tl = tl1.selectbox("Sucursal", sorted(linea["local"].unique()), key="tl_local")
            mostrar_tl = tl2.radio(
                "Mostrar", ["Todo", "Solo cortes", "Solo entregas"], horizontal=True, key="tl_mostrar"
            )
            solo_dif_tl = tl3.checkbox("Solo con diferencia", key="tl_solo_dif")

            vista_tl = linea[linea["local"] == local_tl]
            if mostrar_tl == "Solo cortes":
                vista_tl = vista_tl[vista_tl["tipo"] == "Corte"]
            elif mostrar_tl == "Solo entregas":
                vista_tl = vista_tl[vista_tl["tipo"] == "Entrega"]
            if solo_dif_tl:
                vista_tl = vista_tl[vista_tl["estado"].str.contains("Diferencia|Cerró otro", regex=True)]

            vista_tl = vista_tl.iloc[::-1]  # lo mas reciente primero
            _sin_aut = vista_tl[~vista_tl["estado"].str.contains("Autorizado")]
            _neto_c = float(_sin_aut.loc[_sin_aut["tipo"] == "Corte", "diferencia"].fillna(0).sum())
            _neto_e = float(_sin_aut.loc[_sin_aut["tipo"] == "Entrega", "diferencia"].fillna(0).sum())
            mt1, mt2 = st.columns(2)
            mt1.metric("Cortes: neto (a quien abrió)", f"S/ {_neto_c:+,.2f}")
            mt2.metric("Entregas: neto (a quien cerró)", f"S/ {_neto_e:+,.2f}")

            tabla_tl = pd.DataFrame(
                {
                    "Fecha": vista_tl["fecha"],
                    "Hora": vista_tl["hora"],
                    "Tipo": vista_tl["tipo"].map({"Corte": "💵 Corte", "Entrega": "🔁 Entrega"}),
                    "Turno": vista_tl["turno"],
                    "Detalle": vista_tl["detalle"],
                    "Persona": vista_tl["persona"],
                    "Fondo (S/)": [
                        f"{a:,.2f} → {b:,.2f}" if pd.notna(a) and pd.notna(b) else ""
                        for a, b in zip(vista_tl["fondo_ini"], vista_tl["fondo_fin"])
                    ],
                    "Diferencia (S/)": vista_tl["diferencia"],
                    "Estado": vista_tl["estado"],
                    "Decisión": [
                        _decisiones.get(("Corte", str(b)) if t == "Corte" else ("Entrega de caja", str(a)), "")
                        for t, a, b in zip(vista_tl["tipo"], vista_tl["id_a"], vista_tl["id_b"])
                    ],
                    "Observaciones": vista_tl["observaciones"],
                }
            )
            st.dataframe(
                sh.arrow_safe(tabla_tl),
                width="stretch",
                hide_index=True,
                column_config={"Diferencia (S/)": st.column_config.NumberColumn(format="%+.2f")},
            )

            con_dif_tl = vista_tl[
                vista_tl["estado"].str.contains("Diferencia|Cerró otro|Autorizado", regex=True)
            ]
            if not con_dif_tl.empty:
                etiquetas_tl = [
                    f"{r.fecha} {r.hora} · {r.tipo} · {r.persona} · {r.diferencia:+,.2f} · {r.estado}"
                    for r in con_dif_tl.itertuples()
                ]
                sel_tl = st.selectbox(
                    "Ver el detalle y autorizar una fila", ["—"] + etiquetas_tl, key="tl_detalle"
                )
                if sel_tl != "—":
                    fila_tl = con_dif_tl.iloc[etiquetas_tl.index(sel_tl)]
                    if fila_tl["observaciones"]:
                        st.caption(f"Observaciones: {fila_tl['observaciones']}")
                    if fila_tl["id_a"] in _registros_por_id.index and fila_tl["id_b"] in _registros_por_id.index:
                        if fila_tl["tipo"] == "Corte":
                            _comparar_par(_registros_por_id.loc[fila_tl["id_a"]], _registros_por_id.loc[fila_tl["id_b"]])
                        else:
                            _comparar_par(
                                _registros_por_id.loc[fila_tl["id_a"]],
                                _registros_por_id.loc[fila_tl["id_b"]],
                                "Cierre",
                                "Apertura siguiente",
                            )
                    if fila_tl["tipo"] == "Entrega":
                        _fila_cont = cont_df[cont_df["_id_cierre"] == fila_tl["id_a"]]
                        if not _fila_cont.empty:
                            _form_ajuste_salto(_fila_cont.iloc[0])
                    else:
                        _fila_turno = resumen[
                            (resumen["local"] == fila_tl["local"])
                            & (resumen["fecha"] == fila_tl["fecha"])
                            & (resumen["turno"] == fila_tl["turno"])
                        ]
                        if not _fila_turno.empty:
                            _ft = _fila_turno.iloc[0]
                            _falta = (
                                abs(float(_ft["_restante"] if pd.notna(_ft["_restante"]) else 0)) > sh.UMBRAL_VERDE
                                and _ft["estado"] not in ("✅ Cuadrado", "🔷 Autorizado")
                            )
                            st.markdown("**Ajustes de este turno**")
                            if not _falta and not _ft["_explicado"]:
                                st.caption("La suma del turno cuadra: no requiere ajuste.")
                            _form_ajuste_turno(_ft, permitir_nuevo=_falta)
            else:
                st.info(
                    "No hay diferencias para autorizar con estos filtros (sucursal, tipo, rango de fechas). Si buscas "
                    "una de otro mes, toca «⏮️ Ver el mes anterior completo» en la barra lateral o cambia el rango."
                )

    # -------------------------------------------------------------
    # Reporte PDF de las diferencias rojas de TODAS las sucursales (mes actual, mes anterior o el rango de la barra
    # lateral). Se arma solo al apretar el boton (cuesta recalcular los cortes) y queda listo para descargar.
    # -------------------------------------------------------------
    @st.fragment
    def _reporte_pdf_diferencias():
        with st.expander("📄 Reporte PDF de las diferencias (todas las sucursales)"):
            st.caption(
                "Incluye todas las sucursales, sin importar los filtros de la barra lateral (salvo la opción «Rango de la barra "
                "lateral»): resumen por sucursal, por trabajador y el detalle de cada diferencia roja. Es de uso interno: trae "
                "los motivos y quién autorizó."
            )
            _c1, _c2 = st.columns([3, 2])
            _opciones_pdf = {
                "Ciclo cerrado": "ciclo", "Ciclo en curso": "ciclo_actual", "Mes actual": "mes",
                "Mes anterior": "anterior", "Rango de la barra lateral": "rango",
            }
            _eleg_pdf = _c1.radio("Periodo", list(_opciones_pdf), horizontal=True, key="pdf_dif_periodo")
            _incluir_pdf = _c2.checkbox(
                "Incluir las ya autorizadas",
                key="pdf_dif_aut",
                help="Sin marcar, el detalle solo trae lo que sigue sin autorizar (el resumen igual cuenta cuántas hay autorizadas).",
            )
            _d_pdf, _h_pdf, _titulo_pdf = inf.periodo_informe(_opciones_pdf[_eleg_pdf], sh.hoy_local(), (desde, hasta))
            st.caption(f"{_titulo_pdf} — del {_d_pdf:%d/%m/%Y} al {_h_pdf:%d/%m/%Y}")
            _clave_pdf = (_opciones_pdf[_eleg_pdf], bool(_incluir_pdf), _d_pdf, _h_pdf)
            if st.button("📄 Preparar el PDF", key="pdf_dif_btn"):
                try:
                    try:
                        _conf_pdf = sh.get_conformidades_df()
                    except Exception:
                        _conf_pdf = None  # sin la hoja de conformidades igual sale el reporte
                    _rojas_pdf = inf.diferencias_rojas(df, ajustes_df, _conf_pdf, _d_pdf, _h_pdf, sh.rechazadas_actuales())
                    _ahora_pdf = sh.ahora_local().replace(tzinfo=None)
                    st.session_state["pdf_dif_listo"] = {
                        "clave": _clave_pdf,
                        "bytes": inf.generar_pdf(
                            _rojas_pdf, sorted(df["local"].unique()), _d_pdf, _h_pdf, _titulo_pdf, _ahora_pdf, bool(_incluir_pdf)
                        ),
                        "hora": _ahora_pdf,
                        "n": int((_rojas_pdf["estado"] != "Autorizada").sum()) if not _rojas_pdf.empty else 0,
                    }
                except Exception as error:
                    st.session_state.pop("pdf_dif_listo", None)
                    st.error(f"No se pudo armar el PDF: {error}")
            _listo = st.session_state.get("pdf_dif_listo")
            if _listo and _listo["clave"] == _clave_pdf:
                st.success(
                    f"Listo ({_listo['hora']:%H:%M}): {_listo['n']} diferencia(s) sin autorizar en el periodo."
                    if _listo["n"] else f"Listo ({_listo['hora']:%H:%M}): no hay diferencias sin autorizar en el periodo. ✅"
                )
                st.download_button(
                    "⬇️ Descargar el PDF",
                    data=_listo["bytes"],
                    file_name=f"diferencias_{_d_pdf:%Y%m%d}_{_h_pdf:%Y%m%d}.pdf",
                    mime="application/pdf",
                    key="pdf_dif_descarga",
                )
            elif _listo:
                st.caption("Cambiaste el periodo u opciones: toca «Preparar el PDF» otra vez.")

    @st.fragment
    def _reporte_dia_cajero():
        with st.expander("📅 Diferencias por día y por cajero"):
            st.caption(
                "Una fila por día y cajero (el corte se le carga a quien abrió el turno; la entrega de caja, a quien cerró). "
                "Incluye todas las sucursales y los cajeros, sin importar los filtros de la barra lateral."
            )
            _c1d, _c2d = st.columns([3, 2])
            _op_d = {
                "Ciclo cerrado": "ciclo", "Ciclo en curso": "ciclo_actual", "Últimos 7 días": "semana",
                "Mes actual": "mes", "Mes anterior": "anterior", "Rango de la barra lateral": "rango",
            }
            _eleg_d = _c1d.radio("Periodo", list(_op_d), horizontal=True, key="dia_caj_periodo", index=2)
            _aut_d = _c2d.checkbox("Incluir las ya autorizadas", key="dia_caj_aut")
            _dd, _hd, _td = inf.periodo_informe(_op_d[_eleg_d], sh.hoy_local(), (desde, hasta))
            try:
                try:
                    _conf_d = sh.get_conformidades_df()
                except Exception:
                    _conf_d = None
                _rojas_d = inf.diferencias_rojas(df, ajustes_df, _conf_d, _dd, _hd, sh.rechazadas_actuales())
            except Exception as error:
                st.error(f"No se pudo armar el reporte: {error}")
                return
            _tab_d = inf.por_dia_y_cajero(_rojas_d, bool(_aut_d))
            st.caption(f"{_td} — del {_dd:%d/%m/%Y} al {_hd:%d/%m/%Y}")
            _cajeros_d = sorted(_tab_d["cajero"].unique()) if not _tab_d.empty else []
            _solo_d = st.selectbox("Cajero", ["Todos"] + _cajeros_d, key="dia_caj_cajero")
            if _solo_d != "Todos":
                _tab_d = _tab_d[_tab_d["cajero"] == _solo_d]
            if _tab_d.empty:
                st.success("No hay diferencias en este periodo. ✅")
            else:
                _vista_d = _tab_d.rename(columns={
                    "fecha": "Día", "cajero": "Cajero", "local": "Local", "cortes": "Cortes", "entregas": "Entregas",
                    "faltantes": "Faltantes (S/)", "sobrantes": "Sobrantes (S/)", "neto": "Neto (S/)", "autorizadas": "Autorizadas",
                })
                st.dataframe(
                    sh.arrow_safe(_vista_d), width="stretch", hide_index=True,
                    column_config={c: st.column_config.NumberColumn(format="%.2f") for c in ["Faltantes (S/)", "Sobrantes (S/)", "Neto (S/)"]},
                )
                st.download_button(
                    "⬇️ Descargar (CSV)", data=sh.arrow_safe(_vista_d).to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"diferencias_por_dia_y_cajero_{_dd:%Y%m%d}_{_hd:%Y%m%d}.csv", mime="text/csv", key="dia_caj_csv",
                )

    @st.fragment
    def _hoja_del_cajero():
        with st.expander("✍️ Hoja de un cajero para firmar (día por día, PDF)"):
            st.caption(
                "Los turnos de un cajero día por día (apertura, cierre, diferencia, entrega de caja, operaciones y estado), con sus "
                "totales y el espacio para firmar. Es para entregar al trabajador: no lleva motivos ni quién autorizó."
            )
            _c1h, _c2h = st.columns([2, 3])
            _nombres_h = informe_cajero.nombres_de(df)
            _eleg_h = _c1h.selectbox("Cajero", ["— elige —"] + _nombres_h, key="hoja_cajero_nombre")
            _op_h = {
                "Mes actual": "mes", "Mes anterior": "anterior", "Ciclo cerrado (el de este cajero)": "ciclo",
                "Ciclo en curso": "ciclo_actual", "Rango de la barra lateral": "rango",
            }
            _per_h = _c2h.radio("Periodo", list(_op_h), horizontal=True, key="hoja_cajero_periodo")
            try:
                _corte_h = rp.ciclo_de_persona(sh.get_personal_df(), _eleg_h)[0] if _eleg_h != "— elige —" else None
            except Exception:
                _corte_h = None
            _dh, _hh, _th = inf.periodo_informe(_op_h[_per_h], sh.hoy_local(), (desde, hasta), corte=_corte_h)
            st.caption(f"{_th} — del {_dh:%d/%m/%Y} al {_hh:%d/%m/%Y}")
            if _eleg_h == "— elige —":
                return
            try:
                _rech_h = sh.rechazadas_actuales()
                _tab_h = informe_cajero.hoja_cajero(df, ajustes_df, _eleg_h, _dh, _hh, _rech_h)
                _ent_h = informe_cajero.entregas_cajero(df, ajustes_df, _eleg_h, _dh, _hh, _rech_h)
                _pdf_h = informe_cajero.generar_hoja_pdf(_tab_h, _eleg_h, _dh, _hh, _th, sh.ahora_local().replace(tzinfo=None), _ent_h)
            except Exception as error:
                st.error(f"No se pudo armar la hoja: {error}")
                return
            if _tab_h.empty and _ent_h.empty:
                st.info("Este cajero no tiene turnos en el periodo.")
            if not _tab_h.empty:
                _t_h = informe_cajero.totales_hoja(_tab_h)
                _k1, _k2, _k3, _k4 = st.columns(4)
                _k1.metric("Días / turnos", f"{_t_h['dias']} / {_t_h['turnos']}")
                _k2.metric("Operaciones", f"{_t_h['operaciones']:,}")
                _k3.metric("Sin autorizar", _t_h["pendientes"], help=f"Faltantes S/ {_t_h['faltantes']:,.2f} · sobrantes S/ {_t_h['sobrantes']:,.2f}")
                _k4.metric("Autorizadas", _t_h["autorizadas"])
                _vista_h = _tab_h.drop(columns=["dif_estado", "ent_estado"]).rename(columns={
                    "fecha": "Día", "local": "Local", "turno": "Turno", "rol": "Rol", "hora_apertura": "Hora apertura",
                    "apertura": "Apertura (S/)", "hora_cierre": "Hora cierre", "cierre": "Cierre (S/)", "diferencia": "Diferencia (S/)",
                    "entrega": "Entrega (S/)", "operaciones": "Operaciones", "estado": "Estado",
                })
                st.dataframe(
                    sh.arrow_safe(_vista_h), width="stretch", hide_index=True,
                    column_config={c: st.column_config.NumberColumn(format="%.2f") for c in ["Apertura (S/)", "Cierre (S/)", "Diferencia (S/)", "Entrega (S/)"]},
                )
            st.markdown("**🔁 Entregas de caja con diferencia (del Cierre a la siguiente Apertura)**")
            if _ent_h.empty:
                st.caption("Sin diferencias en las entregas de caja de este periodo. ✅")
            else:
                st.dataframe(
                    sh.arrow_safe(_ent_h.rename(columns={
                        "fecha_cierre": "Día del cierre", "local": "Local", "turno_cierre": "Turno cierre", "hora_cierre": "Hora cierre",
                        "nombre_cierre": "Cerró", "cierre": "Cierre (S/)", "fecha_apertura": "Día apertura", "turno_apertura": "Turno apertura",
                        "hora_apertura": "Hora apertura", "nombre_apertura": "Abrió", "apertura": "Apertura (S/)", "diferencia": "Diferencia (S/)",
                        "a_cargo": "A cargo de", "rol": "Su papel", "estado": "Estado",
                    })),
                    width="stretch", hide_index=True,
                    column_config={c: st.column_config.NumberColumn(format="%.2f") for c in ["Cierre (S/)", "Apertura (S/)", "Diferencia (S/)"]},
                )
            st.download_button(
                "⬇️ Descargar la hoja para firmar (PDF)", data=_pdf_h, mime="application/pdf", key="hoja_cajero_pdf",
                file_name=f"hoja_{_eleg_h.replace(' ', '_')}_{_dh:%Y%m%d}_{_hh:%Y%m%d}.pdf",
            )

    _ICONO_DECISION = {sh.DEC_OBSERVACION: "👀", sh.DEC_RECHAZADA: "❌", sh.DEC_AUTORIZADA: "✅"}
    tabla_decisiones = sh.lista_de_diferencias(df[df["local"].isin(locales_sel)], ajustes_df, sh.rechazadas_actuales(), desde, hasta)
    _decisiones = {(t, i): e for t, i, e in zip(tabla_decisiones["tipo"], tabla_decisiones["id_cierre"], tabla_decisiones["estado"])}

    @st.fragment
    def _estado_de_diferencias():
        st.subheader("⚖️ Estado de las diferencias")
        st.caption(
            "El mismo estado que sale en Telegram y en los PDF. Mientras no decidas, una diferencia está «En observación». "
            "Aquí puedes decidir o corregir cualquiera."
        )
        if "decision_msg" in st.session_state:
            st.success(st.session_state.pop("decision_msg"))
        if tabla_decisiones.empty:
            st.caption("No hay diferencias en el rango y sucursales seleccionados.")
            return
        ver = st.multiselect("Mostrar", sh.ESTADOS_DECISION, default=sh.ESTADOS_DECISION[:2], key="dec_filtro")
        vista = tabla_decisiones[tabla_decisiones["estado"].isin(ver)]
        if vista.empty:
            st.caption("Nada con esos estados. Agrega «Autorizada» en «Mostrar» para ver las autorizadas.")
            return
        st.dataframe(
            sh.arrow_safe(pd.DataFrame({
                "Fecha": vista["fecha"], "Sucursal": vista["local"], "Tipo": vista["tipo"], "Turno": vista["turno"],
                "A cargo de": vista["persona"], "Diferencia (S/)": vista["diferencia"],
                "Estado": [f"{_ICONO_DECISION[e]} {e}" for e in vista["estado"]],
            })),
            width="stretch", hide_index=True,
            column_config={"Diferencia (S/)": st.column_config.NumberColumn(format="%+.2f")},
        )
        etiquetas = {
            f"{r.fecha} · {r.local} · {r.persona} · {r.diferencia:+,.2f} · {r.tipo} · {r.estado}": r for r in vista.itertuples()
        }
        elegida = st.selectbox("Decidir o corregir una", ["—"] + list(etiquetas), key="dec_fila")
        if elegida == "—":
            return
        r = etiquetas[elegida]
        opciones = {f"{_ICONO_DECISION[e]} {e}": ("" if e == sh.DEC_OBSERVACION else e)
                    for e in (sh.DEC_AUTORIZADA, sh.DEC_RECHAZADA, sh.DEC_OBSERVACION)}
        with st.form(f"dec_form_{r.clase}_{r.id_cierre}"):
            nuevo = opciones[st.radio("Cambiar a", list(opciones), horizontal=True)]
            quien = st.text_input("Quién decide")
            motivo = st.text_input("Motivo")
            guardar = st.form_submit_button("Guardar estado", type="primary")
        if not guardar:
            return
        if (nuevo or sh.DEC_OBSERVACION) == r.estado:
            st.info("Ya está en ese estado.")
            return
        try:
            sh.get_ajustes_df.clear()
            frescos = sh.get_ajustes_df()
            caso = sh.caso_de_diferencia(df, frescos, r.clase, r.id_cierre)
            if caso is None:
                st.error("No encontré esa diferencia. Recarga la página.")
                return
            sh.cambiar_decision(caso, nuevo, quien, motivo, frescos)
        except ValueError as error:
            st.error(str(error))
            return
        except Exception:
            st.error("No se pudo guardar (Google está ocupado). Intenta de nuevo en un momento.")
            return
        st.session_state["decision_msg"] = "Estado actualizado ✅"
        st.rerun()

    with bloque_linea:
        _dibujar_linea_de_tiempo()
        _estado_de_diferencias()
        _reporte_pdf_diferencias()
        _reporte_dia_cajero()
        _hoja_del_cajero()

    with st.expander("📋 Resumen por turno (tabla, corte por corte y gráfico)"):
        st.dataframe(
            sh.arrow_safe(
                resumen.rename(
                    columns={
                        "local": "Local",
                        "fecha": "Fecha",
                        "turno": "Turno",
                        "n_cortes": "Cortes",
                        "nombres": "Personas",
                        "diferencia_fmt": "Diferencia total (S/)",
                        "estado": "Estado",
                        "observaciones": "Observaciones",
                    }
                ).drop(columns=["diferencia", "_ajuste_total", "_restante", "_explicado"])
            ),
            width="stretch",
            hide_index=True,
        )
        st.caption(
            "**+** = sobró (el Cierre quedó por encima de la Apertura), **−** = faltó. "
            "🔴 Diferencia = más de S/1 sin explicar. "
            "⚠️ Revisar secuencia = al turno le falta un Cierre o hay un Cierre sin Apertura."
        )

        st.markdown("**Corte por corte**")
        if cortes.empty:
            st.caption("No hay cortes en el rango seleccionado.")
        else:
            cortes_orden = cortes.sort_values(
                ["fecha", "local", "turno", "corte"], ascending=[False, True, True, True]
            )
            st.dataframe(
                sh.arrow_safe(
                    cortes_orden.rename(
                        columns={
                            "local": "Local",
                            "fecha": "Fecha",
                            "turno": "Turno",
                            "corte": "Corte",
                            "nombre": "Abrió",
                            "nombre_cierre": "Cerró",
                            "hora_apertura": "Hora ap.",
                            "hora_cierre": "Hora cie.",
                            "apertura": "Apertura (S/)",
                            "cierre": "Cierre (S/)",
                            "diferencia_fmt": "Diferencia (S/)",
                            "estado": "Estado",
                            "motivo": "Motivo (otro nombre)",
                        }
                    ).drop(columns=["diferencia", "observaciones"])
                ),
                width="stretch",
                hide_index=True,
            )

        # Para el grafico dejamos fuera los turnos con la secuencia rota (su suma
        # de diferencias es parcial y engaña); los de "Cerró otro nombre" sí van.
        turnos_completos = resumen[~resumen["estado"].astype(str).str.contains("secuencia")]
        if not turnos_completos.empty:
            fig_dif = px.bar(
                turnos_completos.sort_values("fecha"),
                x="fecha",
                y="diferencia",
                color="local",
                barmode="group",
                labels={"fecha": "Fecha", "diferencia": "Diferencia total del turno (S/)"},
            )
            st.plotly_chart(fig_dif, width="stretch")


    # -------------------------------------------------------------
    # Acumulado de diferencias por persona
    #
    # Cada corte se le atribuye a quien lo ABRIO (si el Cierre quedo a otro
    # nombre, igual va a quien abrio). Aca se suma, en el rango de fechas
    # filtrado, cuanto descuadre acumula cada persona -- para ver de un
    # vistazo si alguien viene arrastrando diferencias.
    #
    # Los turnos que ya quedaron "🔷 Autorizado" (la diferencia tiene un
    # retiro/ingreso registrado por administración que la explica) NO
    # entran a esta suma -- ya no es un descuadre real, y sumarlo aca
    # haría ver a la persona como si arrastrara una diferencia que en
    # realidad ya está resuelta.
    # -------------------------------------------------------------
    st.subheader("👤 Acumulado de diferencias por persona")
    st.caption(
        "En el rango de fechas filtrado. La diferencia de cada corte se le "
        "atribuye a quien abrió; la diferencia en la entrega se le atribuye "
        "a quien cerró (ver Continuidad, más arriba). No incluye lo ya "
        "'🔷 Autorizado'. Ordenado por descuadre total (sin importar el signo)."
    )

    # _turnos_autorizados ya se calculó arriba, en Cuadre por turno (se
    # reusa aca para no recalcularlo).
    if _turnos_autorizados:
        _claves_cortes = list(zip(cortes["local"], cortes["fecha"], cortes["turno"]))
        cortes_acumulado = cortes[[c not in _turnos_autorizados for c in _claves_cortes]]
    else:
        cortes_acumulado = cortes

    # "Diferencia entre cortes": ademas de lo que pasa DENTRO de un corte
    # (arriba), tambien se suma lo que pasa en el HUECO entre un Cierre y
    # la Apertura siguiente (ver Continuidad, mas arriba en esta misma
    # pestaña) -- eso se le atribuye a quien CERRO (ver
    # acumulado_saltos_por_persona). Igual que arriba, lo ya "🔷
    # Autorizado" no cuenta.
    _ids_autorizados_salto = (
        set(cont_df.loc[cont_df["Estado"] == "🔷 Autorizado", "_id_cierre"])
        if not cont_df.empty
        else set()
    )
    saltos_para_acumulado = (
        saltos[
            (saltos["fecha_cierre"] >= desde)
            & (saltos["fecha_cierre"] <= hasta)
            & (~saltos["id_cierre"].isin(_ids_autorizados_salto))
        ]
        if not saltos.empty
        else saltos
    )
    acumulado_saltos = sh.acumulado_saltos_por_persona(saltos_para_acumulado)

    acumulado = pd.merge(
        sh.acumulado_por_persona(cortes_acumulado)[
            ["nombre", "n_cortes", "diferencia", "diferencia_fmt", "descuadre_abs"]
        ],
        acumulado_saltos[["nombre", "n_saltos", "diferencia_saltos", "diferencia_saltos_fmt"]],
        on="nombre",
        how="outer",
    )
    for _col, _default in [
        ("n_cortes", 0), ("diferencia", 0.0), ("descuadre_abs", 0.0),
        ("n_saltos", 0), ("diferencia_saltos", 0.0),
    ]:
        acumulado[_col] = acumulado[_col].fillna(_default)
    acumulado["n_cortes"] = acumulado["n_cortes"].astype(int)
    acumulado["n_saltos"] = acumulado["n_saltos"].astype(int)
    acumulado["diferencia_fmt"] = acumulado["diferencia"].apply(lambda x: f"{x:+,.2f}")
    acumulado["diferencia_saltos_fmt"] = acumulado["diferencia_saltos"].apply(lambda x: f"{x:+,.2f}")
    acumulado = acumulado.sort_values("descuadre_abs", ascending=False)

    if acumulado.empty:
        st.caption("Todavía no hay cortes ni saltos completos en el rango seleccionado.")
    else:
        st.dataframe(
            sh.arrow_safe(
                acumulado.rename(
                    columns={
                        "nombre": "Persona",
                        "n_cortes": "Cortes",
                        "diferencia_fmt": "Diferencia neta (S/, sobra − falta, se cancelan)",
                        "descuadre_abs": "Descuadre total (S/, sin importar el signo)",
                        "n_saltos": "Entregas de caja",
                        "diferencia_saltos_fmt": "Diferencia en la entrega (S/, atribuida a quien cerró)",
                    }
                ).drop(columns=["diferencia", "diferencia_saltos"])
            ),
            width="stretch",
            hide_index=True,
        )
        fig_pers = px.bar(
            acumulado.sort_values("diferencia"),
            x="nombre",
            y="diferencia",
            labels={"nombre": "Persona", "diferencia": "Diferencia neta acumulada (S/)"},
        )
        st.plotly_chart(fig_pers, width="stretch")

        # Fragmento: al elegir una persona solo se vuelve a dibujar ESTE bloque, no toda la pagina (era lo que hacia lenta la pestaña).
        @st.fragment
        def _detalle_por_persona():
            # --- Detalle por persona: ver de dónde salió el descuadre ---------
            # Sirve para distinguir un descuadre real de un error al registrar
            # (p. ej. escribir 100 donde iba 1000 en una denominación).
            persona_sel = st.selectbox(
                "Ver el detalle de una persona (para revisar si fue error al registrar)",
                ["—"] + acumulado["nombre"].tolist(),
            )
            if persona_sel != "—":
                cortes_persona = cortes[cortes["nombre"] == persona_sel].copy().sort_values(
                    ["fecha", "local", "turno", "corte"]
                )
                st.markdown(f"**Cortes de {persona_sel} en el rango:**")
                st.dataframe(
                    sh.arrow_safe(
                        cortes_persona[
                            ["fecha", "local", "turno", "corte", "nombre_cierre",
                             "apertura", "cierre", "diferencia_fmt", "estado", "observaciones"]
                        ].rename(
                            columns={
                                "fecha": "Fecha", "local": "Local", "turno": "Turno",
                                "corte": "Corte", "nombre_cierre": "Cerró",
                                "apertura": "Apertura (S/)", "cierre": "Cierre (S/)",
                                "diferencia_fmt": "Diferencia (S/)", "estado": "Estado",
                                "observaciones": "Observaciones",
                            }
                        )
                    ),
                    width="stretch",
                    hide_index=True,
                )

                st.markdown("**Revisión corte por corte** (Apertura vs Cierre, campo por campo):")
                for _, c in cortes_persona.iterrows():
                    encabezado = (
                        f"{c['fecha']} · {c['local']} · {c['turno']} · corte {c['corte']} · "
                        f"{c['diferencia_fmt']} · {c['estado']}"
                    )
                    with st.expander(encabezado):
                        id_ap, id_ci = c["id_apertura"], c["id_cierre"]
                        if (
                            id_ap in _registros_por_id.index
                            and id_ci in _registros_por_id.index
                        ):
                            _comparar_par(
                                _registros_por_id.loc[id_ap], _registros_por_id.loc[id_ci]
                            )
                        else:
                            st.caption("Este corte no tiene Apertura y Cierre completos para comparar.")

                # --- Entregas de caja: los saltos que esta persona CERRÓ -----
                # Complementa lo de arriba (que mide DENTRO de un corte): esto
                # es lo que pasó en el hueco entre su Cierre y la Apertura
                # siguiente (ver Continuidad, más arriba en esta pestaña).
                saltos_persona = (
                    saltos[
                        (saltos["nombre_cierre"] == persona_sel)
                        & (saltos["fecha_cierre"] >= desde)
                        & (saltos["fecha_cierre"] <= hasta)
                    ].copy()
                    if not saltos.empty
                    else saltos
                )
                if not saltos_persona.empty:
                    # El "estado" que trae calcular_saltos() es el semaforo CRUDO
                    # (no sabe de ajustes). Lo pisamos con el Estado ya calculado
                    # en cont_df (que sí considera ajustes -> "🔷 Autorizado"),
                    # para que este detalle diga lo mismo que la tabla de
                    # Continuidad de más arriba.
                    _estado_ajustado_por_id_cierre = (
                        dict(zip(cont_df["_id_cierre"], cont_df["Estado"])) if not cont_df.empty else {}
                    )
                    saltos_persona["estado"] = (
                        saltos_persona["id_cierre"]
                        .map(_estado_ajustado_por_id_cierre)
                        .fillna(saltos_persona["estado"])
                    )
                    st.markdown(f"**Entregas de caja de {persona_sel} en el rango:**")
                    st.dataframe(
                        sh.arrow_safe(
                            saltos_persona[
                                ["tipo_salto", "fecha_cierre", "turno_cierre", "fecha_apertura",
                                 "turno_apertura", "nombre_apertura", "cierre", "apertura",
                                 "diferencia_fmt", "estado"]
                            ].rename(
                                columns={
                                    "tipo_salto": "Tipo", "fecha_cierre": "Fecha cierre",
                                    "turno_cierre": "Turno cierre", "fecha_apertura": "Fecha apertura",
                                    "turno_apertura": "Turno apertura", "nombre_apertura": "Abrió después",
                                    "cierre": "Cierre (S/)", "apertura": "Apertura (S/)",
                                    "diferencia_fmt": "Diferencia (S/)", "estado": "Estado",
                                }
                            )
                        ),
                        width="stretch",
                        hide_index=True,
                    )

                    st.markdown("**Revisión de cada entrega** (Cierre vs Apertura siguiente, campo por campo):")
                    for _, sp in saltos_persona.iterrows():
                        encabezado_salto = (
                            f"{sp['tipo_salto']} · {sp['fecha_cierre']} {sp['turno_cierre']} → "
                            f"{sp['fecha_apertura']} {sp['turno_apertura']} · "
                            f"{sp['diferencia_fmt']} · {sp['estado']}"
                        )
                        with st.expander(encabezado_salto):
                            id_ci_s, id_ap_s = sp["id_cierre"], sp["id_apertura"]
                            if (
                                id_ci_s in _registros_por_id.index
                                and id_ap_s in _registros_por_id.index
                            ):
                                _comparar_par(
                                    _registros_por_id.loc[id_ci_s],
                                    _registros_por_id.loc[id_ap_s],
                                    "Cierre",
                                    "Apertura siguiente",
                                )
                            else:
                                st.caption("No se encontraron los dos registros para comparar.")

        _detalle_por_persona()

# -------------------------------------------------------------
# Politica de descuento por sucursal (ver cuadre.politica_sucursal): se
# calcula UNA vez aca para usarla en Sucursales y en Liquidacion. Los
# parametros se editan en la pestaña Sucursales (widgets con estas keys).
# -------------------------------------------------------------
POL_TASA_DEF, POL_PISO_DEF, POL_GRANDE_DEF = 0.01, 0.0, 40.0
# Techo de descuento por sucursal al mes: distinto para agentes normales y superagentes.
POL_TOPE_NORMAL_DEF, POL_TOPE_SUPER_DEF = 22.0, 33.0
topes_pol = {
    _loc: (
        st.session_state.get("pol_tope_super", POL_TOPE_SUPER_DEF)
        if _tipo == "superagente"
        else st.session_state.get("pol_tope_normal", POL_TOPE_NORMAL_DEF)
    )
    for _loc, _tipo in zip(config_df["local"], config_df["tipo_agente"])
}
items_pol = sh.items_ticket(
    cortes_acumulado, saltos_para_acumulado, st.session_state.get("suc_incluir_entregas", True)
)
ops_por_local = (
    cortes.assign(_ops=cortes["id_cierre"].map(_registros_por_id["num_operaciones"]).fillna(0))
    .groupby("local")["_ops"]
    .sum()
    .to_dict()
    if not cortes.empty
    else {}
)
pol_suc, pol_rep, pol_grandes = sh.politica_sucursal(
    items_pol,
    ops_por_local,
    st.session_state.get("pol_tasa", POL_TASA_DEF),
    st.session_state.get("pol_piso", POL_PISO_DEF),
    topes_pol,
    st.session_state.get("pol_grande", POL_GRANDE_DEF),
)

with tab_liquidacion:
    # -------------------------------------------------------------
    # Liquidacion por trabajador ("ticket"). Solo lectura: junta las
    # diferencias reales (> S/1) de cada persona para REVISAR si
    # corresponde algun descuento. Reusa cortes_acumulado y
    # saltos_para_acumulado (calculados en la pestaña Cuadre), que ya
    # excluyen lo "🔷 Autorizado" y respetan los filtros del sidebar.
    # -------------------------------------------------------------
    st.subheader("🧾 Liquidación por trabajador")
    if "conf_msg" in st.session_state:
        st.success(st.session_state.pop("conf_msg"))
    # --- Vista simple: lo que se descuenta (ciclo de cada trabajador) y lo que se paga de incentivo (mes), por trabajador
    _hoy_liq = sh.hoy_local()
    _c_cerr, _c_curso = cuadre.ciclo_cerrado(_hoy_liq), cuadre.ciclo_en_curso(_hoy_liq)
    try:
        _hay_propios = bool(rp.ciclos_por_persona(sh.get_personal_df()))
    except Exception:
        _hay_propios = False
    _eleg_ciclo = st.radio(
        "Ciclo de descuentos",
        ["cerrado", "en_curso"],
        index=0 if (_hoy_liq.day >= 29 or _hoy_liq.day <= 5) else 1,
        format_func=lambda k: (
            ("🔒 Cerrado" if k == "cerrado" else "⏳ En curso") + " · cada quien con su ciclo" if _hay_propios
            else f"🔒 Cerrado · {_c_cerr[2]}" if k == "cerrado" else f"⏳ En curso · {_c_curso[2]}"
        ),
        horizontal=True,
        key="liq_ciclo",
        help="El descuento por diferencias se liquida con el ciclo de cada trabajador (corte y día de pago, en la pestaña Personal); "
             "quien no lo tenga configurado va por mes calendario. Los incentivos van aparte, por mes.",
    )
    try:
        try:
            _conf_simple = sh.get_conformidades_df()
        except Exception:
            _conf_simple = None
        _pagos, _info = rp.resumen_pago_ciclo(
            df, config_df, sh.get_encuestas_df(), sh.get_notas_df(), sh.get_ajustes_df(), sh.get_personal_df(), _hoy_liq,
            _eleg_ciclo, _conf_simple, locales_sel or None,
        )
    except Exception as _e_pagos:
        _pagos, _info = None, None
        st.warning(
            f"No pude armar el resumen de pagos ahora ({type(_e_pagos).__name__}). Toca «Actualizar datos» e intenta otra vez."
        )
    if _info is not None:
        _grupos_i = [g for g in _info.get("grupos", []) if g["personas"]] or [_info]
        for _g in _grupos_i:
            _pref = f"**{_g['nombre_ciclo']}** · " if len(_grupos_i) > 1 else ""
            if _g["cerrado"]:
                st.info(f"🔒 {_pref}Ciclo {_g['etiqueta']} cerrado. Los descuentos se aplican en el pago del {_g['dia_pago']:%d/%m/%Y}.")
            else:
                _falta = "hoy es el corte" if _g["dias_para_corte"] == 0 else f"faltan {_g['dias_para_corte']} día(s) para el corte"
                st.info(f"⏳ {_pref}Ciclo {_g['etiqueta']} en curso: {_falta}. Los montos son provisionales.")
        try:
            _libres_liq = rp.sin_ciclo_configurado(sh.get_personal_df())
        except Exception:
            _libres_liq = []
        if _libres_liq:
            st.warning(
                f"📅 {len(_libres_liq)} trabajador(es) sin ciclo configurado ({', '.join(_libres_liq[:8])}"
                f"{'…' if len(_libres_liq) > 8 else ''}): se les liquida por mes calendario. Fija su corte y día de pago en la pestaña Personal."
            )
        if _info["pendientes"]:
            st.warning(
                f"⚠️ Hay {_info['pendientes']} diferencia(s) sin autorizar en este ciclo: cuentan tal cual en el descuento. "
                "Revísalas en la pestaña Cuadre o desde los botones de Telegram."
            )
        else:
            st.success("✅ No quedan diferencias sin autorizar en este ciclo.")
        _mi, _mf = _info["mes_incentivos"]
        _m1, _m2, _m3 = st.columns(3)
        _m1.metric("💸 A descontar", f"S/ {_info['total_descuento']:,.2f}")
        _m2.metric(
            "⭐ Incentivos a pagar", f"S/ {_info['total_incentivo']:,.2f}",
            help=f"Del mes calendario (del {_mi:%d/%m} al {_mf:%d/%m}); solo los de locales con nota aprobada.",
        )
        _m3.metric("👥 Con descuento", int((_pagos["A descontar (S/)"] > 0).sum()) if _pagos is not None and not _pagos.empty else 0)
        if _pagos is None or _pagos.empty:
            st.caption("Todavía no hay trabajadores con datos en este ciclo.")
        else:
            st.dataframe(
                sh.arrow_safe(_pagos), width="stretch", hide_index=True,
                column_config={c: st.column_config.NumberColumn(format="%.2f")
                               for c in ["Faltantes (S/)", "A descontar (S/)", "Incentivo a pagar (S/)"]},
            )
            st.download_button(
                "Descargar esta tabla (CSV)",
                data=sh.arrow_safe(_pagos).to_csv(index=False).encode("utf-8-sig"),
                file_name=f"pagos_ciclo_{_info['desde']:%Y%m%d}_{_info['hasta']:%Y%m%d}.csv",
                mime="text/csv",
            )
        st.caption(
            f"Incentivos: mes de {rp._MESES[_mi.month - 1]} (del {_mi:%d/%m} al {_mf:%d/%m}). Se pagan cuando BCP confirma "
            "la nota, aparte del descuento. Es una ayuda para revisar, no un descuento automático: antes de descontar, "
            "revisa cada ítem (puede ser un error al registrar)."
        )
    st.divider()
    if st.toggle(
        "🔍 Ver el detalle avanzado (ticket por trabajador, conformidad y reglas)",
        key="liq_detalle",
        help="Usa los filtros y el rango de fechas de la barra lateral.",
    ):
        st.caption(
            "Usa los filtros de la izquierda (locales, turno y rango de fechas). "
            "Excluye lo '🔷 Autorizado' y las diferencias de hasta S/ 1. Es una "
            "ayuda para revisar, no un descuento automático: antes de descontar, "
            "revisa cada ítem (puede ser un error al registrar)."
        )
        col_liq1, col_liq2 = st.columns(2)
        compensar_liq = col_liq1.checkbox(
            "Compensar faltantes con sobrantes", value=True,
            help="Si está activo, el monto a revisar es solo lo que quede faltando después de restar los sobrantes.",
        )
        incluir_entregas_liq = col_liq2.checkbox(
            "Incluir diferencias en entregas de caja", value=True,
            help="Lo que no coincidió entre el Cierre de la persona y la Apertura siguiente.",
        )

        items_liq = sh.items_ticket(cortes_acumulado, saltos_para_acumulado, incluir_entregas_liq)
        try:
            conformidades_df = sh.get_conformidades_df()
        except Exception:
            conformidades_df = pd.DataFrame(columns=sh.COLUMNAS_CONFORMIDAD)  # Google ocupado: sin la columna
        items_liq_conf = sh.con_conformidad(items_liq, conformidades_df)
        creditos_liq = sh.creditos_repuso(ajustes_df, desde, hasta, locales_sel)

        # Incentivos por encuestas del periodo, segun la nota de su local en su mes.
        encuestas_liq = sh.get_encuestas_df()
        if not encuestas_liq.empty:
            encuestas_liq = sh.con_estado_nota(encuestas_liq, sh.get_notas_df())
            encuestas_liq = encuestas_liq[
                encuestas_liq["fecha"].between(desde, hasta)
                & encuestas_liq["local"].isin(locales_sel)
                & (encuestas_liq["estado_pago"] != "No válido")
            ]

        def _incentivos_de(persona):
            if encuestas_liq.empty:
                return {"pagar": 0.0, "condicionado": 0.0, "no_aprobado": 0.0}
            e = encuestas_liq[
                (encuestas_liq["nombre"] == persona) & (encuestas_liq["estado_pago"] == "Pendiente")
            ]
            return {
                "pagar": float(e.loc[e["estado_nota"] == "Aprobado", "incentivo"].sum()),
                "condicionado": float(e.loc[e["estado_nota"] == "Condicionado", "incentivo"].sum()),
                "no_aprobado": float(e.loc[e["estado_nota"] == "No aprobado", "incentivo"].sum()),
            }

        # Liquidacion lista a TODOS los que trabajaron en el periodo (aunque tengan 0
        # diferencias) y al personal activo de los locales filtrados.
        _trabajadores = set(df_filtrado["nombre"].dropna().astype(str)) - {""}
        _personal_act = sh.get_personal_df()
        if not _personal_act.empty:
            _act = _personal_act[
                (_personal_act["nombre"] != "")
                & ~_personal_act["activo"].str.lower().isin({"no", "false", "0"})
                & _personal_act["local"].isin(locales_sel)
            ]
            _trabajadores |= set(_act["nombre"])
        personas_liq = sorted(
            set(items_liq["persona"])
            | set(creditos_liq["persona"])
            | (set(encuestas_liq["nombre"]) if not encuestas_liq.empty else set())
            | _trabajadores
        )

        # Datos solo INFORMATIVOS por persona: encuestas del periodo y turnos con la
        # meta de operaciones cumplida (de los turnos donde trabajo y que ya cerraron).
        _meta_liq = {}
        for _, _c in config_df.iterrows():
            _meta_liq[(_c["local"], "Mañana")] = int(_c["meta_ops_manana"])
            _meta_liq[(_c["local"], "Tarde")] = int(_c["meta_ops_tarde"])
        _tp = (
            df_filtrado[["local", "fecha", "turno", "nombre"]]
            .drop_duplicates()
            .merge(ops_turnos[["local", "fecha", "turno", "operaciones"]], on=["local", "fecha", "turno"], how="left")
        )
        _tp["meta"] = [_meta_liq.get((l, t), 0) for l, t in zip(_tp["local"], _tp["turno"])]
        _tp["con_meta"] = (_tp["meta"] > 0) & _tp["operaciones"].notna()
        _tp["cumple"] = _tp["con_meta"] & (_tp["operaciones"] >= _tp["meta"])
        stats_turnos_liq = _tp.groupby("nombre").agg(
            trabajados=("turno", "size"), con_meta=("con_meta", "sum"), cumplidos=("cumple", "sum")
        )
        n_encuestas_liq = (
            encuestas_liq.groupby("nombre").size().to_dict() if not encuestas_liq.empty else {}
        )

        # Operaciones de cada persona en el rango: las del Cierre de cada corte
        # que ABRIO (misma atribucion que la diferencia). Sirve para calibrar un
        # margen de error proporcional al trabajo.
        ops_por_persona = (
            cortes.assign(_ops=cortes["id_cierre"].map(_registros_por_id["num_operaciones"]).fillna(0))
            .groupby("nombre")["_ops"]
            .sum()
            if not cortes.empty
            else pd.Series(dtype=float)
        )

        if not personas_liq:
            st.success("Sin diferencias para revisar en el rango seleccionado.")
        else:
            filas_resumen_liq = []
            for _persona in personas_liq:
                _t = sh.totales_ticket(items_liq[items_liq["persona"] == _persona], compensar_liq)
                filas_resumen_liq.append(
                    {
                        "Persona": _persona,
                        "Ítems": int((items_liq["persona"] == _persona).sum()),
                        "Conformidad": (
                            f"{int(((items_liq_conf['persona'] == _persona) & (items_liq_conf['conformidad'] == 'Aceptó')).sum())}"
                            f" de {int((items_liq_conf['persona'] == _persona).sum())}"
                            if (items_liq_conf["persona"] == _persona).any()
                            else ""
                        ),
                        "Faltantes (S/)": _t["faltantes"],
                        "Sobrantes (S/)": _t["sobrantes"],
                        "Neto (S/)": _t["neto"],
                        "A revisar (S/)": _t["a_revisar"],
                        "A favor (S/)": float(creditos_liq.loc[creditos_liq["persona"] == _persona, "monto"].sum()),
                    }
                )
                _ops = int(ops_por_persona.get(_persona, 0))
                _asignado = float(pol_rep.loc[pol_rep["persona"] == _persona, "asignado"].sum())
                filas_resumen_liq[-1]["Descuento asignado (S/)"] = _asignado
                filas_resumen_liq[-1]["A descontar (S/)"] = max(
                    0.0, _asignado - filas_resumen_liq[-1]["A favor (S/)"]
                )
                filas_resumen_liq[-1]["Incentivo a pagar (S/)"] = _incentivos_de(_persona)["pagar"]
                filas_resumen_liq[-1]["Operaciones"] = _ops
                filas_resumen_liq[-1]["Encuestas llenadas"] = int(n_encuestas_liq.get(_persona, 0))
                _st = stats_turnos_liq.loc[_persona] if _persona in stats_turnos_liq.index else None
                filas_resumen_liq[-1]["Turnos trabajados"] = int(_st["trabajados"]) if _st is not None else 0
                filas_resumen_liq[-1]["Turnos con meta"] = int(_st["con_meta"]) if _st is not None else 0
                filas_resumen_liq[-1]["Meta cumplida"] = int(_st["cumplidos"]) if _st is not None else 0
            resumen_liq = pd.DataFrame(filas_resumen_liq).sort_values(
                ["A descontar (S/)", "A revisar (S/)"], ascending=False
            )
            st.dataframe(
                sh.arrow_safe(resumen_liq),
                width="stretch",
                hide_index=True,
                column_config={
                    c: st.column_config.NumberColumn(format="%.2f")
                    for c in ["Faltantes (S/)", "Sobrantes (S/)", "Neto (S/)", "A revisar (S/)", "A favor (S/)",
                              "Descuento asignado (S/)", "A descontar (S/)", "Incentivo a pagar (S/)"]
                },
            )
            st.caption(
                "El descuento se define primero por SUCURSAL (pestaña Sucursales: pérdida neta, "
                "franquicia y techo) y luego se reparte entre los operadores en proporción a lo que "
                "le faltó a cada uno. Descuento asignado = su parte; A favor = plata que repuso de "
                "su bolsillo (campo «Repuso» del ajuste); A descontar = Descuento asignado − A favor. "
                "Faltantes, Sobrantes, Neto y A revisar son su vista individual, para seguimiento."
            )

            persona_liq = st.selectbox("Ticket de", resumen_liq["Persona"].tolist())
            items_persona = items_liq[items_liq["persona"] == persona_liq]
            creditos_persona = creditos_liq[creditos_liq["persona"] == persona_liq]
            tot = sh.totales_ticket(items_persona, compensar_liq)
            a_favor = float(creditos_persona["monto"].sum())

            with st.container(border=True):
                st.markdown(f"### 🧾 {persona_liq}")
                st.caption(
                    f"Periodo: {desde} al {hasta} · Locales: {', '.join(locales_sel)}"
                )
                m1, m2, m3 = st.columns(3)
                m1.metric("Faltantes", f"S/ {tot['faltantes']:,.2f}")
                m2.metric("Sobrantes", f"S/ {tot['sobrantes']:,.2f}")
                m3.metric("Neto", f"S/ {tot['neto']:+,.2f}")
                m4, m5, m6 = st.columns(3)
                m4.metric("A revisar", f"S/ {tot['a_revisar']:,.2f}")
                m5.metric("A favor (repuso)", f"S/ {a_favor:,.2f}")
                asignado_persona = float(pol_rep.loc[pol_rep["persona"] == persona_liq, "asignado"].sum())
                m6.metric(
                    "Descuento asignado",
                    f"S/ {asignado_persona:,.2f}",
                    help="Su parte del descuento de la sucursal (pestaña Sucursales): proporcional a lo "
                    "que le faltó, después de la franquicia y con el techo de la sucursal.",
                )
                ops_persona = int(ops_por_persona.get(persona_liq, 0))
                descuento_persona = max(0.0, asignado_persona - a_favor)
                grandes_persona = pol_grandes[pol_grandes["persona"] == persona_liq]
                m7, m8, m9 = st.columns(3)
                m7.metric("Operaciones", f"{ops_persona:,}")
                m8.metric(
                    "A descontar",
                    f"S/ {descuento_persona:,.2f}",
                    help="Descuento asignado − lo que repuso de su bolsillo.",
                )
                m9.metric(
                    "A investigar aparte",
                    f"{len(grandes_persona)} (S/ {grandes_persona['diferencia'].sum():+,.2f})",
                    help="Ítems grandes: no entran al reparto, se revisan uno por uno (pueden ser un error de registro).",
                )

                st.caption("Datos informativos del periodo (no afectan descuentos ni pagos):")
                _stp = stats_turnos_liq.loc[persona_liq] if persona_liq in stats_turnos_liq.index else None
                i1x, i2x, i3x = st.columns(3)
                i1x.metric("Encuestas llenadas", int(n_encuestas_liq.get(persona_liq, 0)))
                i2x.metric("Turnos trabajados", int(_stp["trabajados"]) if _stp is not None else 0)
                i3x.metric(
                    "Turnos con meta cumplida",
                    (
                        f"{int(_stp['cumplidos'])} de {int(_stp['con_meta'])}"
                        if _stp is not None and int(_stp["con_meta"])
                        else "sin meta"
                    ),
                    help="De los turnos donde trabajó, ya cerrados y con meta de operaciones definida.",
                )

                inc = _incentivos_de(persona_liq)
                if any(inc.values()):
                    st.markdown(
                        "**Incentivos por encuestas** (se pagan solo si la nota del local en el mes es de "
                        f"{sh.UMBRAL_NOTA_LOCAL} o más; los ya pagados no aparecen aquí)"
                    )
                    _pend_p = encuestas_liq[
                        (encuestas_liq["nombre"] == persona_liq)
                        & (encuestas_liq["estado_pago"] == "Pendiente")
                        & (encuestas_liq["estado_nota"] == "Aprobado")
                    ]
                    _por_medio = _pend_p.assign(
                        medio_pago=_pend_p["medio_pago"].replace("", "Sin definir")
                    ).groupby("medio_pago")["incentivo"].sum()
                    if not _por_medio.empty:
                        st.caption(
                            "A pagar por forma de pago: "
                            + " · ".join(f"{m}: S/ {monto:,.2f}" for m, monto in _por_medio.items())
                        )
                    i1, i2, i3 = st.columns(3)
                    i1.metric("A pagar (local aprobado)", f"S/ {inc['pagar']:,.2f}")
                    i2.metric("Condicionado (falta la nota)", f"S/ {inc['condicionado']:,.2f}")
                    i3.metric("No se paga (nota no aprobada)", f"S/ {inc['no_aprobado']:,.2f}")
                    st.caption(
                        f"Referencia (no es un movimiento): incentivos a pagar S/ {inc['pagar']:,.2f} − "
                        f"a descontar S/ {descuento_persona:,.2f} = S/ {inc['pagar'] - descuento_persona:,.2f}. "
                        "Cada concepto se paga o se descuenta por separado."
                    )

                items_persona_conf = items_liq_conf[items_liq_conf["persona"] == persona_liq]
                tabla_ticket = items_persona_conf.drop(columns=["persona", "id_cierre"]).rename(
                    columns={
                        "tipo": "Tipo", "fecha": "Fecha", "local": "Local",
                        "detalle": "Detalle", "diferencia": "Diferencia (S/)",
                        "observaciones": "Observaciones", "conformidad": "Conformidad",
                        "fecha_conformidad": "Fecha conformidad",
                    }
                )
                if not tabla_ticket.empty:
                    st.dataframe(
                        sh.arrow_safe(tabla_ticket),
                        width="stretch",
                        hide_index=True,
                        column_config={"Diferencia (S/)": st.column_config.NumberColumn(format="%+.2f")},
                    )
                else:
                    st.caption("Sin diferencias propias por revisar.")

                if not items_persona_conf.empty:
                    _aceptadas = int((items_persona_conf["conformidad"] == "Aceptó").sum())
                    st.caption(f"✍️ Conformidad del trabajador: {_aceptadas} de {len(items_persona_conf)} diferencias aceptadas.")
                    with st.expander("✍️ Registrar o cambiar la conformidad del trabajador"):
                        st.caption(
                            "Anota si ya le mostraste la diferencia y si la aceptó (idealmente con su firma en un acta). "
                            "Queda guardado con su fecha; si cambia de opinión, registra de nuevo y manda el último."
                        )
                        _opciones_conf = {
                            f"{r['fecha']} · {r['tipo']} · {r['local']} · {r['diferencia']:+,.2f}"
                            + ("" if r["conformidad"] == "Sin registrar" else f" ({r['conformidad']})"): r
                            for _, r in items_persona_conf.iterrows()
                        }
                        with st.form(f"conf_form_{persona_liq}"):
                            _sel_conf = st.selectbox("Diferencia", list(_opciones_conf))
                            _estado_conf = st.radio("Conformidad", sh.ESTADOS_CONFORMIDAD, horizontal=True)
                            _fecha_conf = st.date_input(
                                "Fecha en que se le mostró o aceptó", value=sh.hoy_local(), max_value=sh.hoy_local()
                            )
                            _quien_conf = st.text_input("Registrado por (opcional)")
                            _nota_conf = st.text_input("Nota (opcional)", placeholder="Ej: firmó el acta / lo revisará")
                            _guardar_conf = st.form_submit_button("Guardar conformidad", type="primary")
                        if _guardar_conf:
                            _it = _opciones_conf[_sel_conf]
                            try:
                                sh.guardar_conformidad({
                                    "tipo": _it["tipo"], "id_cierre": _it["id_cierre"], "local": _it["local"],
                                    "fecha": str(_it["fecha"]), "persona": persona_liq, "monto": float(_it["diferencia"]),
                                    "estado": _estado_conf, "fecha_conformidad": str(_fecha_conf),
                                    "registrado_por": _quien_conf.strip(), "nota": _nota_conf.strip(),
                                })
                            except Exception as error:
                                st.error(f"No se pudo guardar la conformidad: {error}")
                            else:
                                st.session_state["conf_msg"] = f"Conformidad de {persona_liq}: {_estado_conf}."
                                st.rerun()

                tabla_favor = creditos_persona.drop(columns=["persona"]).rename(
                    columns={"fecha": "Fecha", "local": "Local", "monto": "Repuso (S/)", "motivo": "Motivo"}
                )
                if not tabla_favor.empty:
                    st.markdown("**A favor (repuso de su bolsillo):**")
                    st.dataframe(
                        sh.arrow_safe(tabla_favor),
                        width="stretch",
                        hide_index=True,
                        column_config={"Repuso (S/)": st.column_config.NumberColumn(format="%.2f")},
                    )

                _csv = sh.arrow_safe(tabla_ticket)
                if not tabla_favor.empty:
                    _csv = pd.concat(
                        [
                            _csv,
                            sh.arrow_safe(
                                tabla_favor.rename(columns={"Repuso (S/)": "Diferencia (S/)", "Motivo": "Detalle"})
                                .assign(Tipo="A favor (repuso)")
                            ),
                        ],
                        ignore_index=True,
                    )
                st.download_button(
                    "Descargar ticket (CSV)",
                    data=_csv.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"ticket_{persona_liq}_{desde}_{hasta}.csv".replace(" ", "_"),
                    mime="text/csv",
                )

with tab_sucursales:
    # -------------------------------------------------------------
    # Balance de diferencias por sucursal: lo que falto y lo que sobro en
    # cada local (cortes y entregas de caja), sin lo ya autorizado, mas lo
    # autorizado por ajustes y lo que alguien repuso. Reusa cortes_acumulado
    # y saltos_para_acumulado (pestaña Cuadre): mismos filtros del sidebar.
    # -------------------------------------------------------------
    st.subheader("🏪 Balance de diferencias por sucursal")
    st.caption(
        "En el rango de fechas y locales filtrados. Faltantes y sobrantes son las diferencias "
        "de más de S/ 1 que siguen sin explicar (no incluyen lo '🔷 Autorizado'). "
        "Autorizado = retiros/ingresos registrados por administración en el periodo (con signo)."
    )
    incluir_entregas_suc = st.checkbox(
        "Incluir diferencias en entregas de caja", value=True, key="suc_incluir_entregas"
    )
    items_suc = sh.items_ticket(cortes_acumulado, saltos_para_acumulado, incluir_entregas_suc)
    if ajustes_df.empty:
        ajustes_suc = ajustes_df
    else:
        ajustes_suc = ajustes_df[
            (ajustes_df["fecha"] >= desde)
            & (ajustes_df["fecha"] <= hasta)
            & ajustes_df["local"].isin(locales_sel)
        ]

    filas_suc = []
    for _loc in locales_sel:
        _it = items_suc[items_suc["local"] == _loc] if not items_suc.empty else items_suc
        _dif = _it["diferencia"] if not _it.empty else pd.Series(dtype=float)
        _aj = ajustes_suc[ajustes_suc["local"] == _loc] if not ajustes_suc.empty else ajustes_suc
        _faltantes = float(abs(_dif[_dif < 0].sum()))
        _sobrantes = float(_dif[_dif > 0].sum())
        filas_suc.append(
            {
                "Local": _loc,
                "Cortes": int((cortes["local"] == _loc).sum()) if not cortes.empty else 0,
                "Ítems por revisar": int(len(_it)),
                "Faltantes (S/)": _faltantes,
                "Sobrantes (S/)": _sobrantes,
                "Neto sin explicar (S/)": _sobrantes - _faltantes,
                "Autorizado (S/)": float(_aj["monto"].sum()) if not _aj.empty else 0.0,
                "Repuesto (S/)": float(
                    _aj.loc[(_aj["monto"] > 0) & (_aj["repuso"] != ""), "monto"].sum()
                )
                if not _aj.empty
                else 0.0,
            }
        )

    if not filas_suc:
        st.caption("Selecciona al menos un local.")
    else:
        balance_suc = pd.DataFrame(filas_suc).sort_values("Neto sin explicar (S/)")
        total_suc = {
            "Local": "TOTAL",
            **{c: balance_suc[c].sum() for c in balance_suc.columns if c != "Local"},
        }
        st.dataframe(
            sh.arrow_safe(pd.concat([balance_suc, pd.DataFrame([total_suc])], ignore_index=True)),
            width="stretch",
            hide_index=True,
            column_config={
                c: st.column_config.NumberColumn(format="%.2f")
                for c in ["Faltantes (S/)", "Sobrantes (S/)", "Neto sin explicar (S/)",
                          "Autorizado (S/)", "Repuesto (S/)"]
            },
        )
        fig_suc = px.bar(
            balance_suc,
            x="Local",
            y="Neto sin explicar (S/)",
            color=balance_suc["Neto sin explicar (S/)"] < 0,
            color_discrete_map={True: "#E24B4A", False: "#639922"},
            labels={"color": "Faltó"},
        )
        fig_suc.update_layout(showlegend=False)
        st.plotly_chart(fig_suc, width="stretch")

        local_det = st.selectbox("Ver el detalle de una sucursal", ["—"] + balance_suc["Local"].tolist())
        if local_det != "—":
            det = items_suc[items_suc["local"] == local_det] if not items_suc.empty else items_suc
            if det.empty:
                st.success("Sin diferencias por revisar en esta sucursal.")
            else:
                st.dataframe(
                    sh.arrow_safe(
                        det.drop(columns=["local", "id_cierre"]).rename(
                            columns={"persona": "Persona", "tipo": "Tipo", "fecha": "Fecha",
                                     "detalle": "Detalle", "diferencia": "Diferencia (S/)",
                                     "observaciones": "Observaciones"}
                        ).sort_values("Fecha", ascending=False)
                    ),
                    width="stretch",
                    hide_index=True,
                    column_config={"Diferencia (S/)": st.column_config.NumberColumn(format="%+.2f")},
                )

    st.divider()
    st.subheader("📐 Política de descuento por sucursal")
    st.caption(
        "Primero la sucursal, después el reparto entre operadores: (1) pérdida neta del mes = "
        "faltantes − sobrantes, sin los ítems grandes; (2) se resta la franquicia (piso + tasa × "
        "operaciones de la sucursal); (3) lo que sobra se descuenta con un techo por sucursal; "
        "(4) el descuento se reparte entre los operadores según lo que le faltó a cada uno, y quien "
        "no tuvo faltantes no paga. Los ítems grandes se investigan aparte."
    )
    pp1, pp2, pp3, pp3b, pp4 = st.columns(5)
    pp1.number_input(
        "Franquicia: S/ por operación", min_value=0.0, value=POL_TASA_DEF, step=0.005,
        format="%.3f", key="pol_tasa",
    )
    pp2.number_input("Franquicia: piso (S/)", min_value=0.0, value=POL_PISO_DEF, step=1.0, key="pol_piso")
    pp3.number_input(
        "Techo por sucursal: agentes normales (S/)", min_value=0.0, value=POL_TOPE_NORMAL_DEF, step=1.0,
        key="pol_tope_normal",
    )
    pp3b.number_input(
        "Techo por sucursal: superagentes (S/)", min_value=0.0, value=POL_TOPE_SUPER_DEF, step=1.0,
        key="pol_tope_super",
    )
    pp4.number_input(
        "Ítem grande (S/): se investiga aparte", min_value=1.0, value=POL_GRANDE_DEF, step=5.0, key="pol_grande"
    )
    st.caption("Los valores vuelven a los acordados (S/ 0.01 por operación, techo S/ 22 en agentes normales y S/ 33 en superagentes, ítem grande S/ 40) al recargar la página.")

    if pol_suc.empty:
        st.caption("Sin datos para calcular la política en el rango seleccionado.")
    else:
        vista_pol = pol_suc.rename(
            columns={
                "local": "Local", "operaciones": "Operaciones", "faltantes": "Faltantes (S/)",
                "sobrantes": "Sobrantes (S/)", "perdida_neta": "Pérdida neta (S/)",
                "franquicia": "Franquicia (S/)", "exceso": "Pasa la franquicia (S/)",
                "descuento": "Descuento (S/)", "items_grandes": "Ítems grandes",
                "monto_grandes": "Monto ítems grandes (S/)", "tope": "Techo (S/)",
                "sobre_techo": "Pasa el techo: lo asume la empresa (S/)",
            }
        )
        total_pol = {"Local": "TOTAL", **{c: vista_pol[c].sum() for c in vista_pol.columns if c != "Local"}}
        total_pol["Techo (S/)"] = float("nan")  # sumar techos de distintas sucursales no significa nada
        st.dataframe(
            sh.arrow_safe(pd.concat([vista_pol, pd.DataFrame([total_pol])], ignore_index=True)),
            width="stretch",
            hide_index=True,
            column_config={
                c: st.column_config.NumberColumn(format="%.2f")
                for c in ["Faltantes (S/)", "Sobrantes (S/)", "Pérdida neta (S/)", "Franquicia (S/)",
                          "Pasa la franquicia (S/)", "Descuento (S/)", "Monto ítems grandes (S/)", "Techo (S/)",
                          "Pasa el techo: lo asume la empresa (S/)"]
            },
        )
        if pol_rep.empty:
            st.success("Ninguna sucursal supera su franquicia: no hay descuento por repartir.")
        else:
            st.markdown("**Reparto entre operadores**")
            st.dataframe(
                sh.arrow_safe(
                    pol_rep.assign(participacion=pol_rep["participacion"] * 100)
                    .sort_values(["local", "asignado"], ascending=[True, False])
                    .rename(
                        columns={"local": "Local", "persona": "Persona", "faltante": "Faltante (S/)",
                                 "participacion": "Participación (%)", "asignado": "Descuento asignado (S/)"}
                    )
                ),
                width="stretch",
                hide_index=True,
                column_config={
                    "Faltante (S/)": st.column_config.NumberColumn(format="%.2f"),
                    "Participación (%)": st.column_config.NumberColumn(format="%.1f"),
                    "Descuento asignado (S/)": st.column_config.NumberColumn(format="%.2f"),
                },
            )
        if not pol_grandes.empty:
            st.markdown("**Ítems grandes: investigar aparte (no entran al reparto)**")
            st.dataframe(
                sh.arrow_safe(
                    pol_grandes.drop(columns=["id_cierre"], errors="ignore").rename(
                        columns={"persona": "Persona", "tipo": "Tipo", "fecha": "Fecha", "local": "Local",
                                 "detalle": "Detalle", "diferencia": "Diferencia (S/)",
                                 "observaciones": "Observaciones"}
                    ).sort_values("Fecha", ascending=False)
                ),
                width="stretch",
                hide_index=True,
                column_config={"Diferencia (S/)": st.column_config.NumberColumn(format="%+.2f")},
            )
