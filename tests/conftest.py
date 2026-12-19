import datetime as dt
import sys
from pathlib import Path

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from certificador.sellos import cargar_plantillas, validar_sellos  # noqa: E402

FECHA = dt.date(2026, 11, 19)
A4 = (595.28, 841.89)
CARTA = (612, 792)
OFICIO = (612, 936)  # 216 x 330 mm


@pytest.fixture(scope="session")
def plantillas():
    if validar_sellos():
        pytest.skip("Sellos PNG no disponibles (no se incluyen en el repositorio)")
    return cargar_plantillas()


@pytest.fixture
def fecha():
    return FECHA


def pdf_sintetico(paginas, encabezado="Empresa Ejemplo S.A.", cuerpo=True):
    """paginas: lista de dicts {tam, rot, cropbox}. Texto en coordenadas visibles arriba."""
    doc = fitz.open()
    for i, p in enumerate(paginas):
        w, h = p.get("tam", A4)
        pg = doc.new_page(width=w, height=h)
        if p.get("cropbox"):
            pg.set_cropbox(fitz.Rect(p["cropbox"]))
        rot = p.get("rot", 0)
        pg.set_rotation(rot)
        # escribir en coordenadas visibles: transformar a no rotadas
        def en(x, y):
            return fitz.Point(x, y) * pg.derotation_matrix
        if i == 0 and encabezado:
            pg.insert_text(en(60, 60), encabezado, fontsize=12, rotate=rot)
        if cuerpo:
            pg.insert_text(en(60, 120), f"Contenido de la página {i + 1}", fontsize=11, rotate=rot)
    datos = doc.tobytes()
    doc.close()
    return datos


def lineas_visibles(pdf: bytes, indice: int = -1):
    """[(texto, rect visible, dirección visible)] de la página indicada."""
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        pg = doc[indice]
        m = pg.rotation_matrix
        rot_sin_traslacion = fitz.Matrix(m.a, m.b, m.c, m.d, 0, 0)
        salida = []
        for b in pg.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                texto = "".join(s["text"] for s in ln["spans"])
                d = fitz.Point(ln["dir"]) * rot_sin_traslacion
                salida.append((texto, (fitz.Rect(ln["bbox"]) * m).normalize(), d))
        return salida, fitz.Rect(pg.rect)


@pytest.fixture(scope="session")
def plantillas_prueba():
    """Sellos sintéticos (sin los PNG institucionales) para probar el flujo completo del lote."""
    import io

    from PIL import Image, ImageDraw

    from certificador.sellos import TIPOS, Caja, Plantilla

    ancho, alto = 557, 420
    im = Image.new("RGBA", (ancho, alto), (255, 255, 255, 0))
    ImageDraw.Draw(im).rectangle((4, 4, ancho - 5, alto - 5), outline=(10, 33, 64, 255), width=4)
    buffer = io.BytesIO()
    im.save(buffer, format="PNG")
    return {tipo: Plantilla(tipo, f"prueba_{n}.png", buffer.getvalue(), ancho, alto,
                            Caja(0.20, 0.40, 0.30, 0.45), Caja(0.40, 0.40, 0.70, 0.45),
                            Caja(0.20, 0.52, 0.90, 0.57), Caja(0.07, 0.62, 0.93, 0.85))
            for n, tipo in enumerate(TIPOS)}
