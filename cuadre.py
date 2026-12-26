"""
cuadre.py
----------
Logica del "cuadre por turno" del Agente BCP.

MODELO DE TURNO (con cierres parciales)
--------------------------------------
Un turno = local + fecha + Mañana/Tarde. Durante el turno puede haber
VARIOS cortes: la persona cierra la caja (cuenta todo), a veces se retira
o se ingresa efectivo a proposito, y se vuelve a abrir. Cada par
Apertura -> Cierre es un CORTE.

- La secuencia normal alterna Apertura, Cierre, Apertura, Cierre... y
  SIEMPRE termina en Cierre.
- La MISMA persona abre y cierra su corte. Si el Cierre quedo a nombre de
  otra persona, se registra igual (con un motivo), pero la diferencia del
  corte se le atribuye SIEMPRE a quien ABRIO.
- Diferencia de un corte = total del Cierre - total de la Apertura.
- Lo que cambie ENTRE el Cierre de un corte y la Apertura del siguiente
  (un retiro o un ingreso hechos a proposito) NO es descuadre: cada corte
  se mide solo contra su propia Apertura, asi que ese movimiento no
  ensucia el calculo.

Este archivo NO importa streamlit ni gspread (para poder probarlo con
pytest sin credenciales). sheets_utils.py lo re-exporta, asi que el resto
de la app lo usa como sh.calcular_cortes(...), sh.resumen_turnos(...), etc.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

import pandas as pd

# ---------------------------------------------------------------------
# UMBRAL DEL SEMAFORO (por corte): punto de partida razonable, no una
# regla fija. Es binario a proposito (sin un estado intermedio "revisar")
# -- o cuadra dentro de redondeos normales, o hay que mirarlo.
# ---------------------------------------------------------------------
UMBRAL_VERDE = 1.0  # 0 a S/1: cuadrado (redondeos normales); mas de S/1: diferencia

ESTADO_CUADRADO = "✅ Cuadrado"
ESTADO_GRANDE = "🔴 Diferencia"
ESTADO_ABIERTO = "⏳ Apertura sin Cierre"
ESTADO_CIERRE_SUELTO = "⚠️ Cierre sin Apertura"
ESTADO_NOMBRE_DISTINTO = "⚠️ Cerró otro nombre"
ESTADO_SECUENCIA = "⚠️ Revisar secuencia"

# Estados para calcular_saltos() (ver mas abajo): mismo umbral binario,
# etiquetas propias porque ahi no se habla de "cortes" sino de la
# continuidad del fondo entre un Cierre y la Apertura que le sigue.
ESTADO_SALTO_COINCIDE = "✅ Coincide"
ESTADO_SALTO_DIFERENCIA = "🔴 Diferencia"

COLUMNAS_CORTE = [
    "corte",
    "nombre",  # a quien se le atribuye: SIEMPRE quien abrio
    "nombre_cierre",  # quien registro el Cierre (puede ser otro)
    "hora_apertura",
    "hora_cierre",
    "apertura",
    "cierre",
    "diferencia",
    "diferencia_fmt",
    "estado",
    "motivo",  # motivo por el que cerro otra persona, si aplica
    "observaciones",  # lo que escribieron en Apertura y/o Cierre de este corte
    "id_apertura",  # id del registro de Apertura (para cruzar con la hoja)
    "id_cierre",  # id del registro de Cierre
]

COLUMNAS_RESUMEN = ["n_cortes", "nombres", "diferencia", "diferencia_fmt", "estado", "observaciones"]

COLUMNAS_PERSONA = ["nombre", "n_cortes", "diferencia", "diferencia_fmt", "descuadre_abs"]

COLUMNAS_SALTO_PERSONA = ["nombre", "n_saltos", "diferencia_saltos", "diferencia_saltos_fmt"]

COLUMNAS_SALTO = [
    "local",
    "tipo_salto",  # "Mismo turno" / "Entre turnos" / "Entre días"
    "fecha_cierre",
    "turno_cierre",
    "nombre_cierre",
    "hora_cierre",
    "fecha_apertura",
    "turno_apertura",
    "nombre_apertura",
    "hora_apertura",
    "cierre",
    "apertura",
    "diferencia",
    "diferencia_fmt",
    "estado",
    "id_cierre",  # clave unica del salto: un Cierre solo tiene UNA siguiente Apertura
    "id_apertura",
    "recepcion",  # lo que dijo quien ABRIO al recibir la caja cuando no coincidia (vacio si coincidia)
]


def _semaforo(diferencia: float) -> str:
    d = abs(diferencia)
    if d <= UMBRAL_VERDE:
        return ESTADO_CUADRADO
    return ESTADO_GRANDE


def _fmt(x) -> str:
    return f"{x:+,.2f}" if pd.notna(x) else ""


def _hora(reg) -> str:
    if reg is None:
        return ""
    ts = pd.to_datetime(reg.get("timestamp"), errors="coerce")
    return "" if pd.isna(ts) else ts.strftime("%H:%M")


def _total(reg):
    if reg is None:
        return pd.NA
    valor = pd.to_numeric(reg.get("total"), errors="coerce")
    return pd.NA if pd.isna(valor) else float(valor)


def _nombre(reg) -> str:
    return "" if reg is None else str(reg.get("nombre", "")).strip()


def _fila_corte(contexto: dict, numero: int, apertura, cierre, estado_forzado) -> dict:
    ap_total = _total(apertura)
    ci_total = _total(cierre)
    nombre_ap = _nombre(apertura)
    nombre_ci = _nombre(cierre)
    motivo = ""
    if cierre is not None:
        motivo = str(cierre.get("motivo_cierre_otro_nombre", "") or "").strip()

    # Observaciones que se hayan escrito en la Apertura y/o el Cierre de
    # este corte -- util para ver, sin salir de esta tabla, si alguien ya
    # dejo anotado el motivo de una diferencia (p. ej. "retiro para pago
    # de letra").
    obs_apertura = str(apertura.get("observaciones", "") or "").strip() if apertura is not None else ""
    obs_cierre = str(cierre.get("observaciones", "") or "").strip() if cierre is not None else ""
    partes_obs = []
    if obs_apertura:
        partes_obs.append(f"Apertura: {obs_apertura}")
    if obs_cierre:
        partes_obs.append(f"Cierre: {obs_cierre}")
    # La causa que escribio quien cerro cuando el corte no cuadraba (ver justificacion obligatoria, mas abajo).
    causa_cierre = _una_linea(cierre.get("causa_diferencia", "")) if cierre is not None else ""
    if causa_cierre:
        detalle_cierre = _una_linea(cierre.get("detalle_diferencia", ""))
        partes_obs.append(f"Causa: {causa_cierre}" + (f" — {detalle_cierre}" if detalle_cierre else ""))
    observaciones = " | ".join(partes_obs)

    if pd.notna(ap_total) and pd.notna(ci_total):
        diferencia = ci_total - ap_total
        if nombre_ap and nombre_ci and nombre_ap.lower() != nombre_ci.lower():
            estado = ESTADO_NOMBRE_DISTINTO
        else:
            estado = _semaforo(diferencia)
    else:
        diferencia = pd.NA
        estado = estado_forzado or ESTADO_ABIERTO

    fila = dict(contexto)
    fila.update(
        {
            "corte": numero,
            # Atribucion: SIEMPRE quien abrio. Si no hay Apertura (Cierre
            # suelto), cae al nombre del Cierre para no perderlo.
            "nombre": nombre_ap or nombre_ci,
            "nombre_cierre": nombre_ci,
            "hora_apertura": _hora(apertura),
            "hora_cierre": _hora(cierre),
            "apertura": ap_total,
            "cierre": ci_total,
            "diferencia": diferencia,
            "diferencia_fmt": _fmt(diferencia),
            "estado": estado,
            "motivo": motivo,
            "observaciones": observaciones,
            "id_apertura": "" if apertura is None else str(apertura.get("id", "")),
            "id_cierre": "" if cierre is None else str(cierre.get("id", "")),
        }
    )
    return fila


def _cortes_de_un_turno(grupo: pd.DataFrame, contexto: dict) -> list[dict]:
    """Recorre los registros de UN turno (ya ordenados por hora) y arma la
    lista de cortes, emparejando cada Apertura con su Cierre."""
    cortes: list[dict] = []
    numero = 0
    apertura_abierta = None

    for _, reg in grupo.iterrows():
        tipo = str(reg.get("tipo", "")).strip()
        if tipo == "Apertura":
            if apertura_abierta is not None:
                # Dos Aperturas seguidas sin Cierre en medio: la anterior
                # queda como corte abierto (anomalia).
                numero += 1
                cortes.append(
                    _fila_corte(contexto, numero, apertura_abierta, None, ESTADO_ABIERTO)
                )
            apertura_abierta = reg
        elif tipo == "Cierre":
            numero += 1
            if apertura_abierta is None:
                cortes.append(
                    _fila_corte(contexto, numero, None, reg, ESTADO_CIERRE_SUELTO)
                )
            else:
                cortes.append(_fila_corte(contexto, numero, apertura_abierta, reg, None))
                apertura_abierta = None

    if apertura_abierta is not None:
        numero += 1
        cortes.append(
            _fila_corte(contexto, numero, apertura_abierta, None, ESTADO_ABIERTO)
        )

    return cortes


def calcular_cortes(df: pd.DataFrame, columnas_indice: list[str]) -> pd.DataFrame:
    """
    Recibe registros (una fila por Apertura o Cierre) y devuelve UNA FILA
    POR CORTE, con la diferencia y el semaforo de cada corte.

    `columnas_indice` define como se agrupan los turnos:
    ["local","fecha","turno"] para el Dashboard (todos los locales) o
    ["fecha","turno"] para el Historial de un local.

    Columnas del resultado: columnas_indice + COLUMNAS_CORTE.
    """
    columnas_salida = list(columnas_indice) + COLUMNAS_CORTE
    if df is None or df.empty:
        return pd.DataFrame(columns=columnas_salida)

    faltan = (set(columnas_indice) | {"tipo", "total", "nombre"}) - set(df.columns)
    if faltan:
        raise KeyError(f"Faltan columnas para el cuadre: {sorted(faltan)}")

    trabajo = df.copy().reset_index(drop=True)
    # Orden cronologico dentro de cada turno. Si falta timestamp (datos
    # viejos), se conserva el orden en que venian las filas.
    if "timestamp" in trabajo.columns:
        trabajo["_ts"] = pd.to_datetime(trabajo["timestamp"], errors="coerce")
    else:
        trabajo["_ts"] = pd.NaT
    trabajo["_orden"] = range(len(trabajo))
    trabajo = trabajo.sort_values(["_ts", "_orden"], kind="stable")

    filas: list[dict] = []
    for claves, grupo in trabajo.groupby(columnas_indice, dropna=False, sort=False):
        if not isinstance(claves, tuple):
            claves = (claves,)
        contexto = dict(zip(columnas_indice, claves))
        filas.extend(_cortes_de_un_turno(grupo, contexto))

    salida = pd.DataFrame(filas, columns=columnas_salida)
    return _tipos_seguros(salida, columnas_indice)


def _tipos_seguros(df: pd.DataFrame, columnas_indice: list[str]) -> pd.DataFrame:
    """Deja las columnas con tipos limpios: numeros como float/int (con
    NaN, nunca pd.NA en columnas 'object'), y todo lo demas como texto.

    POR QUE: si 'apertura'/'cierre'/'diferencia' quedan como columna
    'object' con floats y pd.NA mezclados (pasa cuando a un corte le
    falta la Apertura o el Cierre), st.dataframe al convertir a Arrow
    puede tirar el proceso entero (Segmentation fault) en pyarrow. Con
    dtypes limpios esa conversion es trivial y segura.
    """
    if df.empty:
        return df
    for col in ["apertura", "cierre", "diferencia"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["corte"] = pd.to_numeric(df["corte"], errors="coerce").fillna(0).astype(int)
    for col in df.columns:
        if col in columnas_indice or col in {"apertura", "cierre", "diferencia", "corte"}:
            continue
        df[col] = df[col].fillna("").astype(str).replace({"nan": "", "None": ""})
    return df


def _estado_turno(estados: set[str]) -> str:
    """El estado que se muestra para el turno completo, tomando lo mas
    urgente de sus cortes."""
    if {ESTADO_ABIERTO, ESTADO_CIERRE_SUELTO} & estados:
        return ESTADO_SECUENCIA
    if ESTADO_NOMBRE_DISTINTO in estados:
        return ESTADO_NOMBRE_DISTINTO
    if ESTADO_GRANDE in estados:
        return ESTADO_GRANDE
    return ESTADO_CUADRADO


def resumen_turnos(cortes: pd.DataFrame, columnas_indice: list[str]) -> pd.DataFrame:
    """Junta los cortes de cada turno en una sola fila: cuantos cortes
    tuvo, la SUMA de sus diferencias y el estado del turno."""
    columnas_salida = list(columnas_indice) + COLUMNAS_RESUMEN
    if cortes is None or cortes.empty:
        return pd.DataFrame(columns=columnas_salida)

    filas: list[dict] = []
    for claves, grupo in cortes.groupby(columnas_indice, dropna=False, sort=False):
        if not isinstance(claves, tuple):
            claves = (claves,)
        contexto = dict(zip(columnas_indice, claves))
        diferencia_total = grupo["diferencia"].dropna().sum()
        # Personas que trabajaron el turno (quien abrio cada corte), sin
        # repetir y en el orden en que aparecieron.
        nombres = ", ".join(dict.fromkeys(n for n in grupo["nombre"].astype(str) if n))
        # Observaciones de todos los cortes del turno, sin repetir (cada
        # una ya viene etiquetada "Apertura: ..." / "Cierre: ..." desde
        # _fila_corte).
        observaciones = " | ".join(dict.fromkeys(o for o in grupo["observaciones"].astype(str) if o))
        filas.append(
            {
                **contexto,
                "n_cortes": len(grupo),
                "nombres": nombres,
                "diferencia": diferencia_total,
                "diferencia_fmt": f"{diferencia_total:+,.2f}",
                "estado": _estado_turno(set(grupo["estado"])),
                "observaciones": observaciones,
            }
        )
    return pd.DataFrame(filas, columns=columnas_salida)


def acumulado_por_persona(cortes: pd.DataFrame) -> pd.DataFrame:
    """Por cada persona (la que ABRIO cada corte): cuantos cortes hizo, la
    SUMA de sus diferencias con signo, y el descuadre en valor absoluto
    (para ordenar de mayor a menor 'ruido')."""
    if cortes is None or cortes.empty:
        return pd.DataFrame(columns=COLUMNAS_PERSONA)

    completos = cortes[cortes["diferencia"].notna() & (cortes["nombre"].astype(str) != "")]
    if completos.empty:
        return pd.DataFrame(columns=COLUMNAS_PERSONA)

    agrupado = (
        completos.groupby("nombre")
        .agg(
            n_cortes=("diferencia", "count"),
            diferencia=("diferencia", "sum"),
            descuadre_abs=("diferencia", lambda s: s.abs().sum()),
        )
        .reset_index()
    )
    agrupado["diferencia_fmt"] = agrupado["diferencia"].apply(lambda x: f"{x:+,.2f}")
    return agrupado.sort_values("descuadre_abs", ascending=False)[COLUMNAS_PERSONA]


def acumulado_saltos_por_persona(saltos: pd.DataFrame) -> pd.DataFrame:
    """Por cada persona que CERRO un salto (Cierre -> Apertura siguiente,
    ver calcular_saltos): cuantos saltos tuvo y la SUMA de sus
    diferencias, con signo.

    Se atribuye a quien CERRO (no a quien abrio despues) porque el que
    cierra es quien certifica el monto que deberia quedarse igual hasta
    el siguiente conteo -- si no coincide, lo mas comun es que el
    problema este en como se dejo la caja, no en quien la vuelve a
    abrir. Es un acumulado DISTINTO al de acumulado_por_persona() (que
    mide los cortes en si, atribuidos a quien abrio): uno mide lo que
    pasa DENTRO de un corte, este mide el hueco ENTRE cortes.
    """
    if saltos is None or saltos.empty:
        return pd.DataFrame(columns=COLUMNAS_SALTO_PERSONA)

    completos = saltos[saltos["diferencia"].notna() & (saltos["nombre_cierre"].astype(str) != "")]
    if completos.empty:
        return pd.DataFrame(columns=COLUMNAS_SALTO_PERSONA)

    agrupado = (
        completos.groupby("nombre_cierre")
        .agg(n_saltos=("diferencia", "count"), diferencia_saltos=("diferencia", "sum"))
        .reset_index()
        .rename(columns={"nombre_cierre": "nombre"})
    )
    agrupado["diferencia_saltos_fmt"] = agrupado["diferencia_saltos"].apply(lambda x: f"{x:+,.2f}")
    return agrupado[COLUMNAS_SALTO_PERSONA]


def _tipo_salto(fecha_cierre, turno_cierre, fecha_apertura, turno_apertura) -> str:
    if fecha_cierre != fecha_apertura:
        return "Entre días"
    if turno_cierre != turno_apertura:
        return "Entre turnos"
    return "Mismo turno"


def _fila_salto(local: str, cierre: dict, apertura: dict) -> dict:
    ci_total = _total(cierre)
    ap_total = _total(apertura)
    if pd.notna(ci_total) and pd.notna(ap_total):
        diferencia = ap_total - ci_total
        estado = ESTADO_SALTO_COINCIDE if abs(diferencia) <= UMBRAL_VERDE else ESTADO_SALTO_DIFERENCIA
    else:
        diferencia = pd.NA
        estado = ESTADO_SALTO_COINCIDE

    fecha_cierre = cierre.get("fecha")
    turno_cierre = cierre.get("turno")
    fecha_apertura = apertura.get("fecha")
    turno_apertura = apertura.get("turno")

    return {
        "local": local,
        "tipo_salto": _tipo_salto(fecha_cierre, turno_cierre, fecha_apertura, turno_apertura),
        "fecha_cierre": fecha_cierre,
        "turno_cierre": turno_cierre,
        "nombre_cierre": _nombre(cierre),
        "hora_cierre": _hora(cierre),
        "fecha_apertura": fecha_apertura,
        "turno_apertura": turno_apertura,
        "nombre_apertura": _nombre(apertura),
        "hora_apertura": _hora(apertura),
        "cierre": ci_total,
        "apertura": ap_total,
        "diferencia": diferencia,
        "diferencia_fmt": _fmt(diferencia),
        "estado": estado,
        "id_cierre": str(cierre.get("id", "")),
        "id_apertura": str(apertura.get("id", "")),
        "recepcion": _texto_recepcion(apertura),
    }


def calcular_saltos(df: pd.DataFrame) -> pd.DataFrame:
    """
    Recorre TODOS los registros de cada local en orden cronologico y arma
    un "salto" por cada Cierre seguido de una Apertura -- sea el mismo
    turno (corte parcial), el turno siguiente del mismo dia, o el dia
    siguiente. El fondo deberia quedar guardado de un salto a otro; si no
    coincide, alguien movio la caja entre medio (o hubo un error).

    A diferencia de calcular_cortes() (que mide cada corte contra su
    PROPIA Apertura, ignorando a proposito lo que pasa ENTRE cortes),
    esto mide exactamente ese "entre medio" que calcular_cortes() deja
    afuera -- son complementarios, no reemplazan el uno al otro.

    Cada salto se identifica de forma unica por "id_cierre" (un Cierre
    solo puede tener UNA Apertura siguiente), util para que un ajuste
    autorizado apunte a un salto especifico y no a "todo el dia".
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=COLUMNAS_SALTO)

    faltan = {"local", "tipo", "fecha", "turno", "total", "nombre"} - set(df.columns)
    if faltan:
        raise KeyError(f"Faltan columnas para calcular_saltos: {sorted(faltan)}")

    trabajo = df.copy().reset_index(drop=True)
    if "timestamp" in trabajo.columns:
        trabajo["_ts"] = pd.to_datetime(trabajo["timestamp"], errors="coerce")
    else:
        trabajo["_ts"] = pd.NaT
    trabajo["_orden"] = range(len(trabajo))
    trabajo = trabajo.sort_values(["_ts", "_orden"], kind="stable")

    filas: list[dict] = []
    for local, grupo in trabajo.groupby("local", dropna=False, sort=False):
        registros = grupo.to_dict("records")
        for actual, siguiente in zip(registros, registros[1:]):
            if (
                str(actual.get("tipo", "")).strip() == "Cierre"
                and str(siguiente.get("tipo", "")).strip() == "Apertura"
            ):
                filas.append(_fila_salto(local, actual, siguiente))

    salida = pd.DataFrame(filas, columns=COLUMNAS_SALTO)
    if salida.empty:
        return salida
    for col in ["cierre", "apertura", "diferencia"]:
        salida[col] = pd.to_numeric(salida[col], errors="coerce")
    # fecha_cierre/fecha_apertura se dejan como vienen (objetos date), igual
    # que "fecha" en calcular_cortes(), para poder filtrar por rango de
    # fechas antes de mostrar (arrow_safe() ya las pasa a texto al pintar).
    for col in salida.columns:
        if col in {"cierre", "apertura", "diferencia", "fecha_cierre", "fecha_apertura"}:
            continue
        salida[col] = salida[col].fillna("").astype(str).replace({"nan": "", "None": ""})
    return salida


