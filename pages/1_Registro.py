"""
pages/1_Registro.py
--------------------
El formulario que usa el personal de tienda para registrar la APERTURA
o el CIERRE de caja del Agente BCP. Reemplaza al Google Form.

POR QUE NO USAMOS st.form AQUI: st.form agrupa varios campos y solo
recarga la pagina cuando se aprieta "Guardar" -- eso significaba que ni
el Total en vivo ni el cambio a "Cierre" se reflejaban mientras
escribias, porque Streamlit no se enteraba hasta el final. Al sacar
todo del form, CADA cambio recarga la pagina al instante y todo se ve
actualizado en tiempo real (el precio es que perdemos el "todo o nada"
de un formulario, pero para este caso no hace falta).

CONCEPTO NUEVO: como ya no hay clear_on_submit para vaciar los campos
solos, lo hacemos a mano con un truco comun en Streamlit -- un numero de
"version" en session_state que se le pega al nombre (key) de cada campo.
Cuando guardamos, subimos la version en 1: Streamlit ve que esos campos
ahora tienen un key distinto y los dibuja de cero (vacios), como si
fueran campos nuevos.

EL LOCAL YA NO SE ELIGE DE UNA LISTA: se identifica con el PIN del local
(ver sh.pedir_pin_de_local en sheets_utils.py). Asi un registro siempre
queda ligado a un local verificado por PIN, y no a lo que alguien haya
elegido (por error o a proposito) en un dropdown.
"""

import pandas as pd
import streamlit as st
from googleapiclient.errors import HttpError

import sheets_utils as sh

st.set_page_config(page_title="Registro - Agente BCP", page_icon="📝")
sh.aplicar_estilo()
st.title("📝 Registro de Apertura / Cierre")

if "mensaje_guardado" in st.session_state:
    _msg_guardado = st.session_state.pop("mensaje_guardado")
    st.toast(_msg_guardado, icon="✅")
    st.success(f"✅ {_msg_guardado}")

# Si el ultimo intento de guardar rompio la secuencia del turno (doble
# Apertura, o Cierre sin Apertura), sheets_utils.guardar_registro lanzo
# SecuenciaInvalida; lo mostramos aca arriba y dejamos el formulario tal
# cual para que la persona corrija el "Tipo".
if "error_secuencia" in st.session_state:
    st.error(st.session_state.pop("error_secuencia"))

if "form_version" not in st.session_state:
    st.session_state["form_version"] = 0
v = st.session_state["form_version"]  # sufijo de key para los campos que se limpian

local = sh.pedir_pin_de_local(
    "Ingresa el PIN de tu local para registrar la Apertura o el Cierre."
)

col_local, col_salir = st.columns([4, 1])
col_local.success(f"Local: **{local}**")
# Los registros se leen UNA vez (cacheado) y de ahi salen todas las pistas del
# formulario: antes cada pista leia la hoja por su cuenta y, al recargar justo
# despues de guardar, varias tiendas juntas pasaban el limite de lecturas de
# Google y la pagina quedaba con el formulario viejo (parecia no guardado).
try:
    registros_df = sh.get_registros_df()
    _lectura_ok = True
except Exception:
    registros_df = pd.DataFrame(columns=sh.COLUMNAS_REGISTROS)
    _lectura_ok = False
if not _lectura_ok:
    st.warning(
        "Google está ocupado y no se pudo leer el historial reciente: no verás las pistas de "
        "turno, pero puedes registrar igual (al guardar se vuelve a validar el turno)."
    )
sh.mostrar_nota_nps(local)
try:
    st.page_link("pages/8_Solicitudes.py", label="¿Te falta efectivo o saldo? Solicítalo aquí", icon="💵")
except Exception:
    pass  # solo es un atajo: si la pagina no esta registrada, el formulario sigue igual
try:
    st.page_link("pages/9_Soporte.py", label="¿Falla el internet, el cargador o el equipo? Repórtalo aquí", icon="🛠️")
except Exception:
    pass
if col_salir.button("Cambiar de PIN"):
    st.session_state["local_autenticado"] = None
    st.rerun()

fecha_hoy_iso = sh.hoy_local().isoformat()

if "turno_sel" not in st.session_state:
    # Primera vez que carga el formulario en esta sesion (recien entro con
    # el PIN, o recargo la pagina): adivinamos con que arrancar mirando lo
    # que YA esta abierto hoy en este local -- mas confiable que la hora
    # del reloj, porque dice exactamente lo que falta hacer. Si no hay
    # nada abierto en ningun turno, recien ahi usamos la hora como pista
    # para una Apertura nueva (antes del mediodia se asume Mañana).
    _est_manana_inicial = sh.estado_turno_df(registros_df, local, fecha_hoy_iso, "Mañana")
    _est_tarde_inicial = sh.estado_turno_df(registros_df, local, fecha_hoy_iso, "Tarde")
    if _est_manana_inicial["abierto"]:
        st.session_state["turno_sel"] = "Mañana"
        st.session_state["tipo_sel"] = "Cierre"
    elif _est_tarde_inicial["abierto"]:
        st.session_state["turno_sel"] = "Tarde"
        st.session_state["tipo_sel"] = "Cierre"
    else:
        st.session_state["turno_sel"] = "Mañana" if sh.ahora_local().hour < 13 else "Tarde"
        st.session_state["tipo_sel"] = "Apertura"

col2, col3 = st.columns(2)
with col2:
    # Cada local trabaja 2 turnos al dia, y cada turno tiene su propia
    # Apertura y Cierre (o sea, hasta 4 registros por local por dia).
    turno = st.radio("Turno", ["Mañana", "Tarde"], horizontal=True, key="turno_sel")
