"""
Pagos pendientes de la empresa: hoja, avisos y botones. Sin credenciales ni conexion.
"""

import datetime as dt
import json

import gspread
import pytest

import bot_telegram as bot
import pagos
import sheets_utils as sh

HOY = dt.date(2027, 1, 22)
GRUPO, CAJA = "-500", "-1"
MAMA = {"id": 5, "first_name": "Rosa"}


class Hoja:
    def __init__(self, filas):
        self.filas = [list(pagos.COLUMNAS)] + [[str(f.get(c, "")) for c in pagos.COLUMNAS] for f in filas]
        self.falla = False

    def row_values(self, n):
        return self.filas[n - 1]

    def get_all_records(self, **_):
        return [dict(zip(self.filas[0], f)) for f in self.filas[1:]]

    def col_values(self, col):
        return [f[col - 1] for f in self.filas]

    def batch_update(self, cambios, raw):
        if self.falla:
            raise RuntimeError("Google ocupado")
        for c in cambios:
            f, k = gspread.utils.a1_to_rowcol(c["range"])
            self.filas[f - 1][k - 1] = str(c["values"][0][0])

    def batch_get(self, rangos):
        return [[[self.filas[f - 1][k - 1]]] for f, k in map(gspread.utils.a1_to_rowcol, rangos)]

    def de(self, id_):
        return next(r for r in self.get_all_records() if r["id"] == id_)


FILAS = [
    {"id": "a", "concepto": "Deuda de ejemplo", "monto": "1000", "estado": "Por pagar ya"},
    {"id": "b", "concepto": "Cuota de ejemplo", "monto": "300.00", "vence": "2027-01-29", "estado": "Pendiente"},
    {"id": "c", "concepto": "Cuota lejana", "monto": "300.00", "vence": "2027-11-30", "estado": "Pendiente"},
    {"id": "d", "concepto": "Impuesto de ejemplo", "monto": "2000", "estado": "Pendiente"},
    {"id": "e", "concepto": "Ya pagado", "monto": "100", "vence": "2027-01-23", "estado": "Pagado"},
]


@pytest.fixture
def mundo(monkeypatch):
    hoja, llamadas = Hoja(FILAS), []
    monkeypatch.setattr(sh, "_hoja_pagos", lambda: hoja)
    monkeypatch.setattr(sh, "_secreto", lambda _, env: {
        "TELEGRAM_BOT_TOKEN": "T", "TELEGRAM_CHAT_ID": CAJA, "TELEGRAM_PAGOS_CHAT_ID": GRUPO, "PAGOS_SPREADSHEET_ID": "X",
    }.get(env, ""))
    monkeypatch.setattr(sh, "hoy_local", lambda: HOY)
    monkeypatch.setattr(bot, "llamar", lambda t, metodo, datos=None, **k: llamadas.append((metodo, datos)) or ({}, None))
    monkeypatch.setattr(bot, "_ULTIMA_LECTURA", {})
    sh.get_pagos_df.clear()
    yield hoja, llamadas
    sh.get_pagos_df.clear()


def _textos(llamadas):
    return [d["text"] for m, d in llamadas if m == "sendMessage"]


def _tocar(data, chat=GRUPO, teclado=None):
    bot.atender_boton("T", {"callback_query": {"id": "q", "data": data, "from": MAMA, "message": {
        "message_id": 9, "chat": {"id": int(chat)}, "text": "x", "reply_markup": teclado or {"inline_keyboard": []}}}})


@pytest.mark.parametrize("texto,esperado", [
    ("300", 300), ("300.00", 300), ("S/ 4,321.50", 4321.5), ("4.321,50", 4321.5), ("4,321", 4321), ("S/. 1,234,567", 1234567),
    ("", None), ("por definir", None),
])
def test_montos_escritos_a_mano(texto, esperado):
    assert pagos.leer_monto(texto) == esperado


def test_fechas_escritas_a_mano():
    assert pagos.leer_fecha("2027-01-29") == pagos.leer_fecha("29/01/2027") == pagos.leer_fecha("29/1/2027") == dt.date(2027, 1, 29)
    assert pagos.leer_fecha("fin de mes") is None


def test_una_fecha_que_no_se_entiende_se_dice():
    df = pagos.preparar([{"concepto": "Luz", "monto": "80", "vence": "fin de mes", "estado": "Pendiente"}])
    assert "no entiendo la fecha «fin de mes»" in pagos.texto_deudas(df, HOY)[0]