# ---------------------------------------------------------------------
# Liquidacion por trabajador ("ticket"): junta, por persona, las
# diferencias reales (mas de UMBRAL_VERDE) de sus cortes (atribuidas a
# quien abrio) y de sus entregas de caja (atribuidas a quien cerro).
# Quien llame debe pasar cortes/saltos YA sin lo "Autorizado".
# ---------------------------------------------------------------------
COLUMNAS_TICKET = ["persona", "tipo", "fecha", "local", "detalle", "diferencia", "observaciones", "id_cierre"]


def items_ticket(cortes: pd.DataFrame, saltos: pd.DataFrame, incluir_entregas: bool = True) -> pd.DataFrame:
    filas: list[dict] = []

    if cortes is not None and not cortes.empty:
        reales = cortes[
            cortes["diferencia"].notna()
            & (cortes["diferencia"].abs() > UMBRAL_VERDE)
            & (cortes["nombre"].astype(str) != "")
        ]
        for _, r in reales.iterrows():
            filas.append(
                {
                    "persona": r["nombre"],
                    "tipo": "Corte",
                    "fecha": r["fecha"],
                    "local": r["local"],
                    "detalle": f"{r['turno']} · corte {r['corte']} ({r['hora_apertura']}–{r['hora_cierre']})",
                    "diferencia": float(r["diferencia"]),
                    "observaciones": r.get("observaciones", ""),
                    "id_cierre": str(r.get("id_cierre", "") or ""),
                }
            )

    if incluir_entregas and saltos is not None and not saltos.empty:
        reales = saltos[
            saltos["diferencia"].notna()
            & (saltos["diferencia"].abs() > UMBRAL_VERDE)
            & (saltos["nombre_cierre"].astype(str) != "")
        ]
        for _, r in reales.iterrows():
            filas.append(
                {
                    "persona": r["nombre_cierre"],
                    "tipo": "Entrega de caja",
                    "fecha": r["fecha_cierre"],
                    "local": r["local"],
                    "detalle": (
                        f"{r['tipo_salto']}: cierre {r['turno_cierre']} {r['hora_cierre']} → "
                        f"apertura {r['fecha_apertura']} {r['hora_apertura']} ({r['nombre_apertura']})"
                    ),
                    "diferencia": float(r["diferencia"]),
                    "observaciones": str(r.get("recepcion", "") or ""),
                    "id_cierre": str(r.get("id_cierre", "") or ""),
                }
            )

    salida = pd.DataFrame(filas, columns=COLUMNAS_TICKET)
    if salida.empty:
        return salida
    return salida.sort_values(["persona", "fecha"], kind="stable").reset_index(drop=True)


def totales_ticket(items: pd.DataFrame, compensar: bool = False) -> dict:
    """Faltantes (suma de lo negativo, en positivo), sobrantes, neto y el
    monto 'a revisar': los faltantes tal cual, o -- si compensar -- solo
    lo que quede faltando despues de restar los sobrantes."""
    if items is None or items.empty:
        return {"faltantes": 0.0, "sobrantes": 0.0, "neto": 0.0, "a_revisar": 0.0}
    dif = items["diferencia"]
    faltantes = float(abs(dif[dif < 0].sum()))
    sobrantes = float(dif[dif > 0].sum())
    neto = sobrantes - faltantes
    a_revisar = max(0.0, -neto) if compensar else faltantes
    return {"faltantes": faltantes, "sobrantes": sobrantes, "neto": neto, "a_revisar": a_revisar}


COLUMNAS_CREDITO = ["persona", "fecha", "local", "monto", "motivo"]


