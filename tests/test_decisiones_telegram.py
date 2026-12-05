"""
Autorizar o rechazar una diferencia desde Telegram (con botones), solo para los ids autorizados, con auditoria.
No necesitan credenciales ni conexion.
"""

import datetime as dt
import json
import urllib.parse
import urllib.request

import pandas as pd
import pytest

import bot_telegram as bot
import sheets_utils as sh
from cuadre import (
    MOTIVOS_AUTORIZACION,
    alertas_de_registro,
    calcular_cortes,
    calcular_saltos,
    caso_de_diferencia,
    diferencias_abiertas,
    marcar_autorizados,
    rechazadas_de,
)

DIA = dt.date(2026, 12, 1)
AHORA = dt.datetime(2026, 12, 2, 10, 30)
JOSUE = {"id": 777, "first_name": "Josué", "last_name": "H"}
INVITADO = {"id": 555, "first_name": "Visita"}


def _reg(id_, tipo, turno, hora, total, nombre):
    return {
        "id": id_, "local": "Colon", "fecha": DIA, "turno": turno, "tipo": tipo, "nombre": nombre,
        "timestamp": pd.Timestamp(f"2026-12-01 {hora}"), "efectivo": total, "tarjeta": 0.0, "total": total,
        "num_operaciones": 30.0 if tipo == "Cierre" else float("nan"), "observaciones": "Sin novedad",
        "motivo_cierre_otro_nombre": "", "causa_diferencia": "", "detalle_diferencia": "",
    }


def _registros():
    """Ana abre la mañana con 3500 y cierra con 3480 (corte -20); Luis abre la tarde con 3500 (la entrega, +20, es de quien cerró: Ana)."""
    return pd.DataFrame([
        _reg("a1", "Apertura", "Mañana", "08:00", 3500.0, "Ana"), _reg("c1", "Cierre", "Mañana", "14:00", 3480.0, "Ana"),
        _reg("a2", "Apertura", "Tarde", "14:30", 3500.0, "Luis"), _reg("c2", "Cierre", "Tarde", "21:00", 3500.0, "Luis"),
    ])


def _ajustes(*filas):
    cols = ["local", "fecha", "monto", "turno", "salto_id_cierre"]
    return pd.DataFrame([dict(zip(cols, f)) for f in filas], columns=cols)


def _aud(*filas):
    return pd.DataFrame([dict(zip(["timestamp", "accion", "tipo", "id_cierre"], f)) for f in filas],
                        columns=["timestamp", "accion", "tipo", "id_cierre"])


# ---------------------------------------------------------------------
# Los datos de una diferencia
# ---------------------------------------------------------------------
def test_el_caso_de_un_corte_y_el_de_una_entrega_traen_quien_cuanto_y_el_ajuste_que_los_autorizaria():
    corte = caso_de_diferencia(_registros(), None, "c", "c1")
    assert (corte["tipo"], corte["persona"], corte["diferencia"], corte["restante"], corte["autorizado"]) == ("Corte", "Ana", -20.0, -20.0, False)
    assert corte["ajuste"] == {"local": "Colon", "fecha": "2026-12-01", "turno": "Mañana", "salto_id_cierre": ""}
    entrega = caso_de_diferencia(_registros(), None, "e", "c1")
    assert (entrega["tipo"], entrega["persona"], entrega["diferencia"], entrega["autorizado"]) == ("Entrega de caja", "Ana", 20.0, False)
    assert entrega["ajuste"] == {"local": "Colon", "fecha": "2026-12-01", "turno": "", "salto_id_cierre": "c1"}
    # lo ya autorizado se ve
    aut = _ajustes(("Colon", DIA, -20.0, "Mañana", ""), ("Colon", DIA, 20.0, "", "c1"))
    assert caso_de_diferencia(_registros(), aut, "c", "c1")["autorizado"] is True
    assert caso_de_diferencia(_registros(), aut, "e", "c1")["restante"] == 0.0
    assert caso_de_diferencia(_registros(), None, "c", "no-existe") is None
    assert caso_de_diferencia(_registros(), None, "x", "c1") is None and caso_de_diferencia(pd.DataFrame(), None, "c", "c1") is None


