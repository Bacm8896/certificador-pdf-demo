"""Verifica que el procesamiento no crea archivos PDF/PNG/ZIP en disco.

Equivalente en proceso a `strace -f -e trace=openat,creat` (portable a Windows):
un audit hook registra toda apertura de archivo en modo escritura desde Python,
y además se comparan instantáneas de los directorios temporales y de trabajo.
"""
import os
import sys
import tempfile
from pathlib import Path

from conftest import A4, CARTA, pdf_sintetico
from certificador.nucleo import crear_zip, procesar_lote, renderizar_png
from certificador.sellos import TIPO_COMPULSA, TIPO_FIEL

_ACTIVO = {"on": False}
_ESCRITURAS: list[str] = []
_EXT = (".pdf", ".png", ".zip")


def _hook(evento, args):
    if not _ACTIVO["on"]:
        return
    if evento == "open":
        ruta, modo, banderas = (list(args) + [None, None, None])[:3]
        escritura = (isinstance(modo, str) and any(c in modo for c in "wax+")) or (
            isinstance(banderas, int) and banderas & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if escritura:
            _ESCRITURAS.append(str(ruta))
    elif evento in ("os.rename", "os.replace", "shutil.copyfile", "shutil.move"):
        _ESCRITURAS.append(str(args))


sys.addaudithook(_hook)


def _instantanea():
    archivos = set()
    for base in {Path(tempfile.gettempdir()), Path.cwd(), Path(__file__).resolve().parent.parent}:
        for raiz, _, nombres in os.walk(base):
            if raiz.count(os.sep) - str(base).count(os.sep) > 2:
                continue
            archivos.update(os.path.join(raiz, n) for n in nombres if n.lower().endswith(_EXT))
    return archivos


def test_cero_archivos_creados(plantillas, fecha):
    antes = _instantanea()
    archivos = [("a.pdf", pdf_sintetico([{"tam": A4}, {"tam": CARTA, "rot": 90}])),
                ("b.pdf", pdf_sintetico([{"tam": A4, "rot": 270}]))]
    _ACTIVO["on"] = True
    try:
        res = procesar_lote(archivos, [TIPO_FIEL, TIPO_COMPULSA], fecha, plantillas)
        crear_zip(res)
        for r in res:
            renderizar_png(r.pdf)
    finally:
        _ACTIVO["on"] = False
    assert all(r.ok for r in res)
    sospechosas = [e for e in _ESCRITURAS if e.lower().endswith(_EXT) or "'" in e]
    assert sospechosas == [], sospechosas
    print(f"Aperturas en modo escritura registradas: {len(_ESCRITURAS)} -> {_ESCRITURAS}")
    assert _instantanea() - antes == set()


def test_lote_zip_sin_disco(plantillas_prueba, fecha):
    """Leer el ZIP de entrada y armar el de salida con su informe Excel ocurre solo en memoria."""
    import io
    import zipfile

    from certificador.paquete import armar_paquete, leer_zip

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("Lote/Año/a.pdf", pdf_sintetico([{"tam": A4}]))
        z.writestr("Lote/acta.docx", b"word")
    antes = _instantanea()
    _ESCRITURAS.clear()
    _ACTIVO["on"] = True
    try:
        entradas = leer_zip(buffer.getvalue())
        archivos = [(e.ruta, e.datos) for e in entradas if e.es_pdf]
        res = procesar_lote(archivos, [TIPO_FIEL], fecha, plantillas_prueba, prefijo="", carpetas=True)
        salida = armar_paquete(entradas, res, fecha_certificacion=fecha)
    finally:
        _ACTIVO["on"] = False
    assert res[0].ok and salida
    assert _ESCRITURAS == [], _ESCRITURAS
    assert _instantanea() - antes == set()
