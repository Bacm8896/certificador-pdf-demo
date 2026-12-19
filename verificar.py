"""Verificación manual (NO forma parte de la app).

Genera PDFs sintéticos, los certifica con ambos sellos, valida cada salida con
qpdf (`qpdf --check` si está en el PATH; si no, pikepdf/libqpdf) y escribe PNG
de la última página en el directorio indicado para inspección visual.

    python verificar.py <directorio_salida>
"""
import datetime as dt
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
from conftest import A4, CARTA, OFICIO, pdf_sintetico  # noqa: E402

from certificador.nucleo import procesar_lote, renderizar_png  # noqa: E402
from certificador.sellos import TIPO_COMPULSA, TIPO_FIEL, cargar_plantillas  # noqa: E402


def qpdf_check(pdf: bytes) -> str:
    if shutil.which("qpdf"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(pdf)
        try:
            r = subprocess.run(["qpdf", "--check", f.name], capture_output=True, text=True)
            return "OK (qpdf)" if r.returncode == 0 else r.stdout + r.stderr
        finally:
            Path(f.name).unlink()
    import io
    import pikepdf
    with pikepdf.open(io.BytesIO(pdf)) as p:
        problemas = p.check_pdf_syntax()
    return "OK (pikepdf/libqpdf " + pikepdf.__libqpdf_version__ + ")" if not problemas else str(problemas)


def main(salida: Path) -> int:
    salida.mkdir(parents=True, exist_ok=True)
    plantillas = cargar_plantillas()
    for p in plantillas.values():
        print(p.describir())
    muestras = [
        ("memo_institucion.pdf", pdf_sintetico([{"tam": A4}] * 21,
                                        encabezado="INSTITUCIÓN EJEMPLO"),
         TIPO_FIEL),
        ("oficio_ciudadano.pdf", pdf_sintetico([{"tam": CARTA}, {"tam": OFICIO, "rot": 90}] * 50
                                               + [{"tam": A4}]), TIPO_COMPULSA),
    ]
    res = procesar_lote([(n, d) for n, d, _ in muestras], [t for *_, t in muestras],
                        dt.date(2026, 9, 5), plantillas)
    fallos = 0
    for r in res:
        estado = qpdf_check(r.pdf)
        fallos += not estado.startswith("OK")
        png = salida / (Path(r.nombre_salida).stem + "_ultima_pagina.png")
        png.write_bytes(renderizar_png(r.pdf, dpi=150))
        print(f"{r.nombre_salida}: {r.fojas} | {r.ubicacion} | {r.estado} | qpdf: {estado} | {png}")
    return fallos


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "verificacion_salida")))