def test_las_rechazadas_son_las_que_su_ultima_decision_fue_rechazar():
    t = pd.Timestamp
    a = _aud(
        (t("2026-12-02 09:00"), "Rechazó", "Corte", "c1"),                                              # rechazada
        (t("2026-12-02 09:00"), "Autorizó", "Corte", "c2"),
        (t("2026-12-02 09:00"), "Rechazó", "Corte", "c3"), (t("2026-12-02 10:00"), "Reabrió", "Corte", "c3"),    # reabierta
        (t("2026-12-02 09:00"), "Rechazó", "Corte", "c4"), (t("2026-12-02 11:00"), "Autorizó", "Corte", "c4"),   # luego se autorizo
        (t("2026-12-02 09:00"), "Rechazó", "Entrega de caja", "c5"),
    )
    assert rechazadas_de(a) == {("Corte", "c1"), ("Entrega de caja", "c5")}
    assert rechazadas_de(None) == set() and rechazadas_de(pd.DataFrame()) == set()


def test_las_diferencias_abiertas_no_incluyen_lo_autorizado_ni_lo_rechazado():
    def abiertas(ajustes=None, rechazadas=frozenset()):
        c, s = marcar_autorizados(calcular_cortes(_registros(), ["local", "fecha", "turno"]), calcular_saltos(_registros()), ajustes)
        return diferencias_abiertas(c, s, set(rechazadas), umbral=6.0)

    todas = abiertas()
    assert list(todas["tipo"]) == ["Corte", "Entrega de caja"] and list(todas["diferencia"]) == [-20.0, 20.0]
    assert list(todas["momento"]) == [pd.Timestamp("2026-12-01 14:00"), pd.Timestamp("2026-12-01 14:30")]
    assert list(abiertas(rechazadas={("Corte", "c1")})["tipo"]) == ["Entrega de caja"]
    assert abiertas(ajustes=_ajustes(("Colon", DIA, -20.0, "Mañana", ""), ("Colon", DIA, 20.0, "", "c1"))).empty
    c, s = marcar_autorizados(calcular_cortes(_registros(), ["local", "fecha", "turno"]), calcular_saltos(_registros()), None)
    assert diferencias_abiertas(c, s, set(), umbral=25.0).empty                                   # por debajo del umbral no cuenta


# ---------------------------------------------------------------------
# Que pasa con cada boton
# ---------------------------------------------------------------------
TEXTO = "🔴 Diferencia en el CIERRE\n🏪 Colon · Mañana · 01/12\n💸 Faltante S/ 20.00"


def _caso(**extra):
    return {**caso_de_diferencia(_registros(), None, "c", "c1"), **extra}


def _decidir(data, usuario=JOSUE, caso=None, rechazada=False, texto=TEXTO, autorizadores=("777",)):
    return bot.decidir_boton(data, usuario, list(autorizadores), caso if caso is not None else _caso(), rechazada, texto, AHORA)


def test_quien_no_esta_en_la_lista_no_puede_autorizar_ni_rechazar_y_no_se_escribe_nada():
    for data in ("aut|c|c1", "mot|0|c|c1", "rec|c|c1"):
        r = _decidir(data, usuario=INVITADO)
        assert "No tienes permiso" in r["toast"] and r["alerta"] is True and not r.get("efectos") and r.get("editar") is None


def test_autorizar_pregunta_primero_el_motivo_con_botones_cortos_y_cancelar_deja_todo_como_estaba():
    r = _decidir("aut|c|c1")
    assert r["editar"] == TEXTO + bot.MARCA_MOTIVO and not r.get("efectos")
    filas = r["botones"]["inline_keyboard"]
    assert [f[0]["text"] for f in filas[:-1]] == MOTIVOS_AUTORIZACION and filas[-1][0]["text"] == "↩️ Cancelar"
    assert all(len(b["callback_data"].encode()) <= 64 for f in filas for b in f)             # limite de Telegram
    r2 = _decidir("cnl|c|c1", texto=r["editar"])
    assert r2["editar"] == TEXTO and [b["text"] for b in r2["botones"]["inline_keyboard"][0]] == ["✅ Autorizar", "❌ Rechazar"]


