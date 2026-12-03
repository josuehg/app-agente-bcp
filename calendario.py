"""El dia de pago de cada trabajador sale de la app Calendario (Control Compras): Gastos -> Planilla (todos los grupos).

Solo se LEE Calendario, y de alli solo importa el "Dia N" de cada gasto. Aqui no se escribe nada ni se usa streamlit ni
Google (para probarlo con pytest): sheets_utils.py aplica los cambios en la hoja Personal."""

import json
import re
import unicodedata
import urllib.parse
import urllib.request
from datetime import date

from cuadre import dia_valido

CATEGORIA = "Planilla"
# Palabras del nombre del gasto que no son el nombre de la persona ("SUELDO BCP NOEMI TARDES" -> noemi).
_NO_SON_NOMBRE = {"sueldo", "cajero", "cajera", "bcp", "agente", "agentes", "tecnico", "tecnica", "pago", "turno", "de", "tarde", "tardes", "manana", "mananas"}


def _sin_tildes(texto) -> str:
    return unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()


def _palabras(texto) -> list[str]:
    return re.findall(r"[a-z0-9]+", _sin_tildes(texto).lower())


def _clave_local(local) -> str:
    """'FERRER 213' (Calendario) y 'Fer213-H6325' (Agente) son el mismo local, igual que 'ZOLEZZI B' y 'ZolB-H4863':
    se quita el codigo del agente y quedan las tres primeras letras + lo que sigue (numero o letra)."""
    nombre = _sin_tildes(local).split("-")[0]
    partes = [p.lower() for p in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", nombre)]
    return partes[0][:3] + "".join(partes[1:]) if partes else ""


def leer_gastos(url: str, clave: str, abrir=urllib.request.urlopen) -> list[dict]:
    """Las plantillas de gasto fijo de Calendario (solo lectura, por la API REST de Supabase)."""
    consulta = urllib.parse.urlencode({"select": "name,category,branch,pay_day,frequency,active,end_month"})
    pedido = urllib.request.Request(
        f"{url.rstrip('/')}/rest/v1/fixed_expenses?{consulta}",
        headers={"apikey": clave, "Authorization": f"Bearer {clave}", "Accept": "application/json"},
    )
    with abrir(pedido, timeout=10) as respuesta:
        return json.load(respuesta)


def gastos_de_planilla(gastos: list[dict], hoy: date) -> list[dict]:
    """Los gastos activos y vigentes de la categoria Planilla."""
    mes = hoy.replace(day=1).isoformat()
    return [
        g for g in gastos
        if _palabras(g.get("category")) == _palabras(CATEGORIA)
        and g.get("active", True)
        and not (g.get("end_month") and str(g["end_month"]) < mes)
    ]


def _buscar_persona(gasto: dict, filas: list[dict]) -> list[dict]:
    """Las filas de Personal que corresponden a un gasto: el nombre del gasto debe estar en el nombre oficial o en un alias.
    Si calzan dos personas distintas, decide el local."""
    buscado = {p for p in _palabras(gasto.get("name")) if p not in _NO_SON_NOMBRE}
    if not buscado:
        return []
    calzan = [
        f for f in filas
        if any(buscado <= set(_palabras(n)) for n in [f["nombre"], *str(f.get("alias", "")).split("|")])
    ]
    if len({f["nombre"] for f in calzan}) > 1:
        del_local = [f for f in calzan if _clave_local(f.get("local")) == _clave_local(gasto.get("branch"))]
        calzan = del_local or calzan
    return calzan


def corte_para(dia_pago: int) -> int:
    """El corte es un dia antes del pago (pago el 1 = fin de mes). No pasa de 27 para que quien cobra el 29, 30 o 31 no
    se quede sin su pago en febrero."""
    return 31 if dia_pago == 1 else min(dia_pago - 1, 27)


def planificar(gastos: list[dict], personal: list[dict]) -> tuple[list[dict], list[str]]:
    """(cambios, avisos). Cada cambio es una fila de Personal con su nuevo dia de pago y su corte. Ante la duda no se
    cambia nada y se explica en los avisos."""
    filas = [f for f in personal if f.get("nombre") and str(f.get("activo", "")).strip().lower() not in ("no", "false", "0")]
    dias: dict[str, list] = {}   # nombre -> [(dia, si el gasto es de su local habitual)]
    filas_de: dict[str, list] = {}
    gastos_de: dict[str, list] = {}
    avisos: list[str] = []
    sin_persona: list[str] = []

    for g in gastos:
        etiqueta = f"{g.get('name')} ({g.get('branch') or 'sin local'})"
        calzan = _buscar_persona(g, filas)
        nombres = sorted({f["nombre"] for f in calzan})
        if not nombres:
            sin_persona.append(etiqueta)
            continue
        if len(nombres) > 1:
            avisos.append(f"{etiqueta}: puede ser {' o '.join(nombres)}. Agrega un alias que los distinga.")
            continue
        dia = dia_valido(g.get("pay_day"))
        if dia is None:
            avisos.append(f"{etiqueta}: no tiene un día de pago válido.")
            continue
        nombre = nombres[0]
        if g.get("frequency") == "quincenal":
            # Agente maneja un solo dia de pago: los descuentos van en el primero de los dos.
            avisos.append(f"{etiqueta}: es quincenal; sus descuentos van en el pago del día {dia}.")
        filas_de[nombre] = [f for f in filas if f["nombre"] == nombre]
        en_su_local = _clave_local(g.get("branch")) in {_clave_local(f.get("local")) for f in filas_de[nombre]}
        dias.setdefault(nombre, []).append((dia, en_su_local))
        gastos_de.setdefault(nombre, []).append(etiqueta)

    cambios: list[dict] = []
    for nombre, pagos in dias.items():
        # Quien cubre un turno en otro local tiene alli otro gasto: manda el de su local habitual.
        valores = {d for d, propio in pagos if propio} or {d for d, _ in pagos}
        if len(valores) > 1:
            avisos.append(
                f"{nombre}: tiene días distintos en Calendario ({', '.join(map(str, sorted(valores)))}) en "
                f"{' y '.join(gastos_de[nombre])}. No se cambió."
            )
            continue
        dia = valores.pop()
        for f in filas_de[nombre]:
            antes, corte = dia_valido(f.get("dia_pago")), corte_para(dia)
            if antes == dia and dia_valido(f.get("dia_corte")) == corte:
                continue
            cambios.append({"nombre": nombre, "local": f.get("local", ""), "antes": antes, "dia_pago": dia, "dia_corte": corte})
    if sin_persona:
        avisos.append(f"Sin nadie con ese nombre o alias en Personal: {'; '.join(sin_persona)}.")
    return cambios, avisos