def test_deudas_ordena_suma_y_no_muestra_lo_pagado():
    texto, detalle = pagos.texto_deudas(pagos.preparar(FILAS), HOY)
    assert [f["id"] for f in detalle] == ["a", "b", "d"]
    assert "Por pagar ya: S/ 1,000.00" in texto and "Próximos 45 días: S/ 300.00" in texto and "Sin fecha: S/ 2,000.00" in texto
    assert "en 1 pagos, hasta el 30/11/2027" in texto and "Ya pagado" not in texto and "en 7 días" in texto


def test_un_estado_desconocido_o_vacio_sigue_pendiente():
    df = pagos.preparar([{"concepto": "A", "estado": "???"}, {"concepto": "B"}, {"concepto": "C", "estado": "anulado"}])
    assert [f["concepto"] for f in pagos.abiertos(df)] == ["A", "B"]


def test_avisa_7_dias_3_dias_y_el_mismo_dia_una_sola_vez():
    f = {"concepto": "Cuota", "monto": "10", "vence": "2027-01-29", "estado": "Pendiente"}
    avisados = []
    for n in range(15):
        hoy = dt.date(2027, 1, 18) + dt.timedelta(days=n)
        for _, marca in pagos.por_avisar(pagos.preparar([f]), hoy):
            f["ultimo_aviso"] = marca
            avisados.append(hoy.day)
    assert avisados == [22, 26, 29, 30]  # y el 30, ya vencido


def test_lo_vencido_y_lo_exigible_se_recuerdan_cada_semana():
    for f in ({"concepto": "V", "vence": "2027-01-01", "estado": "Pendiente"}, {"concepto": "Y", "estado": "Por pagar ya"}):
        veces = 0
        for n in range(28):
            for _, marca in pagos.por_avisar(pagos.preparar([f]), dt.date(2027, 1, 4) + dt.timedelta(days=n)):
                f["ultimo_aviso"], veces = marca, veces + 1
        assert veces in (4, 5)


def test_cambiar_la_fecha_reinicia_los_avisos():
    f = {"concepto": "C", "vence": "2027-01-29", "estado": "Pendiente", "ultimo_aviso": "2027-01-29 faltan 7"}
    assert not pagos.por_avisar(pagos.preparar([f]), HOY)
    assert pagos.por_avisar(pagos.preparar([{**f, "vence": "2027-01-28"}]), HOY)


def test_deudas_solo_en_el_grupo_de_pagos(mundo):
    assert "Estado de cuenta" in bot.procesar_mensaje(GRUPO, "/deudas", [CAJA], False).texto
    assert "solo funciona en el grupo de pagos" in bot.procesar_mensaje(CAJA, "/deudas", [CAJA], False)
    assert "chat id" in bot.procesar_mensaje("-99", "/deudas", [CAJA], False)
    assert "deudas" not in [c for c, _ in bot.COMANDOS_MENU]


def test_el_grupo_de_pagos_no_ve_la_caja(mundo):
    assert bot.procesar_mensaje(GRUPO, "/fondo", [CAJA], False) == bot.AYUDA_PAGOS
    assert bot.procesar_mensaje(GRUPO, "hola", [CAJA], False) is None
    assert "grupo de pagos" in bot.procesar_mensaje(GRUPO, "/id", [CAJA], False)


def test_marcar_pagado_y_deshacer(mundo):
    hoja, llamadas = mundo
    _tocar("pag|a", teclado=pagos.teclado(pagos.abiertos(pagos.preparar(FILAS))))
    assert hoja.de("a")["estado"] == "Pagado" and hoja.de("a")["pagado_por"] == "Rosa" and hoja.de("a")["fecha_pago"]
    teclado = json.loads(next(d for m, d in llamadas if m == "editMessageReplyMarkup")["reply_markup"])
    assert teclado["inline_keyboard"][0][0]["callback_data"] == "dsh|y|a" and teclado["inline_keyboard"][1][0]["callback_data"] == "pag|b"
    assert "anotado como pagado por Rosa" in _textos(llamadas)[-1]
    _tocar("dsh|y|a")
    assert hoja.de("a")["estado"] == "Por pagar ya" and hoja.de("a")["pagado_por"] == ""


