"""
Pide a los navegadores que NO traduzcan la app.

POR QUE: Streamlit entrega su pagina con <html lang="en">, pero esta app esta en espanol. Chrome (sobre todo en el celular) ve
la contradiccion, ofrece "traducir" y, si alguien acepta, reemplaza los textos de la pagina por otros. Streamlit (React) ya no
encuentra los nodos que esperaba y se cae con "NotFoundError: Error al ejecutar 'insertBefore' en 'Node'" en mitad del Cierre.

QUE HACE: el Dockerfile lo corre al construir la imagen: dice que la pagina es espanol y que no se traduce. Es seguro repetirlo y
nunca hace fallar el despliegue (si no puede, lo avisa y sigue).
"""

from __future__ import annotations

import os

ORIGINAL = '<html lang="en">'
NUEVO = '<html lang="es" translate="no">'
META = '<meta name="google" content="notranslate" />'


def parchear(texto: str) -> str:
    """El index.html de Streamlit en espanol y sin traduccion automatica. Repetirlo no cambia nada."""
    if ORIGINAL in texto:
        texto = texto.replace(ORIGINAL, NUEVO, 1)
    if META not in texto and "<head>" in texto:
        texto = texto.replace("<head>", f"<head>\n    {META}", 1)
    return texto


def main() -> None:
    try:
        import streamlit

        ruta = os.path.join(os.path.dirname(streamlit.__file__), "static", "index.html")
        with open(ruta, encoding="utf-8") as f:
            antes = f.read()
        despues = parchear(antes)
        if despues != antes:
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(despues)
        listo = 'translate="no"' in despues and META in despues
        print(f"[no_traducir] {'listo' if listo else 'NO se pudo aplicar (la pagina queda como viene)'}: {ruta}")
    except Exception as e:  # el despliegue no debe fallar por esto
        print(f"[no_traducir] no se aplico ({type(e).__name__}); la app funciona igual")


if __name__ == "__main__":
    main()