def creditos_repuso(ajustes: pd.DataFrame, desde, hasta, locales=None) -> pd.DataFrame:
    """Plata que una persona repuso de su bolsillo (columna 'repuso' del
    ajuste): queda 'a favor' de esa persona. Solo cuentan ajustes con
    monto positivo (un ingreso) dentro del rango y de los locales."""
    if ajustes is None or ajustes.empty or "repuso" not in ajustes.columns:
        return pd.DataFrame(columns=COLUMNAS_CREDITO)
    sel = ajustes[
        (ajustes["repuso"].astype(str) != "")
        & (ajustes["monto"] > 0)
        & (ajustes["fecha"] >= desde)
        & (ajustes["fecha"] <= hasta)
    ]
    if locales is not None:
        sel = sel[sel["local"].isin(locales)]
    if sel.empty:
        return pd.DataFrame(columns=COLUMNAS_CREDITO)
    salida = sel.rename(columns={"repuso": "persona"})[COLUMNAS_CREDITO]
    return salida.sort_values(["persona", "fecha"], kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------------
# Personal: unifica las distintas formas en que alguien firmo su nombre
# ("Ana Machaca", "Ana Maritza Machaca Vilca") y desambigua nombres
# repetidos ("Ana") usando el local donde se hizo el registro.
# ---------------------------------------------------------------------
def _clave_alias(texto) -> str:
    """Clave para comparar nombres: sin tildes, sin mayusculas ni espacios de
    sobra ("María  PÉREZ" == "maria perez")."""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", str(texto)) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.split()).lower()


clave_alias = _clave_alias


def sugerir_oficial(nombre, oficiales) -> str:
    """El nombre oficial que mas se parece a `nombre` ("" si ninguno): primero
    por palabras contenidas ("Ana Leon" vs "Ana María León"), despues por
    parecido de letras."""
    clave = _clave_alias(nombre)
    if not clave:
        return ""
    por_clave = {_clave_alias(o): o for o in oficiales if str(o).strip()}
    palabras = set(clave.split())
    for c, o in por_clave.items():
        otras = set(c.split())
        if palabras <= otras or otras <= palabras:
            return o
    cerca = difflib.get_close_matches(clave, list(por_clave), n=1, cutoff=0.75)
    return por_clave[cerca[0]] if cerca else ""


def mapa_alias(personal: pd.DataFrame) -> dict:
    """alias (en minusculas) -> lista de (nombre oficial, local). El alias
    de la hoja Personal va separado por '|'; el nombre oficial tambien
    cuenta como alias de si mismo."""
    mapa: dict = {}
    if personal is None or personal.empty:
        return mapa
    for _, r in personal.iterrows():
        oficial = str(r.get("nombre", "")).strip()
        if not oficial:
            continue
        local = str(r.get("local", "")).strip()
        alias = [a for a in str(r.get("alias", "")).split("|") if a.strip()]
        for a in alias:
            mapa.setdefault(_clave_alias(a), []).append((oficial, local, True))
        mapa.setdefault(_clave_alias(oficial), []).append((oficial, local, False))
    return mapa


# ---------------------------------------------------------------------
# Caja de emergencia: un monto fijo que algunos locales guardan APARTE de la caja del agente y que siempre debe estar
# completo. Se cuenta en cada Apertura y Cierre; su diferencia es contra ese monto fijo y NO entra en el cuadre de la caja
# ni en la liquidacion.
# ---------------------------------------------------------------------
def diferencia_emergencia(contado, debe) -> float | None:
    """Contado - lo que debe haber (negativo = falta). None si el local no la maneja o no se conto."""
    contado, debe = pd.to_numeric(contado, errors="coerce"), pd.to_numeric(debe, errors="coerce")
    if pd.isna(contado) or pd.isna(debe) or debe <= 0:
        return None
    return round(float(contado) - float(debe), 2)


def validar_emergencia(contado, debe, detalle) -> list[str]:
    """Errores que impiden guardar: hay que contarla y, si no esta exacta, explicar por que."""
    if not debe or debe <= 0:
        return []
    dif = diferencia_emergencia(contado, debe)
    if dif is None:
        return ["Falta contar la caja de emergencia (si no hay nada, escribe 0)."]
    if dif and len(str(detalle or "").strip()) < 10:
        return [f"La caja de emergencia no está completa ({dif:+,.2f}): explica qué pasó (mínimo 10 letras)."]
    return []


def conteos_emergencia(registros: pd.DataFrame) -> pd.DataFrame:
    """Los registros donde se conto la caja de emergencia, del mas nuevo al mas viejo, con su 'dif_emergencia'."""
    if registros is None or registros.empty or "emergencia_contada" not in registros.columns:
        return pd.DataFrame(columns=["local", "timestamp", "dif_emergencia"])
    df = registros.copy()
    df["dif_emergencia"] = [diferencia_emergencia(c, d) for c, d in zip(df["emergencia_contada"], df["emergencia_debe"])]
    df["dif_emergencia"] = pd.to_numeric(df["dif_emergencia"], errors="coerce")
    return df[df["dif_emergencia"].notna()].sort_values("timestamp", ascending=False)


# ---------------------------------------------------------------------
# El nombre de un local es "Tienda-Hcodigo" (Fer213-H6325). Si un equipo se muda, en Config cambia el nombre pero no el
# codigo. Lo que es del EQUIPO (registros, encuestas, notas...) sigue al codigo; los trabajadores siguen a la tienda.
# ---------------------------------------------------------------------
def _partes_local(local) -> tuple[str, str]:
    """(tienda, codigo) en minusculas; el codigo queda vacio si el nombre no lo trae."""
    m = re.fullmatch(r"(.*)-(h\d+)", str(local).strip().lower())
    return (m.group(1).strip(), m.group(2)) if m else (str(local).strip().lower(), "")


def _local_por(local, locales, parte: int) -> str:
    local = str(local).strip()
    if local in locales or not _partes_local(local)[1]:
        return local
    iguales = [x for x in locales if _partes_local(x)[1] and _partes_local(x)[parte] == _partes_local(local)[parte]]
    return iguales[0] if len(iguales) == 1 else local  # ante la duda, se deja como esta


def local_del_equipo(local, locales) -> str:
    """El nombre que tiene HOY en Config el equipo de ese codigo ('Fer213-H6325' -> 'Fer217-H6325')."""
    return _local_por(local, locales, 1)


def local_de_la_tienda(local, locales) -> str:
    """El nombre que tiene HOY en Config esa tienda ('Fer213-H6325' -> 'Fer213-H0716')."""
    return _local_por(local, locales, 0)


def misma_tienda(a, b) -> bool:
    return _partes_local(a)[0] == _partes_local(b)[0]


def resolver_nombre(nombre, local, mapa: dict) -> str:
    candidatos = mapa.get(_clave_alias(nombre))
    if not candidatos:
        return nombre
    # Un alias asignado A PROPOSITO gana sobre una persona que solo coincide
    # por tener ese mismo nombre oficial (p. ej. una fila duplicada).
    explicitos = [c for c in candidatos if c[2]]
    if explicitos:
        candidatos = explicitos
    oficiales = list(dict.fromkeys(c[0] for c in candidatos))
    if len(oficiales) == 1:
        return oficiales[0]
    for oficial, loc, _ in candidatos:
        if loc and loc == str(local).strip():
            return oficial
    # El local cambio de nombre porque se mudo el equipo: primero la misma tienda, despues el mismo codigo.
    for parte in (0, 1):
        buscado = _partes_local(local)[parte]
        cerca = {oficial for oficial, loc, _ in candidatos if buscado and _partes_local(loc)[parte] == buscado}
        if len(cerca) == 1:
            return cerca.pop()
    return nombre


def conflictos_alias(personal: pd.DataFrame) -> list:
    """Nombres que apuntan a dos o mas personas que NO se pueden distinguir
    por local (mismo local, o sin local): hay que fusionar o limpiar. Un
    nombre compartido entre locales distintos ("Ana" en Colon y en Fer213) es
    legitimo y no cuenta como conflicto."""
    conflictos = []
    for clave, cands in mapa_alias(personal).items():
        por_persona = {}
        for oficial, local, _ in cands:
            por_persona.setdefault(oficial, set()).add(local)
        if len(por_persona) < 2:
            continue
        locales = [loc for locs in por_persona.values() for loc in (locs or {""})]
        if len(locales) != len(set(locales)) or "" in locales:
            conflictos.append({"nombre": clave, "personas": sorted(por_persona)})
    return conflictos


def margen_error(operaciones: float, piso: float, tasa: float, tope: float) -> float:
    """Margen de error tolerado: un piso fijo + una tasa por operacion,
    con un tope. Crece con el trabajo (mas operaciones, mas margen)."""
    return float(min(tope, piso + tasa * max(0.0, float(operaciones))))


def a_descontar(saldo: float, margen: float) -> float:
    """Franquicia: solo se descuenta lo que PASE del margen. Un saldo
    negativo (se le debe a la persona) no se descuenta."""
    return float(max(0.0, saldo - margen))


# ---------------------------------------------------------------------
# Incentivo por encuestas condicionado a la nota del LOCAL en el mes (la
# manda el ejecutivo de BCP al cerrar el mes): si la nota es de
# UMBRAL_NOTA_LOCAL o mas (es el minimo) se paga, si no, no. Mientras no haya nota, queda
# condicionado.
# ---------------------------------------------------------------------
UMBRAL_NOTA_LOCAL = 55


def estado_nota(nota) -> str:
    try:
        n = float(nota)
    except (TypeError, ValueError):
        return "Condicionado"
    if n != n:
        return "Condicionado"
    return "Aprobado" if n >= UMBRAL_NOTA_LOCAL else "No aprobado"


ESTADO_PENDIENTE_PAGO = "Pendiente de pago"
ESTADO_ESPERA_NOTA = "En espera de la nota del banco"
ESTADO_NO_SE_ABONA = "No se abona (calificación baja)"


def estado_visible(estado_pago, estado_nota_local) -> str:
    """El estado que se le muestra a la gente por encuesta: junta el estado de
    pago (que marca el dueno) con lo que dice la nota NPS final de su local."""
    if str(estado_pago).strip() == "Pendiente":
        return {
            "Aprobado": ESTADO_PENDIENTE_PAGO,
            "No aprobado": ESTADO_NO_SE_ABONA,
        }.get(estado_nota_local, ESTADO_ESPERA_NOTA)
    return str(estado_pago).strip()


def _es_parcial(tipo) -> bool:
    return str(tipo).strip().lower() == "parcial"


def estado_parcial(nota) -> str:
    """Una nota PARCIAL (avance del mes) solo orienta: no habilita pagos."""
    try:
        n = float(nota)
    except (TypeError, ValueError):
        return "Sin nota"
    return "En camino" if n >= UMBRAL_NOTA_LOCAL else "En riesgo"


def notas_finales(notas: pd.DataFrame) -> pd.DataFrame:
    if notas is None or notas.empty or "tipo" not in notas.columns:
        return notas
    return notas[~notas["tipo"].map(_es_parcial)]


def nota_vigente(notas: pd.DataFrame, local: str):
    """(nota a mostrar, ultimo cierre FINAL) de un local. La nota a mostrar es
    la del mes mas reciente; si ese mes tiene final y parcial, gana la final."""
    if notas is None or notas.empty:
        return None, None
    propias = notas[notas["local"] == local].copy()
    if propias.empty:
        return None, None
    propias["_p"] = propias["tipo"].map(_es_parcial) if "tipo" in propias.columns else False
    propias = propias.sort_values(["mes", "_p"], ascending=[True, False], kind="stable")
    finales = propias[~propias["_p"]]
    return propias.iloc[-1].to_dict(), (finales.iloc[-1].to_dict() if not finales.empty else None)


def con_estado_nota(encuestas: pd.DataFrame, notas: pd.DataFrame) -> pd.DataFrame:
    """Agrega 'mes' (YYYY-MM de la encuesta), 'nota_local' y 'estado_nota'
    (Aprobado / No aprobado / Condicionado) a cada encuesta, segun la nota
    cargada para SU local en SU mes."""
    if encuestas is None or encuestas.empty:
        return encuestas
    salida = encuestas.copy()
    salida["mes"] = pd.to_datetime(salida["fecha"], errors="coerce").dt.strftime("%Y-%m")
    mapa = {}
    notas = notas_finales(notas)
    if notas is not None and not notas.empty:
        mapa = {(r["mes"], r["local"]): r["nota"] for _, r in notas.iterrows()}
    salida["nota_local"] = [mapa.get((m, loc)) for m, loc in zip(salida["mes"], salida["local"])]
    salida["estado_nota"] = salida["nota_local"].map(estado_nota)
    pagos = salida["estado_pago"] if "estado_pago" in salida.columns else ["Pendiente"] * len(salida)
    salida["estado_visible"] = [estado_visible(p, n) for p, n in zip(pagos, salida["estado_nota"])]
    return salida


# ---------------------------------------------------------------------
# Politica de descuento POR SUCURSAL (primero el local, despues el reparto
# entre operadores):
#  1. Pool de la sucursal = sus diferencias del mes SIN los items "grandes"
#     (|dif| >= grande), que se investigan aparte porque suelen ser un
#     error de registro o un retiro mal anotado, no ruido de caja.
#  2. Perdida neta = faltantes - sobrantes del pool (nunca negativa).
#  3. Franquicia = piso + tasa x operaciones de la sucursal.
#  4. Descuento = min(tope, perdida neta - franquicia), minimo 0.
#  5. Reparto entre operadores: proporcional a lo que le FALTO a cada uno;
#     quien no tuvo faltantes no paga.
# ---------------------------------------------------------------------
COLUMNAS_POL_SUCURSAL = [
    "local", "operaciones", "faltantes", "sobrantes", "perdida_neta",
    "franquicia", "exceso", "descuento", "items_grandes", "monto_grandes", "tope", "sobre_techo",
]
COLUMNAS_POL_REPARTO = ["local", "persona", "faltante", "participacion", "asignado"]


def politica_sucursal(items, ops_por_local: dict, tasa: float, piso: float, tope, grande: float):
    """Devuelve (por sucursal, reparto por operador, items grandes). `tope` es el techo de descuento por
    sucursal: un numero para todas, o un dict {local: techo} (p. ej. distinto para superagentes). Lo que
    pasa del techo NO se descuenta a nadie: queda en la columna 'sobre_techo' (lo asume la empresa)."""
    def _techo(loc) -> float:
        if isinstance(tope, dict):
            return float(tope.get(loc, min(tope.values()) if tope else 0.0))
        return float(tope)

    if items is None or items.empty:
        items = pd.DataFrame(columns=COLUMNAS_TICKET)
        pool = grandes = items
    else:
        es_grande = items["diferencia"].abs() >= grande
        grandes, pool = items[es_grande], items[~es_grande]

    locales = sorted(set(ops_por_local) | set(items["local"]))
    filas, reparto = [], []
    for loc in locales:
        p = pool[pool["local"] == loc]
        dif = p["diferencia"]
        faltantes = float(abs(dif[dif < 0].sum()))
        sobrantes = float(dif[dif > 0].sum())
        perdida = max(0.0, faltantes - sobrantes)
        ops = float(ops_por_local.get(loc, 0) or 0)
        franquicia = float(piso + tasa * ops)
        exceso = max(0.0, perdida - franquicia)
        techo = _techo(loc)
        descuento = float(min(techo, exceso))
        g = grandes[grandes["local"] == loc]
        filas.append(
            {
                "local": loc, "operaciones": int(ops), "faltantes": faltantes,
                "sobrantes": sobrantes, "perdida_neta": perdida, "franquicia": franquicia,
                "exceso": exceso, "descuento": descuento, "items_grandes": int(len(g)),
                "monto_grandes": float(g["diferencia"].sum()),
                "tope": techo, "sobre_techo": max(0.0, exceso - techo),
            }
        )
        if faltantes > 0:
            por_persona = p[p["diferencia"] < 0].groupby("persona")["diferencia"].sum().abs()
            for persona, f in por_persona.items():
                reparto.append(
                    {
                        "local": loc, "persona": persona, "faltante": float(f),
                        "participacion": float(f) / faltantes,
                        "asignado": descuento * float(f) / faltantes,
                    }
                )
    return (
        pd.DataFrame(filas, columns=COLUMNAS_POL_SUCURSAL),
        pd.DataFrame(reparto, columns=COLUMNAS_POL_REPARTO),
        grandes,
    )


# ---------------------------------------------------------------------
# Linea de tiempo: cortes (lo que pasa DENTRO de un turno) y entregas (el
# hueco ENTRE un Cierre y la Apertura siguiente) intercalados en orden
# cronologico. Es solo una forma de VERLOS: cada tipo conserva su propia
# atribucion (cortes -> quien abrio, entregas -> quien cerro) y sus totales.
# ---------------------------------------------------------------------
COLUMNAS_LINEA = [
    "local", "orden", "fecha", "hora", "tipo", "turno", "detalle", "persona",
    "fondo_ini", "fondo_fin", "diferencia", "estado", "observaciones", "id_a", "id_b",
]


def _momento(fecha, hhmm) -> pd.Timestamp:
    base = pd.Timestamp(fecha)
    try:
        h, m = str(hhmm).split(":")[:2]
        return base + pd.Timedelta(hours=int(h), minutes=int(m))
    except (ValueError, TypeError):
        return base


def linea_de_tiempo(cortes: pd.DataFrame, saltos: pd.DataFrame, estado_por_salto: dict) -> pd.DataFrame:
    """Una fila por corte y por entrega. `estado_por_salto` es {id_cierre: estado}
    ya con los ajustes aplicados; solo entran las entregas que estan ahi (las
    del rango filtrado)."""
    filas = []
    if cortes is not None and not cortes.empty:
        for _, c in cortes.iterrows():
            nombre = str(c.get("nombre", "")).strip()
            cerro = str(c.get("nombre_cierre", "")).strip()
            persona = nombre + (f" (cerró {cerro})" if cerro and cerro.lower() != nombre.lower() else "")
            filas.append(
                {
                    "local": c["local"], "orden": _momento(c["fecha"], c.get("hora_apertura")),
                    "fecha": c["fecha"], "hora": c.get("hora_apertura", ""), "tipo": "Corte",
                    "turno": c["turno"],
                    "detalle": f"Corte {c['corte']} · {c.get('hora_apertura', '')} → {c.get('hora_cierre') or 'sin cerrar'}",
                    "persona": persona, "fondo_ini": c["apertura"], "fondo_fin": c["cierre"],
                    "diferencia": c["diferencia"], "estado": c["estado"],
                    "observaciones": c.get("observaciones", ""),
                    "id_a": c.get("id_apertura", ""), "id_b": c.get("id_cierre", ""),
                }
            )
    if saltos is not None and not saltos.empty:
        for _, s in saltos.iterrows():
            if s["id_cierre"] not in estado_por_salto:
                continue
            filas.append(
                {
                    "local": s["local"], "orden": _momento(s["fecha_cierre"], s.get("hora_cierre")),
                    "fecha": s["fecha_cierre"], "hora": s.get("hora_cierre", ""), "tipo": "Entrega",
                    "turno": s["turno_cierre"],
                    "detalle": f"{s['tipo_salto']}: {s['turno_cierre']} → {s['turno_apertura']}",
                    "persona": f"{s['nombre_cierre']} → {s['nombre_apertura']}",
                    "fondo_ini": s["cierre"], "fondo_fin": s["apertura"],
                    "diferencia": s["diferencia"], "estado": estado_por_salto[s["id_cierre"]],
                    "observaciones": str(s.get("recepcion", "") or ""), "id_a": s["id_cierre"], "id_b": s["id_apertura"],
                }
            )
    salida = pd.DataFrame(filas, columns=COLUMNAS_LINEA)
    if salida.empty:
        return salida
    # Estable: si un corte y su entrega comparten minuto, primero el corte.
    salida["_t"] = (salida["tipo"] == "Entrega").astype(int)
    return salida.sort_values(["local", "orden", "_t"], kind="stable").drop(columns="_t").reset_index(drop=True)


COLUMNAS_OPS_TURNO = ["local", "fecha", "turno", "operaciones"]


def operaciones_por_turno(registros: pd.DataFrame) -> pd.DataFrame:
    """Operaciones de cada turno (local + fecha + Mañana/Tarde): la suma de las de
    TODOS sus Cierres. Solo cuentan turnos ya cerrados (si el ultimo registro es
    una Apertura, las operaciones estan a medias)."""
    if registros is None or registros.empty:
        return pd.DataFrame(columns=COLUMNAS_OPS_TURNO)
    r = registros.copy()
    r["_ts"] = pd.to_datetime(r["timestamp"], errors="coerce")
    ultimo = r.sort_values("_ts").groupby(["local", "fecha", "turno"]).tail(1)
    cerrados = ultimo[ultimo["tipo"] == "Cierre"][["local", "fecha", "turno"]]
    cierres = r[r["tipo"] == "Cierre"].copy()
    cierres["num_operaciones"] = pd.to_numeric(cierres["num_operaciones"], errors="coerce").fillna(0)
    ops = (
        cierres.groupby(["local", "fecha", "turno"])["num_operaciones"].sum().reset_index()
        .rename(columns={"num_operaciones": "operaciones"})
    )
    return ops.merge(cerrados, on=["local", "fecha", "turno"], how="inner")[COLUMNAS_OPS_TURNO]


# ---------------------------------------------------------------------
# Solicitudes de efectivo / saldo (un local pide, administracion atiende)
#
# Una solicitud pasa por: Solicitada -> En proceso (administracion verifico
# en camara el movimiento fisico) -> Completada. Tambien puede quedar
# Cancelada. "Activas" son las dos primeras: sirven para no aceptar dos
# pedidos abiertos del mismo tipo en un local y para la bandeja de pendientes.
# ---------------------------------------------------------------------
ESTADOS_SOLICITUD_ACTIVOS = ("Solicitada", "En proceso")


def solicitudes_activas(df: pd.DataFrame, local: str | None = None, tipo: str | None = None) -> pd.DataFrame:
    """Solicitudes todavia abiertas (opcionalmente de un local y/o tipo), las
    urgentes primero y, dentro de cada grupo, la mas antigua primero."""
    if df is None or df.empty:
        return pd.DataFrame() if df is None else df.iloc[0:0]
    activas = df[df["estado"].isin(ESTADOS_SOLICITUD_ACTIVOS)]
    if local is not None:
        activas = activas[activas["local"] == local]
    if tipo is not None:
        activas = activas[activas["tipo"] == tipo]
    return activas.assign(_u=(activas["urgente"].astype(str).str.strip() == "Sí").astype(int)).sort_values(
        ["_u", "timestamp"], ascending=[False, True]
    ).drop(columns="_u")


def minutos_entre(desde, hasta) -> float | None:
    """Minutos entre dos marcas de tiempo (None si falta alguna)."""
    d = pd.to_datetime(desde, errors="coerce")
    h = pd.to_datetime(hasta, errors="coerce")
    if pd.isna(d) or pd.isna(h):
        return None
    return max((h - d).total_seconds() / 60.0, 0.0)


def texto_espera(minutos: float | None) -> str:
    """'12 min', '1 h 05 min', '2 d 3 h'; vacio si no se conoce."""
    if minutos is None or pd.isna(minutos):
        return ""
    m = int(round(minutos))
    if m < 60:
        return f"{m} min"
    if m < 60 * 24:
        return f"{m // 60} h {m % 60:02d} min"
    return f"{m // (60 * 24)} d {(m % (60 * 24)) // 60} h"


# ---------------------------------------------------------------------
# Alerta automatica (Telegram) de diferencias al guardar un registro.
#
# Se evalua en el momento de guardar, con el MISMO calculo del Dashboard:
#  - Si lo que se guarda es un CIERRE: el corte (su Apertura -> este Cierre).
#  - Si es una APERTURA: el salto (el Cierre anterior del local -> esta Apertura),
#    o sea lo que cambio "entre cierres".
# Avisa solo si la diferencia es MAYOR (en valor absoluto) al umbral.
# ---------------------------------------------------------------------
UMBRAL_ALERTA_DIFERENCIA = 6.0


def alertas_de_registro(registros: pd.DataFrame, id_nuevo, umbral: float = UMBRAL_ALERTA_DIFERENCIA) -> list[dict]:
    """`registros`: DataFrame ya tipado (fecha date, timestamp datetime, total numerico)
    que YA incluye el registro nuevo. Devuelve 0 o 1 alertas (lista de dicts)."""
    if registros is None or registros.empty:
        return []
    nuevo_f = registros[registros["id"].astype(str) == str(id_nuevo)]
    if nuevo_f.empty:
        return []
    nuevo = nuevo_f.iloc[-1]
    tipo = str(nuevo["tipo"]).strip()
    de_local = registros[registros["local"] == nuevo["local"]]
    alertas: list[dict] = []

    if tipo == "Cierre":
        cortes = calcular_cortes(de_local, ["local", "fecha", "turno"])
        if not cortes.empty:
            for _, c in cortes[(cortes["id_cierre"] == str(id_nuevo)) & cortes["diferencia"].notna()].iterrows():
                if abs(float(c["diferencia"])) > umbral:
                    alertas.append(
                        {
                            "clase": "corte",
                            "id_cierre": str(c["id_cierre"]),
                            "local": c["local"],
                            "fecha": c["fecha"],
                            "turno": c["turno"],
                            "responsable": c["nombre"],
                            "nombre_cierre": c["nombre_cierre"],
                            "hora_apertura": c["hora_apertura"],
                            "hora_cierre": c["hora_cierre"],
                            "apertura": float(c["apertura"]),
                            "cierre": float(c["cierre"]),
                            "diferencia": float(c["diferencia"]),
                            "observaciones": c["observaciones"],
                            "ventana": texto_ventana(
                                _momento(c["fecha"], c["hora_apertura"]), _momento(c["fecha"], c["hora_cierre"]),
                                "abierto", "cerrado",
                            ),
                            "pista": pista_diferencia(_fila_de(de_local, c["id_apertura"]), _fila_de(de_local, c["id_cierre"])),
                        }
                    )
    elif tipo == "Apertura":
        saltos = calcular_saltos(de_local)
        if not saltos.empty:
            for _, s in saltos[(saltos["id_apertura"] == str(id_nuevo)) & saltos["diferencia"].notna()].iterrows():
                if abs(float(s["diferencia"])) > umbral:
                    alertas.append(
                        {
                            "clase": "entre_cierres",
                            "id_cierre": str(s["id_cierre"]),
                            "local": s["local"],
                            "fecha_cierre": s["fecha_cierre"],
                            "turno_cierre": s["turno_cierre"],
                            "nombre_cierre": s["nombre_cierre"],
                            "hora_cierre": s["hora_cierre"],
                            "fecha_apertura": s["fecha_apertura"],
                            "turno_apertura": s["turno_apertura"],
                            "nombre_apertura": s["nombre_apertura"],
                            "hora_apertura": s["hora_apertura"],
                            "cierre": float(s["cierre"]),
                            "apertura": float(s["apertura"]),
                            "diferencia": float(s["diferencia"]),
                            "observaciones": " | ".join(
                                p for p in (str(nuevo.get("observaciones", "") or "").strip(), _texto_recepcion(nuevo)) if p
                            ),
                            "ventana": texto_ventana(
                                _momento(s["fecha_cierre"], s["hora_cierre"]), _momento(s["fecha_apertura"], s["hora_apertura"]),
                                "cerrado", "abierto",
                            ),
                            "pista": pista_diferencia(_fila_de(de_local, s["id_cierre"]), _fila_de(de_local, s["id_apertura"])),
                        }
                    )
    return alertas


def _dia(fecha) -> str:
    try:
        return f"{fecha:%d/%m}"
    except (TypeError, ValueError):
        return str(fecha)


MARCA_ESTADO = "📌 Estado:"


def texto_alerta_diferencia(a: dict, enlace: str = "") -> str:
    """Mensaje de Telegram para una alerta de alertas_de_registro(): un dato por linea."""
    dif = a["diferencia"]
    cuanto = f"{'Faltante' if dif < 0 else 'Sobrante'} S/ {abs(dif):,.2f}"
    if a["clase"] == "corte":
        lineas = [
            "🔴 Diferencia en el CIERRE",
            f"🏪 {a['local']} · {a['turno']} · {_dia(a['fecha'])}",
            f"💸 {cuanto}",
            f"👤 Responsable (abrió): {a['responsable'] or '—'}",
            f"👤 Cerró: {a['nombre_cierre'] or '—'}",
            f"🔓 Apertura {a['hora_apertura']}: S/ {a['apertura']:,.2f}",
            f"🔒 Cierre {a['hora_cierre']}: S/ {a['cierre']:,.2f}",
        ]
    else:
        lineas = [
            "🟠 Diferencia ENTRE CIERRE Y APERTURA",
            f"🏪 {a['local']}",
            f"💸 {cuanto}",
            f"🔒 Cerró {a['nombre_cierre'] or '—'} ({a['turno_cierre']}, {_dia(a['fecha_cierre'])} {a['hora_cierre']}): "
            f"S/ {a['cierre']:,.2f}",
            f"🔓 Abrió {a['nombre_apertura'] or '—'} ({a['turno_apertura']}, {_dia(a['fecha_apertura'])} {a['hora_apertura']}): "
            f"S/ {a['apertura']:,.2f}",
            "ℹ️ Si fue un retiro o ingreso autorizado, regístralo en Dashboard → Cuadre.",
        ]
    lineas.append(f"{MARCA_ESTADO} {DEC_OBSERVACION}")   # recien detectada: nadie la ha decidido
    if a.get("ventana"):
        lineas.append(f"⏱ Para revisar la cámara: {a['ventana']}")
    if a.get("pista"):
        lineas.append(f"💡 {a['pista']}")
    for parte in str(a.get("observaciones", "") or "").strip().split(" | "):
        if parte.strip():
            lineas.append(f"📝 {parte.strip()}")
    if enlace:
        lineas.append(f"🔗 Revisar: {enlace}")
    return "\n".join(lineas)


# ---------------------------------------------------------------------
# Diferencias ya AUTORIZADAS por administracion (los retiros/ingresos que se registran en
# el Dashboard). Misma regla que usa el Dashboard:
#  - Corte: el ajuste del TURNO (local + fecha + turno) se resta de la suma de las diferencias
#    de ese turno; si lo que queda es de S/ UMBRAL_VERDE o menos, el turno esta autorizado y sus
#    cortes en "Diferencia" (o "Cerro otro nombre" con diferencia real) pasan a autorizados.
#  - Salto (entre cierres): el ajuste de ESE salto (por id del Cierre) -- y, para los "Entre
#    dias", los ajustes viejos por local + fecha -- se resta de su diferencia.
# ---------------------------------------------------------------------
def marcar_autorizados(cortes, saltos, ajustes):
    """Devuelve (cortes, saltos) con columnas extra: `_ajuste` (lo autorizado), `_restante`
    (lo que sigue sin explicar) y `_autorizado` (bool). `ajustes` puede ser None o vacio."""
    cortes = pd.DataFrame() if cortes is None else cortes.copy()
    saltos = pd.DataFrame() if saltos is None else saltos.copy()
    por_turno: dict = {}
    por_salto: dict = {}
    viejo: dict = {}
    if ajustes is not None and not ajustes.empty:
        por_turno = ajustes[ajustes["turno"] != ""].groupby(["local", "fecha", "turno"])["monto"].sum().to_dict()
        por_salto = ajustes[ajustes["salto_id_cierre"] != ""].groupby("salto_id_cierre")["monto"].sum().to_dict()
        sin_clave = ajustes[(ajustes["turno"] == "") & (ajustes["salto_id_cierre"] == "")]
        viejo = sin_clave.groupby(["local", "fecha"])["monto"].sum().to_dict()

    if cortes.empty:
        for col, vacio in (("_ajuste", float), ("_restante", float), ("_autorizado", bool)):
            cortes[col] = pd.Series(dtype=vacio)
    else:
        total_turno = cortes.groupby(["local", "fecha", "turno"])["diferencia"].sum().to_dict()
        llaves = list(zip(cortes["local"], cortes["fecha"], cortes["turno"]))
        cortes["_ajuste"] = [round(float(por_turno.get(k, 0.0)), 2) for k in llaves]
        cortes["_restante"] = [float(total_turno.get(k, 0.0)) - a for k, a in zip(llaves, cortes["_ajuste"])]
        dif = cortes["diferencia"].fillna(0).abs()
        explicado = (cortes["_ajuste"] != 0) & (cortes["_restante"].abs() <= UMBRAL_VERDE)
        cortes["_autorizado"] = explicado & (
            (cortes["estado"] == ESTADO_GRANDE) | ((cortes["estado"] == ESTADO_NOMBRE_DISTINTO) & (dif > UMBRAL_VERDE))
        )

    if saltos.empty:
        for col, vacio in (("_ajuste", float), ("_restante", float), ("_autorizado", bool)):
            saltos[col] = pd.Series(dtype=vacio)
    else:
        ajuste = []
        for _, s in saltos.iterrows():
            a = float(por_salto.get(s["id_cierre"], 0.0))
            if s["tipo_salto"] == "Entre días":
                a += float(viejo.get((s["local"], s["fecha_cierre"]), 0.0))
            ajuste.append(round(a, 2))
        saltos["_ajuste"] = ajuste
        saltos["_restante"] = saltos["diferencia"].fillna(0) - saltos["_ajuste"]
        saltos["_autorizado"] = (saltos["_ajuste"] != 0) & (saltos["_restante"].abs() <= UMBRAL_VERDE) & saltos["diferencia"].notna()
    return cortes, saltos


# ---------------------------------------------------------------------
# Conformidad del trabajador: si ya vio y acepto cada diferencia. Se guarda aparte (hoja
# "Conformidades"), una fila por registro; para cada diferencia manda la ULTIMA que se registro.
# Una diferencia se identifica por su tipo ("Corte" / "Entrega de caja") y el id del Cierre.
# ---------------------------------------------------------------------
ESTADOS_CONFORMIDAD = ["Aceptó", "No aceptó", "Pendiente"]
ESTADO_SIN_CONFORMIDAD = "Sin registrar"
COLUMNAS_CONFORMIDAD = [
    "id", "timestamp", "tipo", "id_cierre", "local", "fecha", "persona", "monto", "estado",
    "fecha_conformidad", "registrado_por", "nota",
]


def con_conformidad(items: pd.DataFrame, conformidades) -> pd.DataFrame:
    """Agrega 'conformidad' (Aceptó / No aceptó / Pendiente / Sin registrar) y 'fecha_conformidad'
    a cada item de items_ticket()."""
    if items is None:
        return pd.DataFrame(columns=COLUMNAS_TICKET + ["conformidad", "fecha_conformidad"])
    salida = items.copy()
    mapa: dict = {}
    if conformidades is not None and not conformidades.empty:
        for _, c in conformidades.sort_values("timestamp", kind="stable").iterrows():
            mapa[(str(c["tipo"]).strip(), str(c["id_cierre"]).strip())] = (
                str(c["estado"]).strip(), str(c.get("fecha_conformidad", "") or "").strip(),
            )
    if salida.empty:
        salida["conformidad"] = pd.Series(dtype=str)
        salida["fecha_conformidad"] = pd.Series(dtype=str)
        return salida
    res = [mapa.get((str(t), str(i)), (ESTADO_SIN_CONFORMIDAD, "")) for t, i in zip(salida["tipo"], salida["id_cierre"])]
    salida["conformidad"] = [r[0] for r in res]
    salida["fecha_conformidad"] = [r[1] for r in res]
    return salida


def solicitud_repetida(solicitudes, datos: dict, ahora, segundos: int = 120):
    """Doble envio: devuelve la solicitud ya guardada si es LA MISMA (local, tipo, monto y quien la pide) y se
    mando hace menos de `segundos`. Se pueden tener varias solicitudes abiertas; esto solo frena el doble clic."""
    for f in solicitudes or []:
        if str(f.get("estado", "")).strip() == "Cancelada":
            continue
        if (
            str(f.get("local", "")).strip() != str(datos["local"]).strip()
            or str(f.get("tipo", "")).strip() != str(datos["tipo"]).strip()
            or str(f.get("solicitado_por", "")).strip().lower() != str(datos.get("solicitado_por", "")).strip().lower()
        ):
            continue
        try:
            if abs(float(str(f.get("monto", "")).replace(",", "")) - float(datos["monto"])) >= 0.005:
                continue
        except ValueError:
            continue
        ts = pd.to_datetime(f.get("timestamp", ""), errors="coerce")
        if pd.notna(ts) and 0 <= (pd.Timestamp(ahora) - ts).total_seconds() < segundos:
            return f
    return None


# ---------------------------------------------------------------------
# Soporte e incidencias del agente (internet, cargador, equipo, accesos...)
#
# El cajero reporta lo que falla; administracion lo toma (y gestiona con BCP o el proveedor), lo
# resuelve y el local confirma que ya funciona:
#
#   Reportada -> En gestión -> Resuelta -> Confirmada      (o Cancelada antes de resolverse)
#
# "Abiertas" son las tres primeras. Cada paso queda en la bitacora (una linea por evento).
# El bot vigila los tiempos: si nadie toma el caso a tiempo, o sigue sin resolverse, recuerda.
# ---------------------------------------------------------------------
TIPOS_INCIDENCIA = ["Internet", "Cargador / energía", "Equipo del agente", "Accesos", "Otro"]
ICONO_TIPO_INCIDENCIA = {
    "Internet": "🌐", "Cargador / energía": "🔌", "Equipo del agente": "🖥️", "Accesos": "🔐", "Otro": "🧰",
}
GRAVEDADES_INCIDENCIA = ["No puedo operar", "Opero con limitaciones", "Preventivo"]
ICONO_GRAVEDAD = {"No puedo operar": "🔴", "Opero con limitaciones": "🟠", "Preventivo": "🟢"}
FRASE_GRAVEDAD = {
    "No puedo operar": "no puede operar",
    "Opero con limitaciones": "opera con limitaciones",
    "Preventivo": "reporte preventivo",
}
# Minutos que se dan para tomar el caso (el Dashboard marca los vencidos) y cada cuantas horas recuerda el bot.
MINUTOS_PARA_TOMAR = {"No puedo operar": 15, "Opero con limitaciones": 120, "Preventivo": 24 * 60}
HORAS_RECORDATORIO = 24  # el bot solo recuerda un caso o solicitud que lleva tanto SIN cambiar de estado
ESTADOS_INCIDENCIA_ABIERTOS = ("Reportada", "En gestión", "Resuelta")
DIAS_REINCIDENCIA = 30
SILENCIO_INCIDENCIAS = (22 * 60, 7 * 60)  # de noche no se mandan recordatorios (minutos desde medianoche)

COLUMNAS_INCIDENCIAS = [
    "id",
    "timestamp",
    "local",
    "tipo",
    "gravedad",
    "reportado_por",
    "descripcion",
    "estado",  # Reportada | En gestión | Resuelta | Confirmada | Cancelada
    "gestionado_por",  # quien de administracion lo tomo
    "ticket_bcp",  # N° de ticket / caso con BCP o con el proveedor
    "ts_gestion",  # cuando se tomo el caso
    "solucion",
    "ts_resuelto",
    "ts_cierre",  # confirmada o cancelada
    "bitacora",  # una linea por evento: "dd/mm HH:MM · quien · texto"
    "ultimo_aviso",  # ultimo recordatorio que mando el bot
]

GUIA_INCIDENCIA = {
    "Internet": [
        "Reinicia el router o módem: desenchúfalo 30 segundos y vuelve a enchufarlo.",
        "Revisa que los cables estén bien conectados y que las luces del equipo estén encendidas.",
        "Si puedes, prueba con los datos del celular para saber si falla solo el internet del local.",
        "Al reportar, di desde qué hora no hay conexión.",
    ],
    "Cargador / energía": [
        "Prueba otro enchufe o regleta y revisa que el cable no esté doblado ni partido.",
        "Si hay otro cargador compatible a la mano, úsalo mientras tanto.",
        "Cuéntanos si el equipo no carga nada o si la batería dura muy poco.",
    ],
    "Equipo del agente": [
        "Reinicia el equipo por completo (apágalo y vuelve a prenderlo).",
        "Anota el mensaje exacto que muestra la pantalla, o toma una foto con tu celular.",
        "Indica si falla una sola operación o todas.",
    ],
    "Accesos": [
        "No sigas probando claves: puede bloquearse más.",
        "Indica quién es la persona afectada y qué mensaje aparece.",
    ],
    "Otro": [
        "Cuenta qué pasó, desde cuándo y qué operaciones afecta.",
    ],
}


def etiqueta_tipo_incidencia(tipo) -> str:
    return f"{ICONO_TIPO_INCIDENCIA.get(str(tipo), '🧰')} {tipo}"


def etiqueta_gravedad(gravedad) -> str:
    return f"{ICONO_GRAVEDAD.get(str(gravedad), '⚪')} {gravedad}"


def incidencias_abiertas(df: pd.DataFrame, local: str | None = None) -> pd.DataFrame:
    """Incidencias que siguen abiertas (opcionalmente de un local): primero las que necesitan accion
    (las 'Resuelta' esperan la confirmacion del local), las mas graves arriba y, dentro de cada
    gravedad, la mas antigua primero."""
    if df is None or df.empty:
        return pd.DataFrame() if df is None else df.iloc[0:0]
    abiertas = df[df["estado"].isin(ESTADOS_INCIDENCIA_ABIERTOS)]
    if local is not None:
        abiertas = abiertas[abiertas["local"] == local]
    orden = {g: i for i, g in enumerate(GRAVEDADES_INCIDENCIA)}
    return (
        abiertas.assign(
            _r=(abiertas["estado"] == "Resuelta").astype(int),
            _g=abiertas["gravedad"].map(orden).fillna(len(orden)),
        )
        .sort_values(["_r", "_g", "timestamp"])
        .drop(columns=["_r", "_g"])
    )


def agregar_bitacora(actual, ahora, quien: str, texto: str) -> str:
    """Agrega una linea 'dd/mm HH:MM · quien · texto' al final de la bitacora (el texto va en una sola linea)."""
    previo = "" if actual is None or (isinstance(actual, float) and pd.isna(actual)) else str(actual).rstrip()
    cuerpo = " ".join(str(texto).split())
    linea = f"{pd.Timestamp(ahora):%d/%m %H:%M} · {str(quien).strip() or 'Sistema'} · {cuerpo}"
    return f"{previo}\n{linea}" if previo else linea


def lineas_bitacora(texto) -> list[str]:
    return [l.strip() for l in str(texto or "").split("\n") if l.strip()]


def _en_silencio(ahora, silencio) -> bool:
    if not silencio:
        return False
    desde, hasta = silencio
    m = pd.Timestamp(ahora).hour * 60 + pd.Timestamp(ahora).minute
    return (desde <= m or m < hasta) if desde > hasta else (desde <= m < hasta)


def incidencias_por_avisar(df: pd.DataFrame, ahora, silencio=SILENCIO_INCIDENCIAS) -> list[dict]:
    """Casos a los que el bot debe recordar ahora: los que llevan HORAS_RECORDATORIO (24 h) SIN cambiar de estado.
      - 'sin_tomar': sigue 'Reportada',
      - 'sin_resolver': esta 'En gestión',
      - 'sin_confirmar': esta 'Resuelta' y el local no confirmo.
    El aviso de cuando se reporta sale aparte (al guardar); el cambio de estado no avisa. El reloj parte del ultimo cambio
    de estado o del ultimo recordatorio, lo que sea mas reciente. De noche (`silencio`) no se manda nada: al amanecer
    sale el recordatorio pendiente."""
    if df is None or df.empty or _en_silencio(ahora, silencio):
        return []
    ahora = pd.Timestamp(ahora)
    cada = pd.Timedelta(hours=HORAS_RECORDATORIO)
    salida = []
    for _, i in df[df["estado"].isin(("Reportada", "En gestión", "Resuelta"))].iterrows():
        inicio = pd.to_datetime(i["timestamp"], errors="coerce")
        if pd.isna(inicio):
            continue
        if i["estado"] == "Reportada":
            ref, motivo = inicio, "sin_tomar"
        elif i["estado"] == "En gestión":
            ref, motivo = pd.to_datetime(i.get("ts_gestion"), errors="coerce"), "sin_resolver"
        else:
            ref, motivo = pd.to_datetime(i.get("ts_resuelto"), errors="coerce"), "sin_confirmar"
        ref = inicio if pd.isna(ref) else ref
        ultimo = pd.to_datetime(i.get("ultimo_aviso"), errors="coerce")
        if pd.notna(ultimo) and ultimo > ref:
            ref = ultimo
        if ahora >= ref + cada:
            salida.append(
                {
                    "id": str(i["id"]), "local": str(i["local"]), "tipo": str(i["tipo"]), "gravedad": str(i["gravedad"]),
                    "estado": str(i["estado"]), "motivo": motivo, "ticket": str(i.get("ticket_bcp", "") or "").strip(),
                    "minutos": (ahora - inicio).total_seconds() / 60.0,
                }
            )
    return salida


def solicitudes_por_avisar(df: pd.DataFrame, ahora, silencio=SILENCIO_INCIDENCIAS) -> list[dict]:
    """Solicitudes de efectivo o saldo que llevan HORAS_RECORDATORIO (24 h) sin cambiar de estado ('Solicitada' o
    'En proceso'). El reloj parte de la solicitud, de cuando se verifico en camara o del ultimo recordatorio, lo mas reciente."""
    if df is None or df.empty or _en_silencio(ahora, silencio):
        return []
    ahora = pd.Timestamp(ahora)
    cada = pd.Timedelta(hours=HORAS_RECORDATORIO)
    salida = []
    for _, s in df[df["estado"].isin(ESTADOS_SOLICITUD_ACTIVOS)].iterrows():
        inicio = pd.to_datetime(s["timestamp"], errors="coerce")
        if pd.isna(inicio):
            continue
        ref = inicio
        if s["estado"] == "En proceso":
            proceso = pd.to_datetime(s.get("ts_proceso"), errors="coerce")
            ref = proceso if pd.notna(proceso) else inicio
        ultimo = pd.to_datetime(s.get("ultimo_aviso"), errors="coerce")
        if pd.notna(ultimo) and ultimo > ref:
            ref = ultimo
        if ahora >= ref + cada:
            salida.append(
                {
                    "id": str(s["id"]), "local": str(s["local"]), "tipo": str(s["tipo"]), "estado": str(s["estado"]),
                    "monto": float(s.get("monto", 0) or 0), "urgente": str(s.get("urgente", "")).strip() == "Sí",
                    "solicitado_por": str(s.get("solicitado_por", "")), "minutos": (ahora - inicio).total_seconds() / 60.0,
                }
            )
    return salida


def incidencia_repetida(filas, datos: dict, ahora, segundos: int = 120):
    """Doble clic: devuelve la incidencia ya guardada si es LA MISMA (local, tipo, gravedad, quien la reporta y
    descripcion) y se mando hace menos de `segundos`."""
    def _n(x):
        return " ".join(str(x or "").split()).lower()

    for f in filas or []:
        if str(f.get("estado", "")).strip() == "Cancelada":
            continue
        if any(_n(f.get(k)) != _n(datos.get(k)) for k in ("local", "tipo", "gravedad", "reportado_por", "descripcion")):
            continue
        ts = pd.to_datetime(f.get("timestamp", ""), errors="coerce")
        if pd.notna(ts) and 0 <= (pd.Timestamp(ahora) - ts).total_seconds() < segundos:
            return f
    return None


def incidencias_previas(filas, local: str, tipo: str, ahora, dias: int = DIAS_REINCIDENCIA) -> int:
    """Cuantas veces reporto este local ese mismo tipo en los ultimos `dias` (sin contar las canceladas)."""
    desde = pd.Timestamp(ahora) - pd.Timedelta(days=dias)
    n = 0
    for f in filas or []:
        if str(f.get("local", "")).strip() != str(local).strip() or str(f.get("tipo", "")).strip() != str(tipo).strip():
            continue
        if str(f.get("estado", "")).strip() == "Cancelada":
            continue
        ts = pd.to_datetime(f.get("timestamp", ""), errors="coerce")
        if pd.notna(ts) and ts >= desde:
            n += 1
    return n


def reincidencias(df: pd.DataFrame, desde) -> pd.DataFrame:
    """Local + tipo que se repiten (2 o mas veces) desde `desde`: es la evidencia para reclamar al proveedor
    o a BCP. Columnas: local, tipo, veces, ultima."""
    columnas = ["local", "tipo", "veces", "ultima"]
    if df is None or df.empty:
        return pd.DataFrame(columns=columnas)
    d = df[(df["estado"] != "Cancelada") & (df["timestamp"] >= pd.Timestamp(desde))]
    if d.empty:
        return pd.DataFrame(columns=columnas)
    g = d.groupby(["local", "tipo"]).agg(veces=("id", "size"), ultima=("timestamp", "max")).reset_index()
    return g[g["veces"] >= 2].sort_values(["veces", "ultima"], ascending=False).reset_index(drop=True)[columnas]


def texto_alerta_incidencia(d: dict, previas: int = 0, enlace: str = "") -> str:
    """Aviso de Telegram cuando un local reporta una incidencia (un dato por linea)."""
    grav = str(d["gravedad"])
    lineas = [
        f"{ICONO_GRAVEDAD.get(grav, '⚪')} {d['local']}: {FRASE_GRAVEDAD.get(grav, grav.lower())}",
        f"{etiqueta_tipo_incidencia(d['tipo'])}",
        f"👤 {d['reportado_por']}",
    ]
    if str(d.get("descripcion", "")).strip():
        lineas.append(f"📝 {str(d['descripcion']).strip()}")
    if previas:
        lineas.append(f"📌 Es la {previas + 1}.ª vez en {DIAS_REINCIDENCIA} días que {d['local']} reporta «{d['tipo']}».")
    lineas.append(f"⏱ Si nadie cambia su estado, te lo recuerdo en {HORAS_RECORDATORIO} h.")
    lineas.append("Atiéndelo en Dashboard → 🛠️ Soporte." + (f"\n{enlace}" if enlace else ""))
    return "\n".join(lineas)


# ---------------------------------------------------------------------
# Justificacion OBLIGATORIA de una diferencia al CERRAR.
#
# Si al cerrar un corte la caja no cuadra con su Apertura (mas de UMBRAL_VERDE), quien cierra no puede guardar sin:
#   1) confirmar que RECONTO todo el efectivo y la tarjeta,
#   2) elegir la CAUSA, y explicar que paso (una frase, no una letra),
#   3) si fue un retiro o ingreso de efectivo, el NOMBRE de quien lo autorizo.
# La regla se valida en la pagina (para guiar) y tambien al guardar (para que nadie la salte). La causa queda en el Cierre
# y viaja a la alerta de Telegram, al Dashboard y al reporte PDF: administracion llega con la version del cajero.
# ---------------------------------------------------------------------
CAUSA_MOVIMIENTO = "Retiro o ingreso de efectivo"
CAUSAS_DIFERENCIA = [
    CAUSA_MOVIMIENTO,
    "Error de conteo o de registro",
    "Vuelto o pago mal dado a un cliente",
    "Billete falso o dañado",
    "Operación pendiente o devuelta",
    "No sé qué pasó",
]
MIN_CARACTERES_DETALLE = 10


def requiere_justificacion(diferencia) -> bool:
    """True si la diferencia (Cierre - Apertura) es 'roja': mas de UMBRAL_VERDE en cualquier sentido."""
    try:
        d = float(diferencia)
    except (TypeError, ValueError):
        return False
    return d == d and abs(d) > UMBRAL_VERDE


def _una_linea(texto) -> str:
    """Una sola linea, sin el separador ' | ' (con el que se juntan las observaciones)."""
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    return " ".join(str(texto).replace("|", "/").split())


def texto_detalle_justificacion(detalle, autorizo="") -> str:
    """Lo que se guarda en 'detalle_diferencia': la explicacion y, si hubo, 'quien autorizo'."""
    base = _una_linea(detalle)
    quien = _una_linea(autorizo)
    return f"{base} (autorizó: {quien})" if quien else base


def validar_justificacion(diferencia, recontado, causa, detalle, autorizo=None) -> list[str]:
    """Lo que falta para poder guardar el Cierre ([] = todo en orden, o no hace falta justificar). `autorizo` es el nombre
    escrito; si es None (al guardar, con lo ya armado) se busca dentro del detalle: 'texto (autorizó: Nombre)'."""
    return _validar_explicacion(
        diferencia, recontado, causa, detalle, autorizo, CAUSAS_DIFERENCIA, CAUSA_MOVIMIENTO,
        "Elige la causa de la diferencia.",
    )


# ---------------------------------------------------------------------
# Justificacion OBLIGATORIA al ABRIR (la "recepcion" de la caja): quien abre cuenta antes de empezar y, si lo que contó no
# coincide con lo que dejo el ultimo Cierre (mas de UMBRAL_VERDE, faltando O sobrando), no puede guardar la Apertura sin:
#   1) confirmar que RECONTO,  2) decir que encontro (recibio la caja asi, o hubo un retiro/ingreso autorizado entre turnos),
#   3) explicarlo en una frase (y, si fue un movimiento, el nombre de quien lo autorizo),  4) subir la FOTO del efectivo contado.
# La diferencia se sigue cargando a quien CERRO (la "entrega"): quien abre deja constancia de lo que recibio, como un acta.
# ---------------------------------------------------------------------
RESOLUCION_RECIBI_ASI = "Recibí la caja así: la diferencia viene del turno anterior"
RESOLUCION_MOVIMIENTO_ENTREGA = "Hubo un retiro o ingreso autorizado entre turnos"
RESOLUCIONES_ENTREGA = [RESOLUCION_RECIBI_ASI, RESOLUCION_MOVIMIENTO_ENTREGA]


def _validar_explicacion(diferencia, recontado, causa, detalle, autorizo, causas, movimiento, que_elegir, foto=None) -> list[str]:
    """Nucleo comun de validar_justificacion (Cierre) y validar_recepcion (Apertura). `foto`: None = no se pide;
    True/False = se pide y esta/no esta."""
    if not requiere_justificacion(diferencia):
        return []
    errores = []
    if not recontado:
        errores.append("Marca que recontaste todo el efectivo y la tarjeta antes de guardar.")
    causa = str(causa or "").strip()
    if causa not in causas:
        errores.append(que_elegir)
    texto = _una_linea(detalle)
    cuerpo = re.sub(r"\(autorizó:[^)]*\)", "", texto).strip()
    if len(cuerpo) < MIN_CARACTERES_DETALLE:
        errores.append(f"Explica qué pasó (al menos {MIN_CARACTERES_DETALLE} letras): una frase, no una palabra.")
    if causa == movimiento:
        if autorizo is None:
            m = re.search(r"autorizó:\s*([^)]+)\)", texto)
            quien = m.group(1).strip() if m else ""
        else:
            quien = _una_linea(autorizo)
        if not quien:
            errores.append("Escribe el nombre de quien autorizó el retiro o ingreso de efectivo.")
    if foto is not None and not foto:
        errores.append("Sube la foto del efectivo que contaste (es obligatoria cuando hay diferencia).")
    return errores


def validar_recepcion(diferencia, recontado, resolucion, detalle, foto, autorizo=None) -> list[str]:
    """Lo que falta para poder guardar una APERTURA que no coincide con el ultimo Cierre ([] = en orden o no hace falta)."""
    return _validar_explicacion(
        diferencia, recontado, resolucion, detalle, autorizo, RESOLUCIONES_ENTREGA, RESOLUCION_MOVIMIENTO_ENTREGA,
        "Elige qué encontraste al contar.", foto=bool(foto),
    )


def _texto_recepcion(reg) -> str:
    """'Recepción: <lo que encontro> — <explicacion>' de una Apertura que se justifico (vacio si no hubo)."""
    if reg is None:
        return ""
    causa = _una_linea(reg.get("causa_diferencia", ""))
    if not causa:
        return ""
    detalle = _una_linea(reg.get("detalle_diferencia", ""))
    return f"Recepción: {causa}" + (f" — {detalle}" if detalle else "")


# ---------------------------------------------------------------------
# Ayudas para investigar una diferencia
# ---------------------------------------------------------------------
COLUMNAS_DENOMINACION = [
    ("billetes_200", "billetes de S/ 200"), ("billetes_100", "billetes de S/ 100"), ("billetes_50", "billetes de S/ 50"),
    ("billetes_20", "billetes de S/ 20"), ("billetes_10", "billetes de S/ 10"), ("monedas_5", "monedas de S/ 5"),
    ("monedas_2", "monedas de S/ 2"), ("monedas_1", "monedas de S/ 1"), ("monedas_050", "monedas de S/ 0.50"),
    ("monedas_020", "monedas de S/ 0.20"), ("monedas_010", "monedas de S/ 0.10"),
]


def _num(valor) -> float:
    v = pd.to_numeric(valor, errors="coerce")
    return 0.0 if pd.isna(v) else float(v)


def pista_diferencia(antes, despues) -> str:
    """Una pista corta de DONDE esta la diferencia entre dos conteos (dict o fila con las columnas de billetes/monedas,
    'tarjeta' y 'total'): si todo el cambio esta en una sola denominacion (o en la tarjeta), o si coincide con una. Vacio si
    no hay una pista clara."""
    if antes is None or despues is None:
        return ""
    cambios = []
    for col, etiqueta in COLUMNAS_DENOMINACION:
        d = _num(despues.get(col)) - _num(antes.get(col))
        if abs(d) > 0.005:
            cambios.append((etiqueta, d))
    d_tarjeta = _num(despues.get("tarjeta")) - _num(antes.get("tarjeta"))
    if abs(d_tarjeta) > 0.005:
        cambios.append(("la tarjeta", d_tarjeta))
    total = _num(despues.get("total")) - _num(antes.get("total"))
    if not cambios or abs(total) <= UMBRAL_VERDE:
        return ""
    if len(cambios) == 1:
        etiqueta, d = cambios[0]
        return f"Todo el cambio está en {etiqueta} ({d:+,.2f}): revisa ahí primero."
    exactos = [etiqueta for etiqueta, d in cambios if abs(d - total) < 0.005]
    if exactos:
        return f"La diferencia ({total:+,.2f}) coincide con el cambio en {exactos[0]}: revisa ahí primero."
    return ""


def texto_ventana(desde, hasta, rotulo_desde: str, rotulo_hasta: str) -> str:
    """'cerrado 02/12 21:10 → abierto 03/12 08:07 (10 h 57 min)': el tramo de tiempo para revisar la camara."""
    d, h = pd.to_datetime(desde, errors="coerce"), pd.to_datetime(hasta, errors="coerce")
    if pd.isna(d) or pd.isna(h):
        return ""
    return f"{rotulo_desde} {d:%d/%m %H:%M} → {rotulo_hasta} {h:%d/%m %H:%M} ({texto_espera(minutos_entre(d, h))})"


def _fila_de(registros: pd.DataFrame, id_):
    if registros is None or registros.empty or not str(id_ or "").strip():
        return None
    sub = registros[registros["id"].astype(str) == str(id_)]
    return None if sub.empty else sub.iloc[-1]


# ---------------------------------------------------------------------
# Conformidad hecha por el PROPIO trabajador, con plazo de 48 horas.
#
# A cada persona se le cargan las diferencias rojas (sin autorizar) de sus cortes (a quien abrio) y de sus entregas (a quien
# cerro). Desde que se detectan tiene HORAS_PLAZO_CONFORMIDAD horas para decir si esta conforme o no (con un comentario si no);
# pasado el plazo se considera NOTIFICADO (queda constancia de que se le aviso y no respondio). La respuesta se guarda en la hoja
# Conformidades, igual que las que registra administracion.
# ---------------------------------------------------------------------
HORAS_PLAZO_CONFORMIDAD = 48
COLUMNAS_PENDIENTE = [
    "tipo", "id_cierre", "fecha", "local", "detalle", "diferencia", "anotado", "momento", "plazo_hasta",
    "conformidad", "fecha_conformidad", "situacion",
]
SITUACION_PENDIENTE, SITUACION_VENCIDA, SITUACION_RESPONDIDA = "pendiente", "vencida", "respondida"


def pendientes_de_conformidad(cortes, saltos, persona, conformidades, ahora) -> pd.DataFrame:
    """Las diferencias rojas SIN autorizar que se le cargan a `persona`, cada una con lo que se anoto, cuando se detecto, su plazo y
    su situacion: 'pendiente' (dentro de las 48 h), 'vencida' (paso el plazo sin respuesta) o 'respondida'. `cortes` y `saltos` deben
    venir de marcar_autorizados(). Mas recientes primero."""
    clave = str(persona or "").strip().lower()
    if not clave:
        return pd.DataFrame(columns=COLUMNAS_PENDIENTE)
    filas = []
    if cortes is not None and not cortes.empty:
        for _, c in cortes.iterrows():
            if str(c.get("nombre", "")).strip().lower() != clave or pd.isna(c["diferencia"]):
                continue
            if abs(float(c["diferencia"])) <= UMBRAL_VERDE or bool(c.get("_autorizado", False)):
                continue
            filas.append({
                "tipo": "Corte", "id_cierre": str(c.get("id_cierre", "") or ""), "fecha": c["fecha"], "local": c["local"],
                "detalle": f"{c['turno']} · corte {c['corte']} ({c['hora_apertura']}–{c['hora_cierre']})",
                "diferencia": float(c["diferencia"]), "anotado": _una_linea(c.get("observaciones", "")),
                "momento": _momento(c["fecha"], c.get("hora_cierre")),
            })
    if saltos is not None and not saltos.empty:
        for _, s in saltos.iterrows():
            if str(s.get("nombre_cierre", "")).strip().lower() != clave or pd.isna(s["diferencia"]):
                continue
            if abs(float(s["diferencia"])) <= UMBRAL_VERDE or bool(s.get("_autorizado", False)):
                continue
            filas.append({
                "tipo": "Entrega de caja", "id_cierre": str(s.get("id_cierre", "") or ""), "fecha": s["fecha_cierre"],
                "local": s["local"],
                "detalle": (f"cierre {s['turno_cierre']} {s['hora_cierre']} → apertura {_dia(s['fecha_apertura'])} "
                            f"{s['hora_apertura']} ({s['nombre_apertura'] or '—'})"),
                "diferencia": float(s["diferencia"]), "anotado": _una_linea(s.get("recepcion", "")),
                "momento": _momento(s["fecha_apertura"], s.get("hora_apertura")),
            })
    if not filas:
        return pd.DataFrame(columns=COLUMNAS_PENDIENTE)
    salida = pd.DataFrame(filas)
    salida = con_conformidad(salida.assign(persona=persona), conformidades)[
        ["tipo", "id_cierre", "fecha", "local", "detalle", "diferencia", "anotado", "momento", "conformidad", "fecha_conformidad"]
    ]
    salida["plazo_hasta"] = salida["momento"] + pd.Timedelta(hours=HORAS_PLAZO_CONFORMIDAD)
    ahora = pd.Timestamp(ahora)
    salida["situacion"] = [
        SITUACION_RESPONDIDA if conf in ("Aceptó", "No aceptó")
        else (SITUACION_VENCIDA if ahora >= plazo else SITUACION_PENDIENTE)
        for conf, plazo in zip(salida["conformidad"], salida["plazo_hasta"])
    ]
    return salida.sort_values("momento", ascending=False, kind="stable").reset_index(drop=True)[COLUMNAS_PENDIENTE]


# ---------------------------------------------------------------------
# Cruce con las SOLICITUDES de efectivo o saldo (pista al justificar una diferencia)
# ---------------------------------------------------------------------
def solicitudes_en_ventana(solicitudes, local: str, desde, hasta, diferencia=None) -> list[str]:
    """Los pedidos de efectivo o saldo de ese local que se verificaron en camara ('En proceso') o se completaron dentro del tramo de
    tiempo de la diferencia: una pista de por que no cuadra (por ejemplo, el efectivo salio de la caja y la transferencia aun no se
    hizo). Si el monto coincide con la diferencia, lo dice. Lista vacia si no hubo ninguno."""
    if solicitudes is None or solicitudes.empty:
        return []
    d, h = pd.to_datetime(desde, errors="coerce"), pd.to_datetime(hasta, errors="coerce")
    if pd.isna(d) or pd.isna(h):
        return []
    salida = []
    for _, s in solicitudes[solicitudes["local"] == local].iterrows():
        estado = str(s.get("estado", "")).strip()
        if estado not in ("En proceso", "Completada"):
            continue
        momento = pd.to_datetime(s.get("ts_completado") if estado == "Completada" else s.get("ts_proceso"), errors="coerce")
        if pd.isna(momento) or not (d <= momento <= h):
            continue
        monto = _num(s.get("monto"))
        coincide = diferencia is not None and abs(abs(_num(diferencia)) - monto) < 0.5
        salida.append(
            f"Pedido de {str(s.get('tipo', '')).lower()} por S/ {monto:,.2f}, {estado.lower()} el {momento:%d/%m %H:%M}"
            + (": coincide con la diferencia" if coincide else "")
        )
    return salida


# ---------------------------------------------------------------------
# Patrones: quien acumula diferencias o repite el mismo monto
# ---------------------------------------------------------------------
MINIMO_PATRON = 3  # diferencias sin autorizar de una misma persona para que cuente como patron


def patrones_en_items(items: pd.DataFrame, minimo: int = MINIMO_PATRON) -> list[dict]:
    """`items`: lo que devuelve items_ticket() de las diferencias SIN autorizar de un periodo. Devuelve, por persona con `minimo` o
    mas diferencias, cuantas son, cuanto faltó y sobró, si TODAS son faltantes y si algun monto se repite. Las de mas arriba primero."""
    if items is None or items.empty:
        return []
    salida = []
    for persona, g in items.groupby("persona", sort=False):
        if len(g) < minimo:
            continue
        difs = g["diferencia"].astype(float)
        montos = difs.abs().round(2).value_counts()
        repetidos = [(float(m), int(n)) for m, n in montos.items() if n >= 2]
        salida.append({
            "persona": persona, "local": g["local"].mode().iloc[0], "n": int(len(g)),
            "faltantes": float(-difs[difs < 0].sum()), "sobrantes": float(difs[difs > 0].sum()),
            "solo_faltantes": bool((difs < 0).all()),
            "repetido": max(repetidos, key=lambda x: (x[1], x[0])) if repetidos else None,
        })
    return sorted(salida, key=lambda p: (-p["n"], -p["faltantes"]))


# ---------------------------------------------------------------------
# Decisiones sobre una diferencia: AUTORIZAR (queda un ajuste, como en el Dashboard), RECHAZAR (se descuenta) y quedar en la
# hoja de AUDITORIA con quien, desde donde y cuando. Un "caso" es una diferencia: un corte (se identifica por el id de su Cierre) o
# una entrega de caja (tambien por el id del Cierre que la origina).
# ---------------------------------------------------------------------
MOTIVOS_AUTORIZACION = [
    "Retiro o ingreso autorizado por administración",
    "Error de registro ya corregido",
    "Explicado por el trabajador",
    "Lo asume la empresa",
]
ACCION_AUTORIZO, ACCION_RECHAZO, ACCION_REABRIO = "Autorizó", "Rechazó", "Reabrió"
CLASE_CORTE, CLASE_ENTREGA = "c", "e"  # como viajan en los botones de Telegram
COLUMNAS_ABIERTAS = ["clase", "tipo", "id_cierre", "local", "fecha", "persona", "diferencia", "momento", "detalle"]


# El ESTADO de una diferencia, con las mismas palabras en la app, en Telegram y en los PDF. No se guarda: se calcula de los
# ajustes (autorizada) y de la ultima decision de la hoja Auditoria (rechazada). Sin decision, sea cual sea el monto, esta
# "En observación".
DEC_OBSERVACION, DEC_AUTORIZADA, DEC_RECHAZADA = "En observación", "Autorizada", "Rechazada"
ESTADOS_DECISION = [DEC_OBSERVACION, DEC_RECHAZADA, DEC_AUTORIZADA]


def estado_decision(autorizada: bool = False, rechazada: bool = False) -> str:
    if autorizada:
        return DEC_AUTORIZADA
    return DEC_RECHAZADA if rechazada else DEC_OBSERVACION


COLUMNAS_DECISION = ["clase", "tipo", "id_cierre", "local", "fecha", "turno", "persona", "diferencia", "estado"]


def lista_de_diferencias(registros: pd.DataFrame, ajustes, rechazadas: set, desde, hasta, umbral: float = UMBRAL_VERDE) -> pd.DataFrame:
    """Todas las diferencias de mas de `umbral` entre `desde` y `hasta` (cortes por la fecha del turno; entregas por la del
    Cierre), cada una con su estado. Mas recientes primero."""
    if registros is None or registros.empty:
        return pd.DataFrame(columns=COLUMNAS_DECISION)
    reg = registros[(registros["fecha"] >= desde) & (registros["fecha"] <= hasta)]
    cortes, saltos = marcar_autorizados(calcular_cortes(reg, ["local", "fecha", "turno"]), calcular_saltos(registros), ajustes)
    rechazadas = rechazadas or set()
    filas = []
    for clase, tipo, tabla, col_fecha, col_turno, col_persona in (
        (CLASE_CORTE, "Corte", cortes, "fecha", "turno", "nombre"),
        (CLASE_ENTREGA, "Entrega de caja", saltos, "fecha_cierre", "turno_cierre", "nombre_cierre"),
    ):
        if tabla is None or tabla.empty:
            continue
        for _, f in tabla.iterrows():
            d, id_c = f["diferencia"], str(f.get("id_cierre", "") or "")
            if pd.isna(d) or abs(float(d)) <= umbral or not (desde <= f[col_fecha] <= hasta):
                continue
            filas.append({
                "clase": clase, "tipo": tipo, "id_cierre": id_c, "local": f["local"], "fecha": f[col_fecha], "turno": f[col_turno],
                "persona": f[col_persona], "diferencia": float(d),
                "estado": estado_decision(bool(f["_autorizado"]), (tipo, id_c) in rechazadas),
            })
    if not filas:
        return pd.DataFrame(columns=COLUMNAS_DECISION)
    salida = pd.DataFrame(filas, columns=COLUMNAS_DECISION)
    return salida.sort_values(["fecha", "local"], ascending=[False, True], kind="stable").reset_index(drop=True)


def rechazadas_de(auditoria) -> set:
    """Los casos (tipo, id_cierre) cuya ULTIMA decision registrada es 'Rechazó' (si despues se autorizo o reabrio, ya no)."""
    if auditoria is None or auditoria.empty:
        return set()
    ultimas: dict = {}
    for _, f in auditoria.sort_values("timestamp", kind="stable").iterrows():
        id_cierre = str(f.get("id_cierre", "") or "").strip()
        if id_cierre:
            ultimas[(str(f.get("tipo", "")).strip(), id_cierre)] = str(f.get("accion", "")).strip()
    return {clave for clave, accion in ultimas.items() if accion == ACCION_RECHAZO}


def caso_de_diferencia(registros: pd.DataFrame, ajustes, clase: str, id_cierre) -> dict | None:
    """Los datos de UNA diferencia, tal como estan ahora (con lo ya autorizado): quien, cuanto, cuanto falta por explicar y el
    ajuste que la autorizaria. `clase`: 'c' (corte) o 'e' (entrega). None si no se encuentra."""
    id_cierre = str(id_cierre or "").strip()
    if registros is None or registros.empty or not id_cierre:
        return None
    fila = registros[registros["id"].astype(str) == id_cierre]
    if fila.empty:
        return None
    de_local = registros[registros["local"] == fila.iloc[-1]["local"]]
    cortes, saltos = marcar_autorizados(calcular_cortes(de_local, ["local", "fecha", "turno"]), calcular_saltos(de_local), ajustes)
    if clase == CLASE_CORTE:
        sel = cortes[cortes["id_cierre"].astype(str) == id_cierre] if not cortes.empty else cortes
        if sel.empty:
            return None
        c = sel.iloc[-1]
        return {
            "clase": clase, "tipo": "Corte", "id_cierre": id_cierre, "local": c["local"], "fecha": c["fecha"], "turno": c["turno"],
            "persona": c["nombre"], "diferencia": _num(c["diferencia"]), "restante": round(_num(c["_restante"]), 2),
            "autorizado": bool(c["_autorizado"]), "ajustado": round(_num(c["_ajuste"]), 2),
            "ajuste": {"local": c["local"], "fecha": c["fecha"].isoformat(), "turno": c["turno"], "salto_id_cierre": ""},
        }
    if clase == CLASE_ENTREGA:
        sel = saltos[saltos["id_cierre"].astype(str) == id_cierre] if not saltos.empty else saltos
        if sel.empty:
            return None
        s = sel.iloc[-1]
        return {
            "clase": clase, "tipo": "Entrega de caja", "id_cierre": id_cierre, "local": s["local"], "fecha": s["fecha_cierre"],
            "turno": s["turno_cierre"], "persona": s["nombre_cierre"], "diferencia": _num(s["diferencia"]),
            "restante": round(_num(s["_restante"]), 2), "autorizado": bool(s["_autorizado"]),
            "ajustado": round(_num(s["_ajuste"]), 2),
            "ajuste": {"local": s["local"], "fecha": s["fecha_cierre"].isoformat(), "turno": "", "salto_id_cierre": id_cierre},
        }
    return None


def diferencias_abiertas(cortes, saltos, rechazadas: set, umbral: float = UMBRAL_ALERTA_DIFERENCIA) -> pd.DataFrame:
    """Las diferencias de mas de `umbral` que NO estan autorizadas ni rechazadas (siguen abiertas), con el momento en que se
    detectaron (el Cierre para un corte; la Apertura para una entrega). `cortes` y `saltos` vienen de marcar_autorizados()."""
    filas = []
    if cortes is not None and not cortes.empty:
        for _, c in cortes.iterrows():
            id_c = str(c.get("id_cierre", "") or "")
            if pd.isna(c["diferencia"]) or abs(float(c["diferencia"])) <= umbral or bool(c.get("_autorizado", False)):
                continue
            if ("Corte", id_c) in rechazadas:
                continue
            filas.append({
                "clase": CLASE_CORTE, "tipo": "Corte", "id_cierre": id_c, "local": c["local"], "fecha": c["fecha"],
                "persona": c["nombre"], "diferencia": float(c["diferencia"]),
                "momento": _momento(c["fecha"], c.get("hora_cierre")), "detalle": f"{c['turno']} · corte {c['corte']}",
            })
    if saltos is not None and not saltos.empty:
        for _, s in saltos.iterrows():
            id_c = str(s.get("id_cierre", "") or "")
            if pd.isna(s["diferencia"]) or abs(float(s["diferencia"])) <= umbral or bool(s.get("_autorizado", False)):
                continue
            if ("Entrega de caja", id_c) in rechazadas:
                continue
            filas.append({
                "clase": CLASE_ENTREGA, "tipo": "Entrega de caja", "id_cierre": id_c, "local": s["local"], "fecha": s["fecha_cierre"],
                "persona": s["nombre_cierre"], "diferencia": float(s["diferencia"]),
                "momento": _momento(s["fecha_apertura"], s.get("hora_apertura")),
                "detalle": f"cierre {s['turno_cierre']} → apertura {s['turno_apertura']}",
            })
    if not filas:
        return pd.DataFrame(columns=COLUMNAS_ABIERTAS)
    return pd.DataFrame(filas, columns=COLUMNAS_ABIERTAS).sort_values("momento", kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------------
# Ciclo de descuentos: cada trabajador tiene el suyo (dia de corte y dia de pago, en la hoja Personal)
# ---------------------------------------------------------------------
# Las diferencias de caja se liquidan por ciclos que terminan en el dia de corte de cada trabajador, para que el descuento llegue a
# su pago (los incentivos y metas siguen siendo por mes calendario, aparte). Ya NO hay un corte unico (antes, el 28): quien
# todavia no tiene su ciclo configurado se liquida por mes calendario (corte = fin de mes) hasta que se le fije el suyo.
DIA_CORTE_CICLO = 31   # fin de mes: el ciclo de quien no tiene uno configurado
_MESES_CICLO = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _ultimo_dia_mes(f) -> int:
    import calendar
    return calendar.monthrange(f.year, f.month)[1]


def _mes_anterior(f):
    """El primer dia del mes anterior a f."""
    primero = f.replace(day=1)
    return (primero - _un_dia()).replace(day=1)


def _un_dia():
    import datetime as _dt
    return _dt.timedelta(days=1)


def etiqueta_ciclo(desde, hasta) -> str:
    return f"{desde.day} {_MESES_CICLO[desde.month - 1]} – {hasta.day} {_MESES_CICLO[hasta.month - 1]} {hasta.year}"


def ciclo_cerrado(hoy, corte: int = DIA_CORTE_CICLO):
    """(desde, hasta, etiqueta) del ultimo ciclo YA cerrado: el que termina en el ultimo dia `corte` anterior a hoy.
    Si hoy es el ultimo dia del mes y es el corte (28 de febrero), ese ciclo se da por cerrado."""
    este = hoy.replace(day=min(corte, _ultimo_dia_mes(hoy)))
    if hoy > este or (hoy == este and hoy.day == _ultimo_dia_mes(hoy)):
        fin = este
    else:
        ant = _mes_anterior(hoy)
        fin = ant.replace(day=min(corte, _ultimo_dia_mes(ant)))
    ant_fin = _mes_anterior(fin)
    inicio = ant_fin.replace(day=min(corte, _ultimo_dia_mes(ant_fin))) + _un_dia()
    return inicio, fin, etiqueta_ciclo(inicio, fin)


def ciclo_en_curso(hoy, corte: int = DIA_CORTE_CICLO):
    """(desde, hasta, etiqueta) del ciclo que sigue al ultimo cerrado; `hasta` es el proximo dia de corte (o hoy si
    todavia no llega, se ve hasta hoy). Sirve para cualquier dia de corte (1 a 31; 31 = ultimo dia del mes)."""
    _, fin_cerrado, _ = ciclo_cerrado(hoy, corte)
    inicio = fin_cerrado + _un_dia()
    sig = (fin_cerrado.replace(day=1) + 32 * _un_dia()).replace(day=1)   # el mes que sigue al del ultimo corte
    fin = sig.replace(day=min(corte, _ultimo_dia_mes(sig)))
    return inicio, fin, etiqueta_ciclo(inicio, fin)


def dias_para_corte(hoy, corte: int = DIA_CORTE_CICLO) -> int:
    """Dias que faltan para que cierre el ciclo en curso (0 = hoy es el corte)."""
    return (ciclo_en_curso(hoy, corte)[1] - hoy).days


# ---------------------------------------------------------------------
# Ciclo PROPIO de cada trabajador: no todos cobran el dia 1. Cada uno puede tener su dia de corte (ultimo dia que cuenta en
# el ciclo; 31 = fin de mes) y su dia de pago (dia del mes en que cobra). Sin configurar: fin de mes y pago el dia 1.
# ---------------------------------------------------------------------
CICLO_POR_DEFECTO = (DIA_CORTE_CICLO, 1)   # (dia de corte, dia de pago)


def dia_valido(valor):
    """Un dia del mes (1 a 31) a partir de lo que haya escrito en la hoja; None si esta vacio o no es un dia."""
    texto = str(valor if valor is not None else "").strip().lower()
    if texto in ("fin", "fin de mes", "ultimo", "último", "final"):
        return 31
    try:
        dia = int(float(texto.replace(",", ".")))
    except ValueError:
        return None
    return dia if 1 <= dia <= 31 else None


def normalizar_ciclo(corte=None, pago=None) -> tuple[int, int]:
    """(dia de corte, dia de pago) completando lo que falte: sin nada, fin de mes y pago el 1; solo el pago, el corte 3 dias
    antes (pago 15 -> corte 12; pago 31 -> corte 28; pago 1, 2 o 3 -> fin de mes); solo el corte, el pago 3 dias despues
    (corte 28 o mas -> dia 1)."""
    c, p = dia_valido(corte), dia_valido(pago)
    if c is None and p is None:
        return CICLO_POR_DEFECTO
    if c is None:
        c = p - 3 if p > 3 else 31
    if p is None:
        p = 1 if c >= 28 else c + 3
    return c, p


def fecha_pago(fin, dia_pago: int):
    """El dia en que se paga un ciclo que cierra en `fin`: la primera fecha con ese dia del mes DESPUES del corte
    (dia 31 en un mes de 30 dias = el ultimo dia)."""
    este = fin.replace(day=min(dia_pago, _ultimo_dia_mes(fin)))
    if este > fin:
        return este
    sig = (fin.replace(day=1) + 32 * _un_dia()).replace(day=1)
    return sig.replace(day=min(dia_pago, _ultimo_dia_mes(sig)))


def momentos_del_ciclo(hoy, corte: int, pago: int) -> dict:
    """Las fechas del ultimo ciclo YA cerrado de ese corte/pago: desde, fin (corte), dia_pago y vispera (el dia anterior al
    pago): cuando se manda la liquidacion."""
    desde, fin, etiqueta = ciclo_cerrado(hoy, corte)
    dia_pago = fecha_pago(fin, pago)
    vispera = dia_pago - _un_dia()
    return {"desde": desde, "fin": fin, "etiqueta": etiqueta, "dia_pago": dia_pago, "vispera": vispera}


def etiqueta_grupo_ciclo(corte: int, pago: int) -> str:
    """Una frase corta: 'corte el 15, paga el 20' (31 = fin de mes)."""
    def _d(x):
        return "fin de mes" if x == 31 else f"el {x}"
    return f"corte {_d(corte)}, paga {_d(pago)}"