def test_tocar_dos_veces_no_cambia_quien_pago(mundo):
    hoja, llamadas = mundo
    hoja.filas[1][pagos.COLUMNAS.index("estado")], hoja.filas[1][pagos.COLUMNAS.index("pagado_por")] = "Pagado", "Josué"
    _tocar("pag|a")
    assert hoja.de("a")["pagado_por"] == "Josué" and not _textos(llamadas)


def test_el_boton_no_sirve_fuera_del_grupo(mundo):
    hoja, _ = mundo
    _tocar("pag|a", chat=CAJA)
    assert hoja.de("a")["estado"] == "Por pagar ya"


def test_si_google_falla_no_dice_que_quedo_anotado(mundo):
    hoja, llamadas = mundo
    hoja.falla = True
    _tocar("pag|a")
    assert not _textos(llamadas) and "No se pudo guardar" in llamadas[-1][1]["text"]


def test_aviso_automatico_solo_al_grupo_de_pagos_y_sin_repetir(mundo):
    hoja, llamadas = mundo
    p = bot.Programador("T")
    p._pagos(dt.datetime(2027, 1, 22, 8, 0))
    assert not llamadas  # antes de las 9 no
    p._pagos(dt.datetime(2027, 1, 22, 9, 0))
    assert [d["chat_id"] for m, d in llamadas if m == "sendMessage"] == [GRUPO]
    assert hoja.de("b")["ultimo_aviso"] == "2027-01-29 faltan 7" and hoja.de("c")["ultimo_aviso"] == ""
    p.proxima_revision_pagos, bot._ULTIMA_LECTURA = 0, {}
    p._pagos(dt.datetime(2027, 1, 22, 10, 0))
    assert len(_textos(llamadas)) == 1


def test_si_telegram_falla_no_se_da_por_avisado(mundo, monkeypatch):
    hoja, _ = mundo
    monkeypatch.setattr(bot, "llamar", lambda *a, **k: (None, "HTTP 500"))
    bot.Programador("T")._pagos(dt.datetime(2027, 1, 22, 9, 0))
    assert hoja.de("b")["ultimo_aviso"] == ""


def test_si_la_hoja_no_se_puede_escribir_no_repite_cada_15_minutos(mundo):
    hoja, llamadas = mundo
    hoja.falla, p = True, bot.Programador("T")
    for _ in range(3):
        p.proxima_revision_pagos, bot._ULTIMA_LECTURA = 0, {}
        p._pagos(dt.datetime(2027, 1, 22, 9, 0))
    assert len(_textos(llamadas)) == 1


def test_sin_configurar_no_hace_nada(mundo, monkeypatch):
    _, llamadas = mundo
    monkeypatch.setattr(sh, "_secreto", lambda *_: "")
    bot.Programador("T")._pagos(dt.datetime(2027, 1, 22, 9, 0))
    assert not llamadas


def test_una_fila_escrita_a_mano_recibe_su_id(mundo):
    hoja, _ = mundo
    hoja.filas.append(["", "Alquiler", "Local", "S/ 1,200", "05/02/2027", "Pendiente", "", "", "", ""])
    f = sh.get_pagos_df().iloc[-1]
    assert f["id"] and hoja.filas[-1][0] == f["id"] and f["monto_num"] == 1200


def test_los_botones_caben_en_telegram():
    f = {"id": "x" * 10, "concepto": "Concepto larguísimo " * 5, "estado": "Pendiente"}
    for b in (pagos.boton_pagar(f), pagos.boton_deshacer(f)):
        assert len(b["callback_data"].encode()) <= 64 and len(b["text"]) < 64


# --- informe en PDF -------------------------------------------------------------------------------------------------
def test_dias_de_informe():
    assert pagos.informe_que_toca(dt.date(2027, 1, 10)) == "2027-01-10"
    assert pagos.informe_que_toca(dt.date(2027, 1, 13)) == "2027-01-10"  # el bot estuvo apagado
    assert pagos.informe_que_toca(dt.date(2027, 1, 14)) == pagos.informe_que_toca(dt.date(2027, 1, 9)) == ""
    assert pagos.informe_que_toca(dt.date(2027, 1, 25)) == "2027-01-25"
    assert pagos.corte_anterior(dt.date(2027, 1, 10)) == dt.date(2026, 12, 25)
    assert pagos.corte_anterior(dt.date(2027, 1, 25)) == dt.date(2027, 1, 10)