def test_el_motivo_elegido_crea_el_mismo_ajuste_que_el_dashboard_a_nombre_de_quien_toco_el_boton():
    r = _decidir("mot|0|c|c1", texto=TEXTO + bot.MARCA_MOTIVO)
    (tipo, ajuste), = r["efectos"]
    assert tipo == "ajuste"
    assert ajuste["local"] == "Colon" and ajuste["fecha"] == "2026-12-01" and ajuste["turno"] == "Mañana" and ajuste["salto_id_cierre"] == ""
    assert ajuste["monto"] == -20.0                                                          # lo que faltaba por explicar
    assert ajuste["autorizado_por"] == "Josué H (Telegram)" and ajuste["quien_id"] == "777" and ajuste["id_caso"] == "c1"
    assert ajuste["motivo"] == f"{MOTIVOS_AUTORIZACION[0]} (desde Telegram)"
    assert r["editar"].startswith(TEXTO) and "✅ Autorizada por Josué H" in r["editar"] and "02/12 10:30" in r["editar"]
    assert "¿Con qué motivo" not in r["editar"] and r["botones"] == bot.QUITAR_BOTONES
    # una entrega se autoriza por el id del Cierre
    e = _decidir("mot|1|e|c1", caso=caso_de_diferencia(_registros(), None, "e", "c1"))
    assert e["efectos"][0][1]["salto_id_cierre"] == "c1" and e["efectos"][0][1]["turno"] == "" and e["efectos"][0][1]["monto"] == 20.0
    assert "motivo ya no es válido" in _decidir("mot|9|c|c1")["toast"] and "motivo ya no es válido" in _decidir("mot|x|c|c1")["toast"]


def test_rechazar_deja_constancia_de_que_se_descuenta_y_no_crea_ningun_ajuste():
    r = _decidir("rec|c|c1")
    (tipo, a), = r["efectos"]
    assert tipo == "auditoria" and a["accion"] == "Rechazó" and a["origen"] == "Telegram" and a["quien"] == "Josué H" and a["quien_id"] == "777"
    assert a["tipo"] == "Corte" and a["id_cierre"] == "c1" and a["fecha"] == "2026-12-01" and a["monto"] == -20.0
    assert "❌ Rechazada por Josué H: se descuenta" in r["editar"] and r["botones"] == bot.QUITAR_BOTONES


def test_no_se_decide_dos_veces_lo_mismo_ni_se_rechaza_algo_ya_autorizado():
    autorizada = _caso(autorizado=True, restante=0.0)
    assert "Ya estaba autorizada" in _decidir("aut|c|c1", caso=autorizada)["toast"] and not _decidir("mot|0|c|c1", caso=autorizada).get("efectos")
    r = _decidir("rec|c|c1", caso=autorizada)
    assert "ya está autorizada" in r["toast"] and r["alerta"] is True and not r.get("efectos")
    ya_rechazada = _decidir("rec|c|c1", rechazada=True)
    assert "Ya estaba rechazada" in ya_rechazada["toast"] and not ya_rechazada.get("efectos")
    assert _decidir("mot|0|c|c1", rechazada=True)["efectos"]                                 # una rechazada se puede autorizar despues (queda en la auditoria)
    assert "No encontré" in bot.decidir_boton("aut|c|zz", JOSUE, ["777"], None, False, TEXTO, AHORA)["toast"]
    assert "ya no es válido" in _decidir("cualquier cosa")["toast"] and "ya no es válido" in _decidir("mot|0|c")["toast"]


# ---------------------------------------------------------------------
# De punta a punta: el boton, la lectura de datos, lo que se guarda y como se edita la alerta
# ---------------------------------------------------------------------
class _Leida:
    def __init__(self, valor):
        self.valor = valor

    def __call__(self):
        return self.valor

    def clear(self):
        pass


