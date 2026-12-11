"""La pagina de Streamlit sale en espanol y sin traduccion automatica (evita el NotFoundError de 'insertBefore' en el Cierre)."""

import os

import streamlit

import no_traducir as nt


def _index() -> str:
    with open(os.path.join(os.path.dirname(streamlit.__file__), "static", "index.html"), encoding="utf-8") as f:
        return f.read()


def test_el_index_de_streamlit_trae_lo_que_esperamos_parchear():
    # si una version nueva de Streamlit cambia esto, el parche dejaria de aplicarse sin avisar: que lo diga esta prueba
    assert nt.ORIGINAL in _index() and "<head>" in _index()


def test_la_pagina_queda_en_espanol_sin_traducir_y_repetirlo_no_cambia_nada():
    una_vez = nt.parchear(_index())
    assert '<html lang="es" translate="no">' in una_vez and 'lang="en"' not in una_vez.split("</head>")[0].split("<html")[1].split(">")[0]
    assert una_vez.count(nt.META) == 1 and una_vez.index(nt.META) < una_vez.index("<meta charset") + 80
    assert nt.parchear(una_vez) == una_vez