def test_pagados_desde_el_informe_anterior():
    df = pagos.preparar([
        {"concepto": "Viejo", "estado": "Pagado", "fecha_pago": "2026-12-01T10:00:00"},
        {"concepto": "Nuevo", "estado": "Pagado", "fecha_pago": "2027-01-15T10:00:00"},
        {"concepto": "A mano", "estado": "pagado", "fecha_pago": "16/01/2027"},
        {"concepto": "Sin día", "estado": "Pagado"}, {"concepto": "Anulado", "estado": "Anulado"},
    ])
    filas, sin_dia = pagos.pagados_desde(df, dt.date(2027, 1, 10))
    assert [f["concepto"] for f in filas] == ["Nuevo", "A mano"] and sin_dia == 1


@pytest.mark.parametrize("filas", [FILAS, [], [{"concepto": "Raro → 🙂 " * 12, "monto": "x", "vence": "luego", "nota": "ñ" * 300}]])
def test_el_pdf_se_genera_siempre(filas):
    from informe_pagos import generar_pdf
    assert generar_pdf(pagos.preparar(filas), dt.datetime(2027, 1, 25, 9, 0)).startswith(b"%PDF")


def test_reporte_solo_en_el_grupo_de_pagos(mundo):
    doc = bot.procesar_mensaje(GRUPO, "/reporte", [CAJA], False)
    assert isinstance(doc, bot.Documento) and "S/ 1,000.00" in doc.texto
    assert "solo funciona en el grupo de pagos" in bot.procesar_mensaje(CAJA, "/reporte", [CAJA], False)


def test_el_informe_sale_una_vez_y_solo_al_grupo(mundo, monkeypatch):
    enviados, guardado, llega = [], [], [False]
    monkeypatch.setattr(bot, "enviar_documento", lambda t, chat, doc: enviados.append(chat) or llega[0])
    monkeypatch.setattr(sh, "guardar_estado_bot", lambda clave, valor, unico=True: guardado.append((clave, valor)))
    p = bot.Programador("T")
    p.estado = {}

    def pasa(dia, hora):
        p.proximo_intento_informe_pagos = 0
        p._informe_pagos(dt.datetime(2027, 1, dia, hora, 0))

    pasa(9, 10), pasa(10, 8)
    assert not enviados
    pasa(10, 9)
    assert enviados == [GRUPO] and not guardado  # Telegram no lo acepto: se reintenta
    llega[0] = True
    pasa(10, 10), pasa(10, 11), pasa(11, 9)
    assert enviados == [GRUPO, GRUPO] and guardado == [("informe_pagos", "2027-01-10")]
    pasa(25, 9)
    assert guardado[-1] == ("informe_pagos", "2027-01-25")


def test_el_aviso_separa_lo_exigible():
    texto = pagos.texto_aviso(pagos.abiertos(pagos.preparar(FILAS[:2])), HOY)
    assert "Suman: <b>S/ 1,300.00</b>" in texto and "por pagar ya: <b>S/ 1,000.00</b>" in texto


def test_recordatorio_dos_dias_antes_una_vez_y_solo_al_grupo(mundo, monkeypatch):
    enviados, guardado, llega = [], [], [False]
    monkeypatch.setattr(bot, "enviar_pagos", lambda t, chat, m: enviados.append((chat, m.texto)) or llega[0])
    monkeypatch.setattr(sh, "guardar_estado_bot", lambda clave, valor, unico=True: guardado.append((clave, valor)))
    p = bot.Programador("T")
    p.estado = {}

    def pasa(dia, hora):
        p.proximo_intento_recordatorio = 0
        p._recordatorio_pagos(dt.datetime(2027, 1, dia, hora))

    pasa(7, 10), pasa(8, 8), pasa(10, 10)
    assert not enviados
    pasa(8, 9)
    assert not guardado  # Telegram no lo acepto: se reintenta
    llega[0] = True
    pasa(9, 9), pasa(9, 15)
    assert [c for c, _ in enviados] == [GRUPO, GRUPO] and guardado == [("recordatorio_pagos", "2027-01-08")]
    assert "El día 10 sale" in enviados[1][1] and "/avance" in enviados[1][1]
    pasa(23, 9)
    assert guardado[-1][1] == "2027-01-23" and "El día 25 sale" in enviados[-1][1]
    assert "/avance" not in pagos.texto_recordatorio(dt.date(2027, 1, 8), True)
