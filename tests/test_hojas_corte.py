import datetime as dt

import pandas as pd

import bot_telegram as bot
import sheets_utils as sh
from tests import test_informe as ti


def _preparar(monkeypatch, acepta=True):
    prog, _, guardado = ti._programador(monkeypatch)
    registros = pd.DataFrame({"nombre": ["Yovana", "Elena", "Antigua"],
                              "fecha": [dt.date(2026, 11, 20), dt.date(2026, 12, 5), dt.date(2026, 9, 1)]})
    personal = pd.DataFrame([{"nombre": "Yovana", "local": "", "alias": "", "activo": "si", "dia_corte": "11", "dia_pago": "12"}])
    mandados = []
    monkeypatch.delenv("HOJAS_CORTE_HORA", raising=False)
    monkeypatch.setattr(bot, "_personal_df", lambda: personal)
    monkeypatch.setattr(bot, "_fresco", lambda *l: (registros, pd.DataFrame()))
    monkeypatch.setattr(bot, "_resumen_hoja", lambda *a: {})
    monkeypatch.setattr(bot, "_documento_hoja", lambda r, a, persona, desde, hasta, titulo, resumen: (persona, desde, hasta))
    monkeypatch.setattr(bot, "enviar_documento_a_todos", lambda token, doc: mandados.append(doc) or (1 if acepta else 0))
    return prog, mandados


def test_el_dia_de_corte_a_las_23_sale_la_hoja_de_cada_uno_una_sola_vez(monkeypatch):
    prog, mandados = _preparar(monkeypatch)
    prog._hojas_corte(dt.datetime(2026, 12, 11, 22, 59))
    assert mandados == []
    prog._hojas_corte(dt.datetime(2026, 12, 11, 23, 0))
    assert mandados == [("Yovana", dt.date(2026, 11, 12), dt.date(2026, 12, 11))]
    prog._hojas_corte(dt.datetime(2026, 12, 12, 9, 0))
    assert len(mandados) == 1
    prog._hojas_corte(dt.datetime(2026, 12, 31, 23, 0))   # fin de mes: quienes no tienen ciclo propio
    assert mandados[1] == ("Elena", dt.date(2026, 12, 1), dt.date(2026, 12, 31)) and len(mandados) == 2


def test_si_el_bot_estaba_apagado_sale_al_dia_siguiente_pero_no_despues(monkeypatch):
    prog, mandados = _preparar(monkeypatch)
    prog._hojas_corte(dt.datetime(2026, 12, 13, 9, 0))
    assert mandados == []
    prog._hojas_corte(dt.datetime(2026, 12, 12, 9, 0))
    assert [m[0] for m in mandados] == ["Yovana"]


def test_si_telegram_falla_se_reintenta_y_se_puede_apagar(monkeypatch):
    prog, mandados = _preparar(monkeypatch, acepta=False)
    prog._hojas_corte(dt.datetime(2026, 12, 11, 23, 0))
    assert not prog.estado.get("hoja_corte") and prog.proximo_intento_hojas > 0
    prog, mandados = _preparar(monkeypatch)
    monkeypatch.setenv("HOJAS_CORTE_HORA", "off")
    prog._hojas_corte(dt.datetime(2026, 12, 11, 23, 0))
    assert mandados == []


def test_corte_que_toca_en_meses_cortos():
    assert bot.corte_que_toca(dt.datetime(2027, 2, 28, 23, 0), 31, 23 * 60) == dt.date(2027, 2, 28)
    assert bot.corte_que_toca(dt.datetime(2027, 3, 1, 8, 0), 31, 23 * 60) == dt.date(2027, 2, 28)
    assert bot.corte_que_toca(dt.datetime(2027, 3, 15, 23, 0), 31, 23 * 60) is None


def test_los_reportes_de_todos_ya_no_salen_solos(monkeypatch):
    monkeypatch.delenv("LIQUIDACION_DIA", raising=False)
    monkeypatch.delenv("PDF_DIFERENCIAS_DIA", raising=False)
    assert bot.dia_liquidacion() is None and bot.dia_pdf_diferencias() is None


def test_la_hoja_individual_trae_el_resumen_del_trabajador():
    from tests import test_reportes as tr

    reg = tr._registros()
    persona = bot.hoja.nombres_de(reg)[0]
    desde, hasta = reg["fecha"].min(), reg["fecha"].max()
    resumen = bot.rp.resumen_trabajador(reg, tr._config(), tr._encuestas(), tr._notas(), tr._ajustes(), tr._personal(),
                                        persona, desde, hasta, hasta)
    doc = bot._documento_hoja(reg, tr._ajustes(), persona, desde, hasta, "Ciclo de prueba", resumen)
    assert doc.contenido.startswith(b"%PDF") and len(doc.texto) <= 1000
    for dato in ("Días trabajados", "Operaciones", "Meta de operaciones", "Incentivo a pagar", "autorizadas",
                 "Entregas de caja", "Descuento calculado"):
        assert dato in doc.texto, dato
