"""Carga de los sellos PNG y detección programática de las líneas punteadas.

Las cajas (fecha: día y mes; fojas) se detectan escaneando píxeles con PIL:
se buscan componentes conexos pequeños y casi cuadrados (puntos) alineados en
una misma fila con paso regular. Las coordenadas se guardan relativas (0..1)
al tamaño de la imagen.
"""
from __future__ import annotations

import io
import os
import statistics
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image

TIPO_FIEL = "Fiel Copia del Original"
TIPO_COMPULSA = "Compulsa"
TIPOS = (TIPO_FIEL, TIPO_COMPULSA)

DIR_BASE = Path(__file__).resolve().parent.parent
RUTAS_POR_DEFECTO = {
    TIPO_FIEL: os.environ.get(
        "CERT_SELLO_FIEL", str(DIR_BASE / "sellos" / "Sello_Fiel_Copia.png")
    ),
    TIPO_COMPULSA: os.environ.get(
        "CERT_SELLO_COMPULSA", str(DIR_BASE / "sellos" / "Sello_Compulsa.png")
    ),
}
ANIO_IMPRESO_EN_SELLO = 2026  # el sello trae "de 2026" impreso
# Alto mínimo de la franja en blanco para la firma, relativo al ancho del sello.
# 18/55: con un sello de 55 mm de ancho quedan 18 mm libres (la firma de FirmaEC mide ~13 mm).
ESPACIO_FIRMA_RELATIVO = float(os.environ.get("CERT_ESPACIO_FIRMA", 18 / 55))


class SelloError(Exception):
    pass


@dataclass(frozen=True)
class Caja:
    """Caja relativa (0..1) respecto al ancho/alto de la imagen del sello."""
    x0: float
    y0: float
    x1: float
    y1: float

    def a_pixeles(self, ancho: int, alto: int) -> tuple[int, int, int, int]:
        return (round(self.x0 * ancho), round(self.y0 * alto),
                round(self.x1 * ancho), round(self.y1 * alto))


@dataclass(frozen=True)
class Plantilla:
    tipo: str
    ruta: str
    png: bytes
    ancho_px: int
    alto_px: int
    caja_dia: Caja
    caja_mes: Caja
    caja_fojas: Caja
    caja_firma: Caja          # franja en blanco sobre la línea del fedatario
    filas_agregadas: int = 0  # filas en blanco añadidas para ampliar la franja de firma
    # Para fechas de otro año: el mismo sello sin el año impreso y dónde escribir el nuevo.
    png_sin_anio: bytes | None = None
    caja_anio: Caja | None = None
    color_anio: tuple[float, float, float] = (0x0A / 255, 0x21 / 255, 0x40 / 255)

    def admite_anio(self, anio: int) -> bool:
        return anio == ANIO_IMPRESO_EN_SELLO or self.png_sin_anio is not None

    def describir(self) -> str:
        filas = [f"{self.tipo}: {Path(self.ruta).name} ({self.ancho_px}x{self.alto_px} px, "
                 f"+{self.filas_agregadas} px de espacio para firma)"]
        for nombre, c in (("día", self.caja_dia), ("mes", self.caja_mes), ("fojas", self.caja_fojas),
                          ("firma", self.caja_firma), ("año", self.caja_anio)):
            if c is None:
                continue
            px = c.a_pixeles(self.ancho_px, self.alto_px)
            filas.append(
                f"  {nombre:<6} rel=({c.x0:.4f}, {c.y0:.4f}, {c.x1:.4f}, {c.y1:.4f})  px={px}"
            )
        return "\n".join(filas)


@dataclass
class _Comp:
    x0: int
    y0: int
    x1: int
    y1: int
    area: int

    @property
    def w(self) -> int:
        return self.x1 - self.x0 + 1

    @property
    def h(self) -> int:
        return self.y1 - self.y0 + 1

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