with col3:
    tipo = st.radio("Tipo de registro", ["Apertura", "Cierre"], horizontal=True, key="tipo_sel")

# El nombre se ELIGE de la lista del Personal (los de este local primero, y
# los de otros locales por si rotan), en vez de escribirlo: asi no aparecen
# variantes ("Ana", "Ana Maritza...") ni se confunden dos personas. Si la
# hoja Personal aun esta vacia, queda el campo de texto de siempre.
OTRA_PERSONA = "Otra persona (escribir el nombre)"
try:
    _propios, _otros = sh.personal_activo(local)
except Exception:
    _propios, _otros = [], []
usa_lista = bool(_propios or _otros)
_opciones_nombre = list(_propios) + [n for n, _ in _otros] + [OTRA_PERSONA]
_etiquetas_nombre = {n: f"{n} ({loc})" for n, loc in _otros}
if usa_lista:
    _sel_nombre = st.selectbox(
        "Nombre de quien registra",
        _opciones_nombre,
        index=None,
        placeholder="Elige tu nombre",
        format_func=lambda x: _etiquetas_nombre.get(x, x),
        key=f"nombre_sel_{v}",
    )
    if _sel_nombre == OTRA_PERSONA:
        nombre = st.text_input("Escribe tu nombre completo", key=f"nombre_otro_{v}")
    else:
        nombre = _sel_nombre or ""
else:
    nombre = st.text_input("Nombre de quien registra", key=f"nombre_{v}")

# Aviso: si a esta persona se le cargan diferencias que todavia no respondio (tiene 48 horas), se lo decimos al entrar.
if nombre.strip() and _lectura_ok:
    try:
        _pend_conf = sh.conformidades_pendientes(registros_df, local, nombre.strip())
        _n_pend_conf = int((_pend_conf["situacion"] != sh.SITUACION_RESPONDIDA).sum()) if not _pend_conf.empty else 0
    except Exception:
        _n_pend_conf = 0  # es solo un aviso: si Google esta ocupado, el formulario sigue igual
    if _n_pend_conf:
        st.warning(
            f"✍️ Tienes **{_n_pend_conf}** diferencia(s) cargada(s) a tu nombre sin responder. Tienes "
            f"{sh.HORAS_PLAZO_CONFORMIDAD} horas para decir si estás conforme."
        )
        try:
            st.page_link("pages/10_Conformidad.py", label="Responder en «Mi conformidad»", icon="✍️")
        except Exception:
            pass

# ---------------------------------------------------------------------
# Pista del estado del turno + control de "cierra otra persona"
#
# Miramos como esta el turno elegido (Mañana/Tarde de hoy en este local):
# si ya hay una Apertura sin cerrar, quien la hizo y a que hora. Con eso:
#  - si eligio "Apertura" pero el turno ya esta abierto -> aviso (y al
#    guardar se bloquea del todo en sheets_utils).
#  - si eligio "Cierre" pero no hay nada abierto -> aviso. Si el OTRO
#    turno (Mañana <-> Tarde) SI tiene algo abierto, se lo decimos directo
#    con un boton para cambiar de una -- esto es lo que le paso a Ana de
#    Colon: cerro pensando que era "Tarde" cuando lo abierto de verdad
#    seguia bajo "Mañana", y el aviso generico no la mandaba al turno
#    correcto.
#  - si eligio "Cierre" y el nombre no coincide con quien abrio -> se
#    ofrece corregir; si igual quiere cerrar con otro nombre, se le pide
#    un MOTIVO obligatorio. La diferencia del corte se le atribuye a
#    quien abrio (eso lo maneja cuadre.py).
# ---------------------------------------------------------------------
turno_correspondiente = "Tarde" if turno == "Mañana" else "Mañana"
est_turno = sh.estado_turno_df(registros_df, local, fecha_hoy_iso, turno)
est_otro_turno = sh.estado_turno_df(registros_df, local, fecha_hoy_iso, turno_correspondiente)
motivo_cierre_otro_nombre = ""


def _cambiar_seleccion(nuevo_turno, nuevo_tipo):
    st.session_state["turno_sel"] = nuevo_turno
    st.session_state["tipo_sel"] = nuevo_tipo


if tipo == "Apertura" and est_turno["abierto"]:
    ab = est_turno["apertura_abierta"]
    st.warning(
        f"⚠️ Este turno **ya tiene una Apertura sin cerrar** "
        f"({ab['nombre'] or 'alguien'}, {ab['hora'] or '--:--'}). No se puede "
        f"abrir de nuevo: cambia arriba a **Cierre** para cerrar ese corte."
    )
    st.button(
        "Cambiar a Cierre",
        on_click=_cambiar_seleccion,
        args=(turno, "Cierre"),
    )
elif tipo == "Apertura" and est_otro_turno["abierto"]:
    # No bloquea (puede ser normal tener los dos turnos abiertos a la vez
    # en algunos locales), pero avisa por si en realidad se le olvido
    # cerrar el otro antes de abrir uno nuevo.
    ab_otro = est_otro_turno["apertura_abierta"]
    st.info(
        f"ℹ️ El turno **{turno_correspondiente}** todavía tiene una Apertura "
        f"sin cerrar ({ab_otro['nombre'] or 'alguien'}, {ab_otro['hora'] or '--:--'}). "
        f"Si es la misma caja, seguramente falta cerrar eso antes de abrir uno nuevo."
    )
    st.button(
        f"Ir a cerrar «{turno_correspondiente}»",
        on_click=_cambiar_seleccion,
        args=(turno_correspondiente, "Cierre"),
    )

