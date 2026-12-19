"""Genera sellos de ejemplo (genéricos) en `sellos/` para probar la app sin sellos institucionales.

    python herramientas/crear_sellos_ejemplo.py

Cada sello tiene lo que la app detecta en la imagen: la línea de fecha con dos tramos punteados
(día y mes) y el año impreso, la línea de fojas punteada, la franja en blanco para la firma y la
línea del servidor/fedatario. Solo usa Pillow (la fuente que trae incorporada).
"""
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from certificador.institucion import INSTITUCION  # noqa: E402
from certificador.sellos import ANIO_IMPRESO_EN_SELLO, RUTAS_POR_DEFECTO, TIPO_COMPULSA, TIPO_FIEL  # noqa: E402

ANCHO, ALTO = 557, 800
TINTA = (10, 45, 130, 255)
BLANCO = (255, 255, 255, 255)
PUNTO, PASO = 5, 9          # lado del punto y separación entre puntos (px)


def _fuente(tamano: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=tamano)


def _puntos(d: ImageDraw.ImageDraw, x: int, base: int, cantidad: int) -> int:
    """Dibuja una línea punteada apoyada en la línea base; devuelve la x final."""
    for i in range(cantidad):
        x0 = x + i * PASO
        d.rectangle((x0, base - PUNTO, x0 + PUNTO - 1, base - 1), fill=TINTA)
    return x + cantidad * PASO


def _texto(d: ImageDraw.ImageDraw, x: int, base: int, texto: str, fuente) -> int:
    d.text((x, base), texto, font=fuente, fill=TINTA, anchor="ls")
    return x + round(d.textlength(texto, font=fuente))


def _sin_tildes(texto: str) -> str:
    """La fuente incorporada de Pillow no trae mayúsculas con tilde."""
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def _centrado(d: ImageDraw.ImageDraw, base: int, texto: str, fuente) -> None:
    d.text((ANCHO / 2, base), texto, font=fuente, fill=TINTA, anchor="ms")


def crear_sello(tipo: str) -> Image.Image:
    im = Image.new("RGBA", (ANCHO, ALTO), (255, 255, 255, 0))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, ANCHO - 1, ALTO - 1), outline=TINTA, width=10)
    d.rectangle((0, 0, ANCHO - 1, 150), fill=TINTA)                       # banda superior
    d.text((ANCHO / 2, 62), _sin_tildes(INSTITUCION.upper()), font=_fuente(28), fill=BLANCO, anchor="ms")
    d.text((ANCHO / 2, 118), _sin_tildes(tipo.upper()), font=_fuente(34), fill=BLANCO, anchor="ms")
    _centrado(d, 205, "Certifico que el presente documento es copia", _fuente(19))
    _centrado(d, 237, "del que reposa en los archivos de la institucion", _fuente(19))

    linea = _fuente(22)
    base = 300
    x = _texto(d, 40, base, "Fecha", linea) + 14
    x = _puntos(d, x, base, 6) + 10
    x = _texto(d, x, base, "de", linea) + 10
    x = _puntos(d, x, base, 14) + 10
    _texto(d, x, base, f"de {ANIO_IMPRESO_EN_SELLO}", linea)

    base = 350
    x = _texto(d, 40, base, "Fojas", linea) + 14
    _puntos(d, x, base, 32)

    y_linea = 570                                                          # franja para la firma encima
    d.line((ANCHO * 0.12, y_linea, ANCHO * 0.88, y_linea), fill=TINTA, width=3)
    _centrado(d, y_linea + 38, "SERVIDOR / FEDATARIO AUTORIZADO", _fuente(19))
    _centrado(d, y_linea + 72, "Nombre, firma y fecha", _fuente(17))
    d.rectangle((0, 690, ANCHO - 1, ALTO - 1), fill=TINTA)                 # banda inferior
    d.text((ANCHO / 2, 755), "SELLO DE EJEMPLO", font=_fuente(24), fill=BLANCO, anchor="ms")
    return im


def main() -> None:
    for tipo in (TIPO_FIEL, TIPO_COMPULSA):
        ruta = Path(RUTAS_POR_DEFECTO[tipo])
        ruta.parent.mkdir(parents=True, exist_ok=True)
        crear_sello(tipo).save(ruta)
        print(f"{tipo}: {ruta}")


if __name__ == "__main__":
    main()
