"""
pages/10_Conformidad.py
------------------------
El PROPIO trabajador ve las diferencias que se le cargan y responde si esta conforme o no. Usa el mismo PIN de local que
Registro, Solicitudes e Historial; despues elige su nombre.

Que se le carga a cada persona (igual que en la Liquidacion): el CORTE, a quien abrio el turno; la ENTREGA de caja (entre un
Cierre y la siguiente Apertura), a quien cerro. Solo las diferencias rojas que administracion todavia no autorizo.

Tiene HORAS_PLAZO_CONFORMIDAD horas (48) desde que se detecta; pasado el plazo se considera NOTIFICADO (queda la constancia de que
se le aviso y no respondio). Su respuesta se guarda en la hoja Conformidades, igual que las que registra administracion; si NO esta
conforme, administracion recibe el aviso por Telegram.

Nunca se muestra el motivo ni quien autorizo un ajuste: eso es de administracion (y lo autorizado ni siquiera aparece aqui).
"""

import pandas as pd
import streamlit as st

import sheets_utils as sh

st.set_page_config(page_title="Mi conformidad - Agente BCP", page_icon="✍️")
sh.aplicar_estilo()
st.title("✍️ Mi conformidad")
st.caption(
    "Aquí ves las diferencias que se te cargan (el corte, a quien abrió; la entrega de caja, a quien cerró) y dices si estás "
    f"conforme. Tienes **{sh.HORAS_PLAZO_CONFORMIDAD} horas** desde que se detectan: pasado ese plazo se considera que quedaste "
    "notificado. Si no estás conforme, explica por qué."
)

if "conf_msg" in st.session_state:
    st.success(st.session_state.pop("conf_msg"))

local = sh.pedir_pin_de_local("Ingresa el PIN de tu local para ver y responder tus diferencias.")

col_local, col_salir = st.columns([4, 1])
col_local.success(f"Local: **{local}**")
sh.mostrar_nota_nps(local)
if col_salir.button("Cambiar de PIN"):
    st.session_state["local_autenticado"] = None
    st.rerun()

try:
    _propios, _otros = sh.personal_activo(local)
except Exception:
    _propios, _otros = [], []
if _propios or _otros:
    _etiquetas = {n: f"{n} ({loc})" for n, loc in _otros}
    persona = st.selectbox(
        "¿Quién eres?",
        list(_propios) + [n for n, _ in _otros],
        index=None,
        placeholder="Elige tu nombre",
        format_func=lambda x: _etiquetas.get(x, x),
        key="conf_persona",
    )
else:
    persona = st.text_input("¿Quién eres?", key="conf_persona_texto")
persona = (persona or "").strip()
if not persona:
    st.info("Elige tu nombre para ver tus diferencias.")
    st.stop()

try:
    pend = sh.conformidades_pendientes(sh.get_registros_df(), local, persona)
except Exception:
    st.warning("Google está ocupado y no se pudo leer tus diferencias. Recarga en un momento.")
    st.stop()

if pend.empty:
    st.success("No tienes diferencias cargadas en los últimos 60 días. ✅")
    st.stop()

ahora = sh.ahora_local().replace(tzinfo=None)
por_responder = pend[pend["situacion"] != sh.SITUACION_RESPONDIDA]
respondidas = pend[pend["situacion"] == sh.SITUACION_RESPONDIDA]

rechazadas = sh.rechazadas_actuales()

if por_responder.empty:
    st.success("Ya respondiste todas tus diferencias. ✅")
else:
    st.subheader(f"📌 Por responder ({len(por_responder)})")

for _, r in por_responder.iterrows():
    dif = float(r["diferencia"])
    vencida = r["situacion"] == sh.SITUACION_VENCIDA
    clave = f"{r['tipo']}_{r['id_cierre']}"
    with st.container(border=True):
        st.markdown(f"**{'⏰' if vencida else '🔴'} {r['tipo']} · {r['fecha']:%d/%m} · {'Faltan' if dif < 0 else 'Sobran'} S/ {abs(dif):,.2f}**")
        st.markdown(f"📌 Estado: **{sh.estado_decision(dif, False, (r['tipo'], str(r['id_cierre'])) in rechazadas)}**")
        st.caption(r["detalle"])
        if str(r["anotado"]).strip():
            st.text(f"📝 Lo que se anotó: {r['anotado']}")
        if vencida:
            st.caption(
                f"El plazo de {sh.HORAS_PLAZO_CONFORMIDAD} h venció el {r['plazo_hasta']:%d/%m %H:%M}: quedaste notificado, "
                "pero todavía puedes dejar tu respuesta."
            )
        else:
            quedan = sh.texto_espera(sh.minutos_entre(ahora, r["plazo_hasta"]))
            st.caption(f"⏳ Tienes hasta el {r['plazo_hasta']:%d/%m %H:%M} (quedan {quedan}).")
        with st.form(f"conf_form_{clave}"):
            comentario = st.text_input("Comentario (obligatorio si no estás conforme)", key=f"conf_com_{clave}")
            c1, c2 = st.columns(2)
            conforme = c1.form_submit_button("✅ Estoy conforme", type="primary", width="stretch")
            no_conforme = c2.form_submit_button("❌ No estoy conforme", width="stretch")
        if conforme or no_conforme:
            if no_conforme and not comentario.strip():
                st.error("Escribe por qué no estás conforme.")
            else:
                try:
                    sh.guardar_conformidad(
                        {
                            "tipo": r["tipo"],
                            "id_cierre": r["id_cierre"],
                            "local": local,
                            "fecha": r["fecha"].isoformat(),
                            "persona": persona,
                            "monto": dif,
                            "estado": "Aceptó" if conforme else "No aceptó",
                            "fecha_conformidad": sh.hoy_local().isoformat(),
                            "registrado_por": f"{persona} (desde la app)",
                            "nota": comentario.strip(),
                        }
                    )
                except Exception:
                    st.error("No se pudo guardar (Google está ocupado). Intenta de nuevo en un momento.")
                    st.stop()
                if no_conforme:
                    sh.notificar_telegram_en_segundo_plano(
                        "✍️ NO está conforme con una diferencia\n"
                        f"👤 {persona}\n🏪 {local} · {r['tipo']} · {r['fecha']:%d/%m}\n"
                        f"💸 {'Faltante' if dif < 0 else 'Sobrante'} S/ {abs(dif):,.2f}\n📝 {' '.join(comentario.split())}"
                    )
                st.session_state["conf_msg"] = "Gracias: tu respuesta quedó registrada." + (
                    " Administración ya fue avisada." if no_conforme else ""
                )
                st.rerun()

if not respondidas.empty:
    st.subheader("✅ Ya respondidas")
    tabla = pd.DataFrame(
        {
            "Fecha": [f"{f:%d/%m}" for f in respondidas["fecha"]],
            "Tipo": respondidas["tipo"],
            "Monto (S/)": respondidas["diferencia"],
            "Tu respuesta": respondidas["conformidad"],
            "Respondida": respondidas["fecha_conformidad"],
        }
    )
    st.dataframe(sh.arrow_safe(tabla), width="stretch", hide_index=True)