def _montar(monkeypatch, autorizadores=("777",), ajustes=None, auditoria=None, falla_lectura=False):
    llamadas, ajustes_guardados, auditorias = [], [], []
    monkeypatch.setattr(bot, "llamar", lambda token, metodo, datos=None, timeout=15: llamadas.append((metodo, datos)) or (None, None))
    monkeypatch.setattr(bot.sh, "telegram_autorizadores", lambda: list(autorizadores))
    monkeypatch.setattr(bot.sh, "get_registros_df", _Leida(_registros()))

    def fresco(lector):
        if falla_lectura:
            raise RuntimeError("Google ocupado")
        return lector()

    monkeypatch.setattr(bot, "_fresco", fresco)
    monkeypatch.setattr(bot.sh, "get_ajustes_df", _Leida(ajustes if ajustes is not None else _ajustes()))
    monkeypatch.setattr(bot.sh, "get_auditoria_df", _Leida(auditoria if auditoria is not None else _aud()))
    monkeypatch.setattr(bot.sh, "ahora_local", lambda: AHORA.replace(tzinfo=sh.ZONA_LOCAL))
    monkeypatch.setattr(bot.sh, "guardar_ajuste", lambda datos, origen="Dashboard": ajustes_guardados.append((datos, origen)))
    monkeypatch.setattr(bot.sh, "registrar_auditoria", lambda datos: auditorias.append(datos))
    return llamadas, ajustes_guardados, auditorias


def _pulsar(data, usuario=JOSUE, texto=TEXTO):
    bot.atender_boton("T", {"update_id": 1, "callback_query": {
        "id": "cb1", "from": usuario, "data": data,
        "message": {"message_id": 42, "chat": {"id": -100222}, "text": texto}}})


def test_el_boton_de_punta_a_punta_autoriza_guarda_el_ajuste_y_edita_la_alerta(monkeypatch):
    llamadas, ajustes, auditorias = _montar(monkeypatch)
    _pulsar("aut|c|c1")
    assert ajustes == [] and llamadas[-1][0] == "editMessageText" and bot.MARCA_MOTIVO in llamadas[-1][1]["text"]
    _pulsar("mot|2|c|c1", texto=llamadas[-1][1]["text"])
    (datos, origen), = ajustes
    assert origen == "Telegram" and datos["monto"] == -20.0 and datos["autorizado_por"] == "Josué H (Telegram)" and datos["id"] and datos["timestamp"]
    assert datos["motivo"] == f"{MOTIVOS_AUTORIZACION[2]} (desde Telegram)"
    metodos = [m for m, _ in llamadas]
    assert metodos[-2:] == ["answerCallbackQuery", "editMessageText"]
    edicion = llamadas[-1][1]
    assert edicion["chat_id"] == -100222 and edicion["message_id"] == 42 and "✅ Autorizada por Josué H" in edicion["text"]
    assert json.loads(edicion["reply_markup"]) == {"inline_keyboard": []}                     # ya no hay botones
    assert llamadas[-2][1]["callback_query_id"] == "cb1" and llamadas[-2][1]["text"] == "Autorizada ✅"


def test_el_boton_rechazar_de_punta_a_punta_solo_deja_la_auditoria(monkeypatch):
    llamadas, ajustes, auditorias = _montar(monkeypatch)
    _pulsar("rec|e|c1")
    assert ajustes == [] and len(auditorias) == 1 and auditorias[0]["accion"] == "Rechazó" and auditorias[0]["tipo"] == "Entrega de caja"
    assert "❌ Rechazada" in llamadas[-1][1]["text"]


def test_quien_no_es_autorizador_solo_recibe_el_aviso_y_ni_siquiera_se_leen_los_datos(monkeypatch):
    llamadas, ajustes, auditorias = _montar(monkeypatch, falla_lectura=True)                 # si leyera, fallaria
    _pulsar("aut|c|c1", usuario=INVITADO)
    assert [m for m, _ in llamadas] == ["answerCallbackQuery"] and llamadas[0][1]["show_alert"] == "true"
    assert "No tienes permiso" in llamadas[0][1]["text"] and ajustes == [] and auditorias == []


def test_si_ya_estaba_autorizada_el_boton_lo_dice_y_no_guarda_otra_vez(monkeypatch):
    llamadas, ajustes, _ = _montar(monkeypatch, ajustes=_ajustes(("Colon", DIA, -20.0, "Mañana", "")))
    _pulsar("mot|0|c|c1")
    assert ajustes == [] and "Ya estaba autorizada" in llamadas[0][1]["text"] and "ya estaba autorizada" in llamadas[-1][1]["text"]