def _componentes(mascara: list[bytearray], ancho: int, alto: int) -> list[_Comp]:
    vistos = [bytearray(ancho) for _ in range(alto)]
    comps: list[_Comp] = []
    for y in range(alto):
        fila = mascara[y]
        for x in range(ancho):
            if not fila[x] or vistos[y][x]:
                continue
            pila = [(x, y)]
            vistos[y][x] = 1
            x0 = x1 = x
            y0 = y1 = y
            area = 0
            while pila:
                cx, cy = pila.pop()
                area += 1
                x0, x1 = min(x0, cx), max(x1, cx)
                y0, y1 = min(y0, cy), max(y1, cy)
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < ancho and 0 <= ny < alto and mascara[ny][nx] and not vistos[ny][nx]:
                        vistos[ny][nx] = 1
                        pila.append((nx, ny))
            comps.append(_Comp(x0, y0, x1, y1, area))
    return comps


def _es_punto(c: _Comp, max_lado: int) -> bool:
    return (2 <= c.w <= max_lado and 2 <= c.h <= max_lado and abs(c.w - c.h) <= 2
            and c.area >= 0.5 * c.w * c.h)


def detectar_cajas(imagen: Image.Image) -> tuple[Caja, Caja, Caja]:
    """Devuelve (caja_dia, caja_mes, caja_fojas) en coordenadas relativas."""
    rgba = imagen.convert("RGBA")
    gris = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("L")
    ancho, alto = gris.size
    datos = gris.tobytes()
    mascara = [bytearray(1 if v < 128 else 0 for v in datos[y * ancho:(y + 1) * ancho])
               for y in range(alto)]
    comps = _componentes(mascara, ancho, alto)

    max_lado = max(4, round(ancho * 0.015))  # ~8 px en un sello de 557 px
    puntos = [c for c in comps if _es_punto(c, max_lado)]
    if not puntos:
        raise SelloError("No se encontraron puntos en el sello")
    lado = statistics.median(c.w for c in puntos)
    salto_max = 2.5 * lado

    # Agrupar puntos por fila (centro vertical similar)
    filas: list[list[_Comp]] = []
    for p in sorted(puntos, key=lambda c: c.cy):
        if filas and abs(filas[-1][0].cy - p.cy) <= 2:
            filas[-1].append(p)
        else:
            filas.append([p])

    corridas: list[list[_Comp]] = []
    for fila in filas:
        fila.sort(key=lambda c: c.x0)
        actual = [fila[0]]
        for p in fila[1:]:
            if p.x0 - actual[-1].x1 <= salto_max:
                actual.append(p)
            else:
                corridas.append(actual)
                actual = [p]
        corridas.append(actual)
    corridas = [c for c in corridas if len(c) >= 4]

    # Fila de fecha: la que tiene dos corridas; fojas: una corrida debajo
    por_fila: dict[int, list[list[_Comp]]] = {}
    for c in corridas:
        clave = round(statistics.median(p.cy for p in c))
        por_fila.setdefault(clave, []).append(c)
    claves = sorted(por_fila)
    fila_fecha = next((k for k in claves if len(por_fila[k]) == 2), None)
    if fila_fecha is None:
        raise SelloError(f"No se detectó la línea de fecha (corridas: {len(corridas)})")
    fila_fojas = next((k for k in claves if k > fila_fecha and len(por_fila[k]) == 1), None)
    if fila_fojas is None:
        raise SelloError("No se detectó la línea de fojas")

    glifos = [c for c in comps if not _es_punto(c, max_lado) and c.h > 2 * lado]

    def metricas_linea(corrida: list[_Comp]) -> tuple[int, int, int]:
        """(tope de mayúsculas, línea base, borde derecho del texto de la línea)."""
        tope_puntos = min(p.y0 for p in corrida)
        base = max(p.y1 for p in corrida)
        en_linea = [g for g in glifos if abs(g.y1 - base) <= 3 and g.h < 10 * lado]
        if not en_linea:
            raise SelloError("No se encontró texto alrededor de la línea punteada")
        topes = sorted(g.y0 for g in en_linea)
        tope = topes[len(topes) // 4]  # cuartil alto: mayúsculas/dígitos, no minúsculas
        derecha = max(g.x1 for g in en_linea)
        return tope, tope_puntos, derecha

    dia, mes = sorted(por_fila[fila_fecha], key=lambda c: c[0].x0)
    fojas = por_fila[fila_fojas][0]
    tope_f, base_f, derecha_f = metricas_linea(dia)
    _, base_j, _ = metricas_linea(fojas)
    tope_j = base_j - (base_f - tope_f)  # misma fuente: misma altura de texto

    def rel(x0, y0, x1, y1) -> Caja:
        return Caja(x0 / ancho, y0 / alto, x1 / ancho, y1 / alto)

    holgura = lado
    caja_dia = rel(dia[0].x0 - holgura, tope_f, dia[-1].x1 + holgura, base_f)
    caja_mes = rel(mes[0].x0 - holgura, tope_f, mes[-1].x1 + holgura, base_f)
    # Fojas: desde los puntos hasta el borde derecho del texto del sello
    caja_fojas = rel(fojas[0].x0, tope_j, max(fojas[-1].x1, derecha_f), base_j)
    return caja_dia, caja_mes, caja_fojas


def detectar_anio(imagen: Image.Image, caja_mes: Caja) -> tuple[int, int, int, int] | None:
    """Caja en px (x1/y1 exclusivos) de las cuatro cifras del año impreso al final de la línea
    de fecha, o None si no se reconocen con seguridad."""
    ancho, alto = imagen.size
    _, y0, x0, y1 = caja_mes.a_pixeles(ancho, alto)
    margen = y1 - y0
    arriba, abajo = y0 - margen // 2, y1 + margen // 2
    zona = imagen.convert("RGBA").crop((x0, arriba, int(ancho * 0.95), abajo))
    gris = Image.alpha_composite(Image.new("RGBA", zona.size, "white"), zona).convert("L")
    w, h = gris.size
    datos = gris.tobytes()
    comps = _componentes([bytearray(1 if v < 128 else 0 for v in datos[y * w:(y + 1) * w])
                          for y in range(h)], w, h)
    cifras = sorted((c for c in comps if c.h > 0.6 * (y1 - y0)), key=lambda c: c.x0)[-4:]
    if len(cifras) < 4:
        return None
    alturas = [c.h for c in cifras]
    juntas = all(0 <= b.x0 - a.x1 <= 0.5 * max(alturas) for a, b in zip(cifras, cifras[1:]))
    if not juntas or max(alturas) - min(alturas) > 3 or max(c.w for c in cifras) > max(alturas):
        return None
    return (x0 + cifras[0].x0, arriba + min(c.y0 for c in cifras),
            x0 + cifras[-1].x1 + 1, arriba + max(c.y1 for c in cifras) + 1)


def quitar_anio(imagen: Image.Image, caja: tuple[int, int, int, int]) -> tuple[Image.Image, tuple]:
    """(copia sin el año, color RGB 0..1 de las cifras). El resto de la imagen no cambia."""
    cifras = imagen.convert("RGBA").crop(caja)
    tinta = [p[:3] for p in cifras.get_flattened_data() if p[3] > 250 and sum(p[:3]) < 300]
    color = tuple(statistics.median(c) / 255 for c in zip(*tinta)) if tinta else (0.0, 0.0, 0.0)
    x0, y0, x1, y1 = caja
    borde = 3  # incluye el suavizado alrededor de las cifras
    limpia = imagen.copy()
    fondo = imagen.getpixel((x0 - borde - 1, y0 - borde))
    limpia.paste(fondo, (x0 - borde, y0 - borde, x1 + borde, y1 + borde))
    return limpia, color


def detectar_franja_firma(imagen: Image.Image) -> tuple[int, int]:
    """(y0, y1) en px de la franja en blanco más alta de la mitad inferior que termina
    justo sobre una línea horizontal larga (la línea de 'SERVIDOR / FEDATARIO')."""
    rgba = imagen.convert("RGBA")
    gris = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("L")
    ancho, alto = gris.size
    datos = gris.tobytes()
    x0, x1 = int(ancho * 0.07), int(ancho * 0.93)  # interior, sin el marco
    oscuros = [sum(1 for v in datos[y * ancho + x0:y * ancho + x1] if v < 128) for y in range(alto)]
    mejor, y = None, alto // 2
    while y < alto:
        if oscuros[y] == 0:
            inicio = y
            while y < alto and oscuros[y] == 0:
                y += 1
            if y < alto and oscuros[y] > 0.7 * (x1 - x0) and (mejor is None or y - inicio > mejor[1] - mejor[0]):
                mejor = (inicio, y)
        y += 1
    if mejor is None:
        raise SelloError("No se detectó el espacio para la firma sobre la línea del fedatario")
    return mejor


def ampliar_espacio_firma(imagen: Image.Image, franja: tuple[int, int],
                          relativo: float = ESPACIO_FIRMA_RELATIVO) -> tuple[Image.Image, int]:
    """Duplica filas en blanco en medio de la franja hasta que mida `relativo` × ancho.
    Todo lo que está sobre y bajo la franja queda idéntico. Devuelve (imagen, filas añadidas)."""
    ancho, alto = imagen.size
    extra = max(0, round(relativo * ancho) - (franja[1] - franja[0]))
    if not extra:
        return imagen, 0
    medio = (franja[0] + franja[1]) // 2
    nueva = Image.new(imagen.mode, (ancho, alto + extra))
    nueva.paste(imagen.crop((0, 0, ancho, medio)), (0, 0))
    nueva.paste(imagen.crop((0, medio, ancho, medio + 1)).resize((ancho, extra), Image.NEAREST), (0, medio))
    nueva.paste(imagen.crop((0, medio, ancho, alto)), (0, medio + extra))
    return nueva, extra


@lru_cache(maxsize=8)
def _cargar(ruta: str, mtime: float, tamano: int, tipo: str) -> Plantilla:
    with open(ruta, "rb") as f:
        png = f.read()
    with Image.open(io.BytesIO(png)) as im:
        im.load()
        ancho, alto0 = im.size
        cajas = detectar_cajas(im)
        franja = detectar_franja_firma(im)
        ampliada, extra = ampliar_espacio_firma(im, franja)
        buffer = io.BytesIO()  # solo en memoria
        ampliada.save(buffer, format="PNG", optimize=True)
        anio_px = detectar_anio(im, cajas[1])
        sin_anio, color = None, (0.0, 0.0, 0.0)
        if anio_px:
            limpia, color = quitar_anio(ampliada, anio_px)  # el año está sobre la franja añadida
            buffer_anio = io.BytesIO()
            limpia.save(buffer_anio, format="PNG", optimize=True)
            sin_anio = buffer_anio.getvalue()
    alto = alto0 + extra

    def reescalar(c: Caja) -> Caja:  # las cajas están sobre la franja: mismas filas en px
        return Caja(c.x0, c.y0 * alto0 / alto, c.x1, c.y1 * alto0 / alto)

    dia, mes, fojas = (reescalar(c) for c in cajas)
    firma = Caja(0.07, franja[0] / alto, 0.93, (franja[1] + extra) / alto)
    anio = Caja(anio_px[0] / ancho, anio_px[1] / alto, anio_px[2] / ancho, anio_px[3] / alto) if anio_px else None
    return Plantilla(tipo, ruta, buffer.getvalue(), ancho, alto, dia, mes, fojas, firma, extra,
                     sin_anio, anio, color)


def cargar_plantilla(tipo: str, ruta: str | None = None) -> Plantilla:
    ruta = ruta or RUTAS_POR_DEFECTO[tipo]
    if not os.path.isfile(ruta):
        raise SelloError(f"No existe el sello para '{tipo}': {ruta}")
    st = os.stat(ruta)
    return _cargar(ruta, st.st_mtime, st.st_size, tipo)


def cargar_plantillas(rutas: dict[str, str] | None = None) -> dict[str, Plantilla]:
    rutas = rutas or RUTAS_POR_DEFECTO
    return {tipo: cargar_plantilla(tipo, rutas.get(tipo)) for tipo in TIPOS}


def validar_sellos(rutas: dict[str, str] | None = None) -> list[str]:
    """Lista de errores (vacía si ambos sellos existen y se detectan sus cajas)."""
    errores = []
    rutas = rutas or RUTAS_POR_DEFECTO
    for tipo in TIPOS:
        try:
            cargar_plantilla(tipo, rutas.get(tipo))
        except (SelloError, OSError) as e:
            errores.append(str(e))
    return errores


if __name__ == "__main__":
    for p in cargar_plantillas().values():
        print(p.describir())