if tipo == "Cierre":
    if not est_turno["abierto"]:
        if est_otro_turno["abierto"]:
            ab_otro = est_otro_turno["apertura_abierta"]
            st.warning(
                f"⚠️ El turno **{turno}** no tiene nada abierto, pero **"
                f"{turno_correspondiente}** SÍ tiene una Apertura sin cerrar "
                f"({ab_otro['nombre'] or 'alguien'}, {ab_otro['hora'] or '--:--'}). "
                f"Seguramente es ese el que quieres cerrar."
            )
            st.button(
                f"Usar «{turno_correspondiente}»",
                on_click=_cambiar_seleccion,
                args=(turno_correspondiente, "Cierre"),
            )
        else:
            st.warning(
                "⚠️ Este turno **no tiene una Apertura abierta** para cerrar. "
                "Si te toca abrir, cambia arriba a **Apertura**."
            )
    else:
        ab = est_turno["apertura_abierta"]
        st.info(
            f"Vas a cerrar el corte que abrió **{ab['nombre'] or 'alguien'}** "
            f"a las {ab['hora'] or '--:--'}."
        )
        nombre_apertura = ab["nombre"]
        if nombre.strip() and nombre_apertura and nombre.strip().lower() != nombre_apertura.lower():
            st.warning(
                f"El corte lo abrió **{nombre_apertura}**, pero pusiste "
                f"**{nombre.strip()}**. Lo normal es que cierre la misma "
                f"persona que abrió."
            )

            def _usar_nombre_apertura():
                if not usa_lista:
                    st.session_state[f"nombre_{v}"] = nombre_apertura
                elif nombre_apertura in _opciones_nombre:
                    st.session_state[f"nombre_sel_{v}"] = nombre_apertura
                else:
                    st.session_state[f"nombre_sel_{v}"] = OTRA_PERSONA
                    st.session_state[f"nombre_otro_{v}"] = nombre_apertura

            st.button(f"Usar «{nombre_apertura}»", on_click=_usar_nombre_apertura)
            motivo_cierre_otro_nombre = st.text_area(
                "Motivo por el que cierra otra persona (obligatorio)",
                key=f"motivo_{v}",
                placeholder="Ej: la persona que abrió se retiró por una emergencia",
            )

# Meta de operaciones del turno: se muestra desde la APERTURA (para saber a que se
# apunta) y se compara en vivo al hacer el CIERRE.
try:
    _res_meta = sh.resumen_meta_turno(local, turno, registros_df if _lectura_ok else None)
except Exception:
    _res_meta = {"meta": 0, "previas": 0, "promedio": None, "n": 0}
if tipo == "Apertura" and _res_meta["meta"]:
    _extra = (
        f" En tus últimos {_res_meta['n']} turnos de {turno} hicieron en promedio "
        f"**{_res_meta['promedio']:.0f}**."
        if _res_meta["promedio"] is not None
        else ""
    )
    st.info(f"🎯 **Meta de hoy ({turno}): {_res_meta['meta']} operaciones.**{_extra}")

tarjeta = st.number_input("Monto en Tarjeta (S/)", min_value=0.0, step=10.0, key=f"tarjeta_{v}")

# Desglose de efectivo: en vez de subir una foto del "sello" con el
# conteo de billetes y monedas, se cuenta aqui mismo. En cada casilla se
# escribe el MONTO en soles que hay de esa denominacion (no la cantidad
# de billetes/monedas) -- por ejemplo, si hay 10 billetes de S/100, se
# escribe 1000. El total en efectivo es solo la suma de las casillas.
st.subheader("💵 Desglose de efectivo (billetes y monedas)")
st.caption(
    "Escribe el **monto en soles** que hay de cada denominacion (no la "
    "cantidad de billetes/monedas). Ejemplo: si tienes 10 billetes de "
    "S/ 100, escribe **1000** -- no 10."
)
cantidades = {}
columnas_denom = st.columns(3)