def test_si_una_rechazada_se_autoriza_despues_se_permite_y_si_google_falla_no_se_pierde_nada(monkeypatch):
    llamadas, ajustes, _ = _montar(monkeypatch, auditoria=_aud((pd.Timestamp("2026-12-02 09:00"), "Rechazó", "Corte", "c1")))
    _pulsar("rec|c|c1")
    assert "Ya estaba rechazada" in llamadas[0][1]["text"] and ajustes == []
    _pulsar("mot|0|c|c1")
    assert len(ajustes) == 1
    llamadas2, ajustes2, _ = _montar(monkeypatch, falla_lectura=True)
    _pulsar("mot|0|c|c1")
    assert [m for m, _ in llamadas2] == ["answerCallbackQuery"] and "No pude leer" in llamadas2[0][1]["text"] and ajustes2 == []
    llamadas3, _, _ = _montar(monkeypatch)
    monkeypatch.setattr(bot.sh, "guardar_ajuste", lambda datos, origen="Dashboard": (_ for _ in ()).throw(RuntimeError("Google ocupado")))
    _pulsar("mot|0|c|c1")
    assert [m for m, _ in llamadas3] == ["answerCallbackQuery"] and "No se pudo guardar" in llamadas3[0][1]["text"]   # no edita la alerta


# ---------------------------------------------------------------------
# Las alertas traen los botones solo si hay autorizadores; la auditoria guarda todo
# ---------------------------------------------------------------------
def _df_alerta():
    df = _registros()
    return df[df["id"].isin(["a1", "c1"])]


def test_la_alerta_lleva_el_id_del_caso_y_los_botones_solo_si_hay_autorizadores(monkeypatch):
    alerta = alertas_de_registro(_df_alerta(), "c1", umbral=6)[0]
    assert alerta["id_cierre"] == "c1"
    assert sh.botones_de_diferencia(alerta) == {"inline_keyboard": [[
        {"text": "✅ Autorizar", "callback_data": "aut|c|c1"}, {"text": "❌ Rechazar", "callback_data": "rec|c|c1"}]]}
    assert sh.botones_de_diferencia({"clase": "entre_cierres", "id_cierre": "k9"})["inline_keyboard"][0][0]["callback_data"] == "aut|e|k9"
    assert sh.botones_de_diferencia({"clase": "corte"}) is None

    enviados = []

    class _R:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda p, timeout=0: enviados.append(urllib.parse.parse_qs(p.data.decode())) or _R())
    sh._enviar_telegram("T", "111", "hola")
    sh._enviar_telegram("T", "111", "hola", sh.botones_de_diferencia(alerta))
    assert "reply_markup" not in enviados[0]
    assert json.loads(enviados[1]["reply_markup"][0])["inline_keyboard"][0][0]["callback_data"] == "aut|c|c1"


def test_los_autorizadores_vienen_de_una_variable_y_sin_ella_nadie_autoriza(monkeypatch):
    monkeypatch.delenv("TELEGRAM_AUTORIZADORES", raising=False)
    assert sh.telegram_autorizadores() == []
    monkeypatch.setenv("TELEGRAM_AUTORIZADORES", "777, 888;777 999")
    assert sh.telegram_autorizadores() == ["777", "888", "999"]


def test_id_muestra_tu_id_de_usuario_y_si_puedes_autorizar(monkeypatch):
    monkeypatch.setattr(bot.sh, "telegram_autorizadores", lambda: ["777"])
    en_grupo = bot.procesar_mensaje(-100222, "/id", ["-100222"], es_privado=False, usuario_id=777)
    assert "<code>-100222</code>" in en_grupo and "<code>777</code>" in en_grupo and "puedes autorizar" in en_grupo
    solo_lee = bot.procesar_mensaje(-100222, "/id", ["-100222"], es_privado=False, usuario_id=555)
    assert "<code>555</code>" in solo_lee and "puedes autorizar" not in solo_lee and "autorizado" in solo_lee
    assert "<code>555</code>" in bot.procesar_mensaje(555, "/id", ["-100222"], usuario_id=555)       # chat no autorizado: tambien se lo dice


class _Hoja:
    def __init__(self):
        self.filas = []

    def append_row(self, fila, *a, **k):
        self.filas.append(fila)


