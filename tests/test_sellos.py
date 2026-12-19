import datetime as dt
import io

from PIL import Image, ImageChops

from certificador.nucleo import construir_sello
from certificador.sellos import TIPOS, validar_sellos


def test_cajas_detectadas(plantillas):
    for tipo in TIPOS:
        p = plantillas[tipo]
        print(p.describir())  # visible con pytest -s
        dia, mes, fojas = p.caja_dia, p.caja_mes, p.caja_fojas
        for c in (dia, mes, fojas):
            assert 0 < c.x0 < c.x1 < 1 and 0 < c.y0 < c.y1 < 1
        # día y mes en la misma línea, día a la izquierda
        assert abs(dia.y1 - mes.y1) < 0.002 and dia.x1 < mes.x0
        # fojas debajo de la fecha
        assert fojas.y0 > dia.y1


def test_sello_faltante(tmp_path):
    errores = validar_sellos({TIPOS[0]: str(tmp_path / "no_existe.png"), TIPOS[1]: str(tmp_path / "x.png")})
    assert len(errores) == 2 and "No existe" in errores[0]


def test_espacio_para_firma(plantillas):
    """La franja en blanco sobre la línea del fedatario alcanza para la firma de FirmaEC
    (~13 mm de alto) con un sello de 55 mm de ancho."""
    for tipo in TIPOS:
        p = plantillas[tipo]
        f = p.caja_firma
        alto_mm = (f.y1 - f.y0) * p.alto_px / p.ancho_px * 55
        ancho_mm = (f.x1 - f.x0) * 55
        assert alto_mm >= 17.5 and ancho_mm >= 39, (alto_mm, ancho_mm)
        assert f.y0 > p.caja_fojas.y1  # debajo de la línea de fojas
        assert p.filas_agregadas > 0


def test_anio_segun_la_fecha(plantillas):
    """En 2026 se usa el sello original; en otro año se reemplaza solo el año impreso."""
    for p in plantillas.values():
        assert p.caja_anio is not None and p.admite_anio(2027)
        with Image.open(io.BytesIO(p.png)) as a, Image.open(io.BytesIO(p.png_sin_anio)) as b:
            x0, y0, x1, y1 = ImageChops.difference(a.convert("RGBA"), b.convert("RGBA")).getbbox(alpha_only=False)
            c = p.caja_anio.a_pixeles(p.ancho_px, p.alto_px)
            assert x0 >= c[0] - 3 and y0 >= c[1] - 3 and x1 <= c[2] + 3 and y1 <= c[3] + 3
        assert p.caja_anio.x0 > p.caja_mes.x1
        with construir_sello(p, dt.date(2026, 12, 31), 1) as doc:
            assert "202" not in doc[0].get_text()
        with construir_sello(p, dt.date(2027, 1, 4), 1) as doc:
            assert "2027" in doc[0].get_text()