# sh.DENOMINACIONES viene ordenado de mayor a menor (200 -> 0.10). Para el
# CELULAR, donde Streamlit apila cada columna completa una tras otra (no
# fila por fila como en la web), hay que repartir los campos en 3 GRUPOS
# de tamaño fijo (no alternados de 1 en 1) para que, de moneda mas chica a
# billete mas grande, salgan en orden al leerlos de arriba a abajo en el
# celular: 0.10, 0.20, 0.50, 1, 2, 5, 10, 20, 50, 100, 200.
orden_ascendente = list(reversed(sh.DENOMINACIONES))
cantidad_total = len(orden_ascendente)
por_columna = -(-cantidad_total // 3)  # redondeo hacia arriba sin usar math.ceil

for indice, (etiqueta, columna, valor) in enumerate(orden_ascendente):
    columna_destino = columnas_denom[indice // por_columna]
    with columna_destino:
        cantidades[columna] = st.number_input(
            f"{etiqueta} (S/)", min_value=0.0, step=float(valor), key=f"denom_{columna}_{v}"
        )

efectivo = sum(cantidades.values())
total = efectivo + tarjeta

# Ahora si se puede mostrar en vivo: como ya no estamos dentro de un
# st.form, cada numero que escribes recarga la pagina y este metric se
# recalcula al instante.
st.metric("Total (efectivo + tarjeta)", f"S/ {total:,.2f}")

# Caja de emergencia (solo los locales que la manejan): monto fijo, aparte de la caja. Empieza vacia para que se cuente.
try:
    emergencia_debe = sh.get_caja_emergencia(local)
except Exception:
    emergencia_debe = 0.0  # al guardar se vuelve a validar
emergencia_contada, emergencia_detalle, dif_emergencia = None, "", None
if emergencia_debe > 0:
    st.subheader("🧰 Caja de emergencia")
    st.caption(
        f"Debe tener siempre **S/ {emergencia_debe:,.2f}**. Cuéntala aparte y **no la sumes** al efectivo de arriba."
    )
    emergencia_contada = st.number_input(
        "¿Cuánto hay en la caja de emergencia? (S/)", min_value=0.0, step=10.0, value=None,
        placeholder="Cuenta y escribe el monto", key=f"emergencia_{v}",
    )
    dif_emergencia = sh.diferencia_emergencia(emergencia_contada, emergencia_debe)
    if dif_emergencia == 0:
        st.success("✅ La caja de emergencia está completa.")
    elif dif_emergencia is not None:
        st.error(
            f"🚨 En la caja de emergencia **{'faltan' if dif_emergencia < 0 else 'sobran'} "
            f"S/ {abs(dif_emergencia):,.2f}**. Cuenta de nuevo; si sigue igual, explica qué pasó (es obligatorio)."
        )
        emergencia_detalle = st.text_area(
            "¿Qué pasó con la caja de emergencia?", key=f"emergencia_det_{v}",
            placeholder="Ej: se usaron S/ 200 para dar vuelto; lo autorizó el administrador",
        )

# ---------------------------------------------------------------------
# Justificacion OBLIGATORIA. Al CERRAR: si el Cierre no cuadra con la Apertura de su corte (mas de S/ 1). Al ABRIR: si lo que
# contaste no coincide con lo que dejo el ultimo Cierre (faltando O sobrando). En los dos casos no se puede guardar sin recontar,
# explicar que paso / que encontraste y (si fue un movimiento) quien lo autorizo; al abrir ademas va la foto del efectivo que
# contaste. Tambien se valida al guardar (sheets_utils.guardar_registro), asi que no se puede saltar.
# ---------------------------------------------------------------------
es_apertura = tipo == "Apertura"
dif_ref = None
_ref = None  # contra que se compara: la Apertura de este corte (al cerrar) o el ultimo Cierre (al abrir)
justif_recontado, justif_causa, justif_autorizo, justif_detalle = False, "", "", ""
foto_efectivo_contado = None
if total > 0:
    _ref = (
        sh.ultimo_cierre_df(registros_df, local)
        if es_apertura
        else sh.apertura_abierta_df(registros_df, local, sh.hoy_local(), turno)
    )
    if _ref is not None:
        dif_ref = round(total - float(_ref["total"]), 2)
hay_justif = sh.requiere_justificacion(dif_ref)
_mov = sh.RESOLUCION_MOVIMIENTO_ENTREGA if es_apertura else sh.CAUSA_MOVIMIENTO
if hay_justif:
    _cuanto = f"{'faltan' if dif_ref < 0 else 'sobran'} **S/ {abs(dif_ref):,.2f}**"
    if es_apertura:
        _hora_ref = pd.to_datetime(_ref["timestamp"]).strftime("%H:%M") if pd.notna(_ref["timestamp"]) else ""
        st.error(
            f"⚠️ Esta Apertura **no coincide** con el último Cierre ({_ref['nombre'] or 'alguien'}, {_ref['turno']}, "
            f"{_ref['fecha']:%d/%m} {_hora_ref}): {_cuanto} respecto de lo que dejó. Antes de guardar cuenta de nuevo y deja "
            "constancia de lo que encontraste (es obligatorio)."
        )
    else:
        st.error(
            f"⚠️ Este Cierre **no cuadra** con la Apertura de este corte: {_cuanto}. Antes de guardar tienes que "
            "justificarlo (es obligatorio)."
        )
    _ventana = sh.texto_ventana(
        _ref["timestamp"], sh.ahora_local().replace(tzinfo=None), "cerrado" if es_apertura else "abierto", "ahora"
    )
    if _ventana:
        st.caption(f"⏱ {_ventana}")
    _pista = sh.pista_diferencia(_ref, {**cantidades, "tarjeta": tarjeta, "total": total})
    if _pista:
        st.info(f"💡 {_pista}")
    try:  # pedidos de efectivo o saldo de este local dentro del tramo: otra posible explicacion
        for _sol in sh.solicitudes_en_ventana(
            sh.get_solicitudes_df(), local, _ref["timestamp"], sh.ahora_local().replace(tzinfo=None), dif_ref
        ):
            st.info(f"📨 {_sol}. Revisa si ese movimiento quedó completo.")
    except Exception:
        pass  # es solo una pista: si Google esta ocupado, el formulario sigue igual
    justif_recontado = st.checkbox("✅ Recontré todo el efectivo y la tarjeta", key=f"justif_recont_{v}")
    justif_causa = (
        st.selectbox(
            "¿Qué encontraste al contar?" if es_apertura else "¿Por qué crees que no cuadra?",
            sh.RESOLUCIONES_ENTREGA if es_apertura else sh.CAUSAS_DIFERENCIA,
            index=None,
            placeholder="Elige una opción",
            key=f"justif_causa_{v}",
        )
        or ""
    )
    if justif_causa == _mov:
        justif_autorizo = st.text_input("Nombre de quien autorizó el retiro o ingreso", key=f"justif_aut_{v}")
    justif_detalle = st.text_area(
        "Explica qué encontraste" if es_apertura else "Explica qué pasó",
        placeholder=(
            "Ej: faltaban dos billetes de 50 en la caja; lo recontamos con el personal de confianza"
            if es_apertura
            else "Ej: retiré S/ 200 para depositar en el banco; me lo pidió el administrador"
        ),
        key=f"justif_det_{v}",
    )
    if es_apertura:
        foto_efectivo_contado = st.file_uploader(
            "📷 Foto del efectivo que contaste (obligatoria por la diferencia)",
            type=["jpg", "jpeg", "png"],
            key=f"foto_efec_{v}",
        )
_detalle_justif = (
    sh.texto_detalle_justificacion(justif_detalle, justif_autorizo if justif_causa == _mov else "") if hay_justif else ""
)

num_operaciones = None
foto_voucher_saldo_inicial_tarjeta = None
foto_voucher_saldo_final_tarjeta = None
foto_voucher_nro_movimientos = None

if tipo == "Apertura":
    st.subheader("Fotos de Apertura (obligatorio)")
    foto_voucher_saldo_inicial_tarjeta = st.file_uploader(
        "Voucher de saldo INICIAL en Tarjeta", type=["jpg", "jpeg", "png"], key=f"foto_vi_{v}"
    )
else:
    num_operaciones = st.number_input(
        "Numero de Operaciones", min_value=0, step=1, key=f"num_op_{v}"
    )
    _meta_turno = _res_meta["meta"]
    if _meta_turno:
        _llevas = _res_meta["previas"] + int(num_operaciones or 0)
        _previas_txt = (
            f" (ya llevabas {_res_meta['previas']} de cortes anteriores de este turno)"
            if _res_meta["previas"]
            else ""
        )
        if _llevas >= _meta_turno:
            st.success(
                f"🎯 ¡Meta cumplida! Llevas **{_llevas}** de **{_meta_turno}** operaciones{_previas_txt}."
            )
        elif int(num_operaciones or 0) > 0:
            st.warning(
                f"🎯 Llevas **{_llevas}** de **{_meta_turno}** operaciones{_previas_txt}: "
                f"te faltan **{_meta_turno - _llevas}** para la meta del turno."
            )
        else:
            st.caption(f"🎯 Meta de tu local para el turno {turno}: **{_meta_turno}** operaciones.")
    st.subheader("Fotos de Cierre (obligatorio)")
    foto_voucher_saldo_final_tarjeta = st.file_uploader(
        "Voucher de saldo FINAL en Tarjeta", type=["jpg", "jpeg", "png"], key=f"foto_vf_{v}"
    )
    foto_voucher_nro_movimientos = st.file_uploader(
        "Voucher donde se vea el N° de movimientos", type=["jpg", "jpeg", "png"], key=f"foto_vm_{v}"
    )

observaciones = st.text_area(
    "Observaciones", placeholder="Obligatorio: escribe algo, aunque sea 'Sin novedad'", key=f"obs_{v}"
)

if "confirmar_registro" not in st.session_state:
    st.session_state["confirmar_registro"] = False

enviado = st.button(
    "Guardar registro",
    width="stretch",
    type="primary",
    disabled=st.session_state["confirmar_registro"],
)

if enviado:
    # AHORA TODOS LOS CAMPOS SON OBLIGATORIOS: juntamos todos los que
    # falten en una sola lista de errores, para que la persona vea de
    # una sola vez todo lo que le falta llenar (en vez de corregir uno,
    # volver a apretar Guardar, y recien enterarse del siguiente).
    errores = []
    if not nombre.strip():
        errores.append("Falta el nombre de quien registra.")
    if not observaciones.strip():
        errores.append("Las observaciones son obligatorias (escribe algo, aunque sea 'Sin novedad').")
    for etiqueta, columna, valor in sh.DENOMINACIONES:
        monto = cantidades[columna]
        if monto > 0:
            cociente = monto / valor
            if abs(cociente - round(cociente)) > 1e-6:
                errores.append(
                    f"'{etiqueta}': S/ {monto:,.2f} no es un múltiplo exacto de "
                    f"S/ {valor:g} -- revisa si escribiste bien el monto."
                )
    if tipo == "Apertura":
        if foto_voucher_saldo_inicial_tarjeta is None:
            errores.append("Falta la foto del voucher de saldo INICIAL en Tarjeta.")
        if est_turno["abierto"]:
            ab = est_turno["apertura_abierta"]
            errores.append(
                f"Este turno ya tiene una Apertura sin cerrar ({ab['nombre'] or 'alguien'}, "
                f"{ab['hora'] or '--:--'}). Cambia a «Cierre» para cerrar ese corte."
            )
    else:
        if foto_voucher_saldo_final_tarjeta is None:
            errores.append("Falta la foto del voucher de saldo FINAL en Tarjeta.")
        if foto_voucher_nro_movimientos is None:
            errores.append("Falta la foto del voucher con el N° de movimientos.")
        if not est_turno["abierto"]:
            if est_otro_turno["abierto"]:
                ab_otro = est_otro_turno["apertura_abierta"]
                errores.append(
                    f"El turno «{turno}» no tiene nada abierto, pero «{turno_correspondiente}» "
                    f"SÍ tiene una Apertura sin cerrar ({ab_otro['nombre'] or 'alguien'}, "
                    f"{ab_otro['hora'] or '--:--'}). Cambia el Turno arriba a «{turno_correspondiente}»."
                )
            else:
                errores.append(
                    "Este turno no tiene una Apertura abierta para cerrar. "
                    "Cambia a «Apertura» si te toca abrir."
                )
        else:
            nombre_apertura = est_turno["apertura_abierta"]["nombre"]
            if (
                nombre.strip()
                and nombre_apertura
                and nombre.strip().lower() != nombre_apertura.lower()
                and not motivo_cierre_otro_nombre.strip()
            ):
                errores.append(
                    f"El corte lo abrió {nombre_apertura}. Si va a cerrar otra "
                    f"persona, escribe el motivo (o usa el botón «Usar «{nombre_apertura}»»)."
                )

    errores.extend(sh.validar_emergencia(emergencia_contada, emergencia_debe, emergencia_detalle))

    if hay_justif:
        if es_apertura:
            errores.extend(
                sh.validar_recepcion(
                    dif_ref, justif_recontado, justif_causa, justif_detalle, foto_efectivo_contado is not None, justif_autorizo
                )
            )
        else:
            errores.extend(
                sh.validar_justificacion(dif_ref, justif_recontado, justif_causa, justif_detalle, justif_autorizo)
            )

    if errores:
        for error_texto in errores:
            st.error(error_texto)
        st.stop()

    # Todo esta llenado correctamente: en vez de guardar de una, abrimos
    # una ventana de confirmacion con un resumen -- asi la persona revisa
    # que no se le paso ningun numero o foto antes de que quede grabado
    # de verdad en la hoja.
    st.session_state["confirmar_registro"] = True
    st.rerun()


@st.dialog("¿Confirmar registro?")
def _dialogo_confirmar_registro():
    # Si es Apertura, comparamos contra el ULTIMO Cierre de este local
    # (el mismo "salto" que revisa Continuidad en el Dashboard) ANTES de
    # guardar -- asi quien abre ve enseguida si algo no cuadra, en vez de
    # enterarse recien cuando alguien lo revise despues. Solo AVISA: no
    # bloquea el guardado, porque a veces la diferencia es real (un
    # retiro autorizado por administración).
    if tipo == "Apertura":
        _cierres_local = registros_df
        _cierres_local = _cierres_local[
            (_cierres_local["local"] == local) & (_cierres_local["tipo"] == "Cierre")
        ].sort_values("timestamp")
        if not _cierres_local.empty:
            _ultimo_cierre = _cierres_local.iloc[-1]
            _hora_cierre = ""
            if pd.notna(_ultimo_cierre.get("timestamp")):
                _hora_cierre = pd.to_datetime(_ultimo_cierre["timestamp"]).strftime("%H:%M")
            _ref_cierre = (
                f"{_ultimo_cierre['turno']}, {_ultimo_cierre['nombre'] or 'alguien'}, "
                f"{_ultimo_cierre['fecha']} {_hora_cierre}"
            )
            _dif_total = total - float(_ultimo_cierre["total"])
            if abs(_dif_total) <= sh.UMBRAL_VERDE:
                st.success(f"✅ Coincide con el último Cierre ({_ref_cierre}).")
            else:
                st.warning(
                    f"⚠️ No coincide con el último Cierre ({_ref_cierre}): fue "
                    f"S/ {float(_ultimo_cierre['total']):,.2f}, esta Apertura es "
                    f"S/ {total:,.2f} — diferencia de S/ {_dif_total:+,.2f}."
                )
                _filas_comp = []
                for etiqueta, col, valor_d in sh.DENOMINACIONES:
                    _v_cierre = pd.to_numeric(_ultimo_cierre.get(col), errors="coerce")
                    _v_cierre = 0.0 if pd.isna(_v_cierre) else float(_v_cierre)
                    _v_apertura = float(cantidades.get(col, 0.0))
                    _filas_comp.append(
                        {
                            "Campo": f"S/ {valor_d:g}",
                            "Cierre anterior": _v_cierre,
                            "Esta Apertura": _v_apertura,
                            "Diferencia": _v_apertura - _v_cierre,
                        }
                    )
                _tarjeta_cierre = pd.to_numeric(_ultimo_cierre.get("tarjeta"), errors="coerce")
                _tarjeta_cierre = 0.0 if pd.isna(_tarjeta_cierre) else float(_tarjeta_cierre)
                _filas_comp.append(
                    {
                        "Campo": "Tarjeta",
                        "Cierre anterior": _tarjeta_cierre,
                        "Esta Apertura": tarjeta,
                        "Diferencia": tarjeta - _tarjeta_cierre,
                    }
                )
                _filas_comp.append(
                    {
                        "Campo": "Total",
                        "Cierre anterior": float(_ultimo_cierre["total"]),
                        "Esta Apertura": total,
                        "Diferencia": _dif_total,
                    }
                )
                with st.expander("Ver comparación por denominación", expanded=True):
                    st.dataframe(
                        sh.arrow_safe(pd.DataFrame(_filas_comp)),
                        width="stretch",
                        hide_index=True,
                    )

    # Si es Cierre, comparamos contra la Apertura de ESTE MISMO corte (lo
    # que revisa Cuadre por turno en el Dashboard/Historial) -- mismo
    # motivo: que quien cierra vea al instante si el corte no cuadró, en
    # vez de enterarse despues. Tampoco bloquea el guardado.
    elif tipo == "Cierre":
        _aperturas_corte = registros_df
        _aperturas_corte = _aperturas_corte[
            (_aperturas_corte["local"] == local)
            & (_aperturas_corte["fecha"] == sh.hoy_local())
            & (_aperturas_corte["turno"] == turno)
            & (_aperturas_corte["tipo"] == "Apertura")
        ].sort_values("timestamp")
        if not _aperturas_corte.empty:
            _apertura_corte = _aperturas_corte.iloc[-1]
            _hora_apertura = ""
            if pd.notna(_apertura_corte.get("timestamp")):
                _hora_apertura = pd.to_datetime(_apertura_corte["timestamp"]).strftime("%H:%M")
            _ref_apertura = (
                f"{_apertura_corte['nombre'] or 'alguien'}, {_hora_apertura}"
            )
            _dif_corte = total - float(_apertura_corte["total"])
            if abs(_dif_corte) <= sh.UMBRAL_VERDE:
                st.success(f"✅ Cuadra con la Apertura de este corte ({_ref_apertura}).")
            else:
                st.warning(
                    f"⚠️ No cuadra con la Apertura de este corte ({_ref_apertura}): fue "
                    f"S/ {float(_apertura_corte['total']):,.2f}, este Cierre es "
                    f"S/ {total:,.2f} — diferencia de S/ {_dif_corte:+,.2f}."
                )
                _filas_comp = []
                for etiqueta, col, valor_d in sh.DENOMINACIONES:
                    _v_apertura = pd.to_numeric(_apertura_corte.get(col), errors="coerce")
                    _v_apertura = 0.0 if pd.isna(_v_apertura) else float(_v_apertura)
                    _v_cierre = float(cantidades.get(col, 0.0))
                    _filas_comp.append(
                        {
                            "Campo": f"S/ {valor_d:g}",
                            "Apertura del corte": _v_apertura,
                            "Este Cierre": _v_cierre,
                            "Diferencia": _v_cierre - _v_apertura,
                        }
                    )
                _tarjeta_apertura = pd.to_numeric(_apertura_corte.get("tarjeta"), errors="coerce")
                _tarjeta_apertura = 0.0 if pd.isna(_tarjeta_apertura) else float(_tarjeta_apertura)
                _filas_comp.append(
                    {
                        "Campo": "Tarjeta",
                        "Apertura del corte": _tarjeta_apertura,
                        "Este Cierre": tarjeta,
                        "Diferencia": tarjeta - _tarjeta_apertura,
                    }
                )
                _filas_comp.append(
                    {
                        "Campo": "Total",
                        "Apertura del corte": float(_apertura_corte["total"]),
                        "Este Cierre": total,
                        "Diferencia": _dif_corte,
                    }
                )
                with st.expander("Ver comparación por denominación", expanded=True):
                    st.dataframe(
                        sh.arrow_safe(pd.DataFrame(_filas_comp)),
                        width="stretch",
                        hide_index=True,
                    )

    st.divider()

    _linea_meta = ""
    if tipo == "Cierre" and _res_meta["meta"]:
        _total_turno = _res_meta["previas"] + int(num_operaciones or 0)
        _estado_meta = (
            "✅ cumplida"
            if _total_turno >= _res_meta["meta"]
            else f"faltan {_res_meta['meta'] - _total_turno}"
        )
        _linea_meta = f"- **Meta del turno:** {_res_meta['meta']} · {_estado_meta}"

    _linea_justif = (
        f"- **Diferencia justificada:** S/ {dif_ref:+,.2f} · {justif_causa} — {_detalle_justif}" if hay_justif else ""
    )
    _linea_emergencia = ""
    if dif_emergencia is not None:
        _linea_emergencia = f"- **Caja de emergencia (aparte):** S/ {emergencia_contada:,.2f} · " + (
            f"🚨 diferencia S/ {dif_emergencia:+,.2f}" if dif_emergencia else "✅ completa"
        )
    st.write(f"Vas a guardar un registro de **{tipo}** del turno **{turno}** en **{local}**:")
    st.markdown(
        f"""
- **Nombre:** {nombre.strip()}
- **Efectivo contado:** S/ {efectivo:,.2f}
- **Tarjeta:** S/ {tarjeta:,.2f}
- **Total:** S/ {total:,.2f}
{_linea_emergencia}
{f"- **N° de operaciones:** {num_operaciones}" if tipo == "Cierre" else ""}
{_linea_meta}
- **Observaciones:** {observaciones.strip()}
{_linea_justif}
"""
    )

    fotos = [
        ("Voucher saldo inicial", foto_voucher_saldo_inicial_tarjeta),
        ("Voucher saldo final", foto_voucher_saldo_final_tarjeta),
        ("Voucher N° movimientos", foto_voucher_nro_movimientos),
        ("Efectivo contado", foto_efectivo_contado),
    ]
    fotos_adjuntas = [(etiqueta, archivo) for etiqueta, archivo in fotos if archivo is not None]
    if fotos_adjuntas:
        st.write("**Fotos adjuntas:**")
        columnas_fotos = st.columns(len(fotos_adjuntas))
        for columna, (etiqueta, archivo) in zip(columnas_fotos, fotos_adjuntas):
            with columna:
                sh.mostrar_imagen(archivo, ancho_px=120, caption=etiqueta)

    st.divider()
    col_confirmar, col_cancelar = st.columns(2)
    confirmar = col_confirmar.button("✅ Sí, guardar", type="primary", width="stretch")
    cancelar = col_cancelar.button("✏️ Volver a editar", width="stretch")

    if cancelar:
        st.session_state["confirmar_registro"] = False
        st.rerun()

    if confirmar:
        # Si el internet/wifi de la tienda se corta justo mientras se sube
        # una foto, sheets_utils.py ya reintenta un par de veces solo. Pero
        # si aun asi falla (por ejemplo, se cayo del todo la wifi), en vez
        # de mostrar la pantalla roja de error de Streamlit (que asusta y
        # hace pensar que se perdio todo lo escrito), atrapamos el error
        # aqui: mostramos un aviso claro y NO tocamos los campos, para que
        # la persona solo tenga que volver a apretar "Sí, guardar" cuando
        # la conexion vuelva -- sin volver a contar el efectivo.
        try:
            with st.spinner("Guardando registro y subiendo fotos..."):
                ahora = sh.ahora_local()
                prefijo = f"{local}_{turno}_{tipo}_{ahora:%Y%m%d_%H%M%S}"

                def _extension(archivo):
                    nombre_original = archivo.name
                    return nombre_original[nombre_original.rfind(".") :] if "." in nombre_original else ""

                def _subir(archivo, sufijo):
                    if archivo is None:
                        return ""
                    return sh.subir_foto(archivo, f"{prefijo}_{sufijo}{_extension(archivo)}")

                datos = {
                    "id": sh.nuevo_id(),
                    # timestamp sin el sufijo de zona (-05:00), para que
                    # tenga el mismo formato que las filas ya guardadas.
                    "timestamp": ahora.replace(tzinfo=None).isoformat(timespec="seconds"),
                    "fecha": ahora.date().isoformat(),
                    "local": local,
                    "turno": turno,
                    "tipo": tipo,
                    "nombre": nombre.strip(),
                    **cantidades,
                    "efectivo": efectivo,
                    "tarjeta": tarjeta,
                    "total": total,
                    "num_operaciones": num_operaciones if num_operaciones is not None else "",
                    "observaciones": observaciones.strip(),
                    "foto_voucher_saldo_inicial_tarjeta": _subir(
                        foto_voucher_saldo_inicial_tarjeta, "voucher_inicial"
                    ),
                    "foto_voucher_saldo_final_tarjeta": _subir(
                        foto_voucher_saldo_final_tarjeta, "voucher_final"
                    ),
                    "foto_voucher_nro_movimientos": _subir(
                        foto_voucher_nro_movimientos, "voucher_movimientos"
                    ),
                    "emergencia_contada": "" if emergencia_contada is None else emergencia_contada,
                    "emergencia_detalle": " ".join(emergencia_detalle.split()),
                    "motivo_cierre_otro_nombre": (
                        motivo_cierre_otro_nombre.strip() if tipo == "Cierre" else ""
                    ),
                    "causa_diferencia": justif_causa if hay_justif else "",
                    "detalle_diferencia": _detalle_justif,
                    "recontado": "Sí" if (hay_justif and justif_recontado) else "",
                    "dif_al_cerrar": dif_ref if (not es_apertura and dif_ref is not None) else "",
                    "dif_al_abrir": dif_ref if (es_apertura and dif_ref is not None) else "",
                    "foto_efectivo_contado": _subir(foto_efectivo_contado, "efectivo_contado") if hay_justif else "",
                }
                sh.guardar_registro(datos)
        except sh.JustificacionRequerida as error:
            # El servidor vio algo distinto a lo que mostraba la pantalla (por ejemplo, otra persona abrio un corte
            # mientras tanto): se vuelve a mirar y se pide lo que falta.
            st.session_state["confirmar_registro"] = False
            sh.get_registros_df.clear()
            st.error(str(error))
            st.stop()
        except sh.SecuenciaInvalida as error:
            # Otra persona registro algo en este turno entre que abriste el
            # formulario y le diste a guardar (o el "Tipo" quedo mal). No es
            # un problema de conexion: cerramos el dialogo y mostramos el
            # motivo arriba para que corrija el "Tipo".
            st.session_state["confirmar_registro"] = False
            st.session_state["error_secuencia"] = str(error)
            st.rerun()
        except ValueError as error:
            # Foto subida incompleta (se corto la conexion). Hay que volver
            # a adjuntarla, no solo reintentar.
            st.session_state["confirmar_registro"] = False
            st.error(str(error))
            st.stop()
        except HttpError as error:
            # Google respondio con un rechazo estructurado (404/403/etc),
            # no un corte de red -- casi siempre es la carpeta de Drive mal
            # configurada (drive_folder_id) o sin permisos. Reintentar no
            # arregla esto: hay que avisarle a administracion.
            st.session_state["confirmar_registro"] = False
            st.error(
                "No se pudo guardar: hay un problema de configuración de "
                "Google Drive (no es tu conexión ni tu wifi). Avisa a "
                "administración -- nada de lo que escribiste se perdió."
            )
            st.caption(f"Detalle tecnico: {error}")
            st.stop()
        except Exception as error:
            st.error(
                "No se pudo guardar: parece que se corto la conexion a "
                "internet mientras se subia una foto. Nada de lo que "
                "escribiste se perdio -- revisa tu wifi/datos y vuelve a "
                "apretar 'Sí, guardar'."
            )
            st.caption(f"Detalle tecnico: {error}")
            st.stop()

        # Subimos la "version" para que nombre, tarjeta, denominaciones,
        # num_operaciones, fotos y observaciones se dibujen de cero (vacios)
        # en la proxima recarga. Local/Turno/Tipo NO se limpian a proposito:
        # es comun registrar varios movimientos seguidos del mismo local.
        st.session_state["confirmar_registro"] = False
        st.session_state["form_version"] += 1
        st.session_state["mensaje_guardado"] = (
            f"{tipo} de turno {turno} de {local} guardada correctamente."
        )
        st.rerun()


if st.session_state["confirmar_registro"]:
    _dialogo_confirmar_registro()