def _hojas(monkeypatch):
    hojas = {}
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda nombre, columnas: hojas.setdefault(nombre, _Hoja()))
    for nombre in ("get_ajustes_df", "get_auditoria_df"):
        monkeypatch.setattr(sh, nombre, _Leida(pd.DataFrame()))
    return hojas


def test_todo_ajuste_guardado_deja_su_fila_en_la_auditoria_venga_del_dashboard_o_de_telegram(monkeypatch):
    hojas = _hojas(monkeypatch)
    sh.guardar_ajuste({"id": "x1", "timestamp": "2026-12-02T10:00:00", "local": "Colon", "fecha": "2026-12-01", "monto": -20.0,
                       "motivo": "retiro para el banco", "autorizado_por": "Josué", "turno": "Mañana", "salto_id_cierre": "", "repuso": ""})
    a = dict(zip(sh.COLUMNAS_AUDITORIA, hojas[sh.NOMBRE_HOJA_AUDITORIA].filas[0]))
    assert (a["accion"], a["origen"], a["quien"], a["tipo"], a["local"], a["monto"]) == ("Autorizó", "Dashboard", "Josué", "Corte", "Colon", "-20.0")
    assert "retiro para el banco" in a["detalle"] and "Mañana" in a["detalle"] and a["id"] and a["timestamp"]
    sh.guardar_ajuste({"id": "x2", "timestamp": "2026-12-02T10:05:00", "local": "Colon", "fecha": "2026-12-01", "monto": 20.0, "motivo": "ingreso",
                       "autorizado_por": "Ana (Telegram)", "turno": "", "salto_id_cierre": "c1", "id_caso": "c1", "quien_id": "777"}, origen="Telegram")
    b = dict(zip(sh.COLUMNAS_AUDITORIA, hojas[sh.NOMBRE_HOJA_AUDITORIA].filas[1]))
    assert (b["origen"], b["tipo"], b["id_cierre"], b["quien_id"]) == ("Telegram", "Entrega de caja", "c1", "777")
    assert len(hojas[sh.NOMBRE_HOJA_AJUSTES].filas) == 2 and len(hojas[sh.NOMBRE_HOJA_AJUSTES].filas[0]) == len(sh.COLUMNAS_AJUSTES)


def test_si_la_auditoria_falla_el_ajuste_igual_queda_guardado(monkeypatch):
    hojas = _hojas(monkeypatch)
    monkeypatch.setattr(sh, "registrar_auditoria", lambda datos: (_ for _ in ()).throw(RuntimeError("Google ocupado")))
    sh.guardar_ajuste({"id": "x1", "local": "Colon", "fecha": "2026-12-01", "monto": -20.0, "motivo": "m", "autorizado_por": "J", "turno": "Mañana"})
    assert len(hojas[sh.NOMBRE_HOJA_AJUSTES].filas) == 1


def test_el_dashboard_y_el_bot_ven_el_mismo_estado_despues_de_autorizar_desde_telegram():
    """El ajuste que arma el boton es el que entiende el cuadre: la diferencia pasa a 'autorizada' en las dos."""
    caso = caso_de_diferencia(_registros(), None, "c", "c1")
    r = bot.decidir_boton("mot|0|c|c1", JOSUE, ["777"], caso, False, TEXTO, AHORA)
    a = r["efectos"][0][1]
    ajustes = _ajustes((a["local"], dt.date.fromisoformat(a["fecha"]), a["monto"], a["turno"], a["salto_id_cierre"]))
    despues = caso_de_diferencia(_registros(), ajustes, "c", "c1")
    assert despues["autorizado"] is True and despues["restante"] == 0.0


# ---------------------------------------------------------------------
# El estado de una diferencia (el mismo en la app, Telegram y los PDF) y como se corrige desde el Dashboard
# ---------------------------------------------------------------------
def test_sin_decidir_las_de_40_o_mas_quedan_en_observacion_y_lo_decidido_manda():
    assert [sh.estado_decision(d) for d in (-39.99, 40.0, -80.0, 12.0)] == ["Pendiente", "En observación", "En observación", "Pendiente"]
    assert sh.estado_decision(-80.0, rechazada=True) == "Rechazada"
    assert sh.estado_decision(-80.0, autorizada=True, rechazada=True) == "Autorizada"
    lista = sh.lista_de_diferencias(_registros(), None, {("Corte", "c1")}, DIA, DIA)
    assert dict(zip(lista["tipo"], lista["estado"])) == {"Corte": "Rechazada", "Entrega de caja": "Pendiente"}
    assert sh.lista_de_diferencias(_registros(), None, set(), DIA + dt.timedelta(days=1), DIA + dt.timedelta(days=2)).empty


def test_la_alerta_dice_su_estado_y_al_decidir_se_actualiza():
    alerta = alertas_de_registro(_registros(), "c1", 6.0)[0]
    texto = sh.texto_alerta_diferencia(alerta)
    assert "📌 Estado: Pendiente" in texto.split("\n")
    assert "📌 Estado: Rechazada" in _decidir("rec|c|c1", texto=texto)["editar"]
    assert "📌 Estado: Autorizada" in _decidir("mot|0|c|c1", texto=texto)["editar"]
    grande = _decidir("rec|c|c1", caso={**_caso(), "diferencia": -80.0, "restante": -80.0})
    assert "el descuento lo aplicas tú" in grande["editar"]


class _HojaAjustes:
    def __init__(self):
        self.filas = []

    def append_row(self, fila):
        self.filas.append(dict(zip(sh.COLUMNAS_AJUSTES, fila)))


def _preparar_cambio(monkeypatch):
    hoja, auditoria, nuevos = _HojaAjustes(), [], []
    monkeypatch.setattr(sh, "_get_or_create_worksheet", lambda *a: hoja)
    monkeypatch.setattr(sh, "registrar_auditoria", auditoria.append)
    monkeypatch.setattr(sh, "guardar_ajuste", lambda d: nuevos.append(d))
    return hoja, auditoria, nuevos


def test_corregir_una_autorizada_a_rechazada_anula_el_ajuste_sin_borrar_nada(monkeypatch):
    hoja, auditoria, nuevos = _preparar_cambio(monkeypatch)
    previos = _ajustes(("Colon", DIA, -20.0, "Mañana", ""))
    caso = caso_de_diferencia(_registros(), previos, "c", "c1")
    sh.cambiar_decision(caso, sh.DEC_RECHAZADA, "Josué", "me equivoqué", previos)
    assert [f["monto"] for f in hoja.filas] == [20.0] and hoja.filas[0]["turno"] == "Mañana" and not nuevos
    assert (auditoria[0]["accion"], auditoria[0]["id_cierre"]) == ("Rechazó", "c1")
    despues = _ajustes(("Colon", DIA, -20.0, "Mañana", ""), ("Colon", DIA, hoja.filas[0]["monto"], "Mañana", ""))
    assert caso_de_diferencia(_registros(), despues, "c", "c1")["autorizado"] is False


def test_corregir_una_rechazada_a_autorizada_o_a_sin_decidir(monkeypatch):
    hoja, auditoria, nuevos = _preparar_cambio(monkeypatch)
    caso = caso_de_diferencia(_registros(), None, "e", "c1")
    sh.cambiar_decision(caso, sh.DEC_AUTORIZADA, "Josué", "yo puse al fondo")
    assert (nuevos[0]["monto"], nuevos[0]["salto_id_cierre"], nuevos[0]["id_caso"]) == (20.0, "c1", "c1") and not hoja.filas
    sh.cambiar_decision(caso, "", "Josué", "revisar de nuevo")
    assert auditoria[-1]["accion"] == "Reabrió" and not hoja.filas


def test_no_se_cambia_sin_quien_y_motivo_ni_si_hay_repuso(monkeypatch):
    hoja, auditoria, _ = _preparar_cambio(monkeypatch)
    previos = _ajustes(("Colon", DIA, 20.0, "", "c1")).assign(repuso="Ana")
    caso = caso_de_diferencia(_registros(), previos, "e", "c1")
    with pytest.raises(ValueError, match="Repuso"):
        sh.cambiar_decision(caso, sh.DEC_RECHAZADA, "Josué", "x", previos)
    with pytest.raises(ValueError, match="quién decide"):
        sh.cambiar_decision(caso, sh.DEC_RECHAZADA, "", "x", previos)
    assert not hoja.filas and not auditoria
