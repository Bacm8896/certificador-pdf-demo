"""Certificación de PDFs en memoria (io.BytesIO + PyMuPDF). Nada se escribe a disco."""
from __future__ import annotations

import datetime as _dt
import io
import posixpath
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field, replace

import fitz  # PyMuPDF

from .institucion import INSTITUCION, SIGLA
from .numeros import fojas_en_letras, mes_en_letras
from .sellos import ANIO_IMPRESO_EN_SELLO, TIPO_COMPULSA, TIPO_FIEL, Caja, Plantilla

COLOR_TEXTO = (0x0A / 255, 0x21 / 255, 0x40 / 255)  # #0A2140
FUENTE = "helv"
ALTURA_MAYUSCULA_HELV = 0.718
ALTURA_CIFRA_HELV = 0.722   # cifras, con el sobrante de las curvas
MM = 72 / 25.4
A4 = (595.28, 841.89)

ESQUINA_AUTO = "auto"
ESQUINAS = {
    "inf_der": "inferior derecha",
    "inf_izq": "inferior izquierda",
    "sup_der": "superior derecha",
    "sup_izq": "superior izquierda",
}
_PASO_BUSQUEDA = 6.0        # pt: desplazamiento vertical al buscar hueco libre
_HOLGURA = 2 * MM           # separación mínima entre el sello y el contenido
NOMBRE_ZIP = "Documentos_Certificados.zip"

_FRACCION_GRANDE = 0.40     # objetos que cubren >40 % de la página: se evalúan por píxeles
_DPI_TINTA = 36
_UMBRAL_TINTA = 0.004       # fracción de píxeles oscuros tolerada en la esquina
_UMBRAL_BLANCO = 0.01       # una página con menos de 1 % de tinta se considera en blanco
_FRANJA_MEMBRETE = 0.12     # fracción superior de la página ignorada (membrete/encabezado)
_FRANJA_PIE = 0.10          # fracción inferior ignorada (pie de página, «Página 2 de 2»)


class RechazoPDF(Exception):
    """PDF que no se puede certificar (cifrado, corrupto o sin páginas)."""


@dataclass(frozen=True)
class PosicionManual:
    """Posición elegida por el usuario. pagina: índice 0-based del documento original,
    o None para una hoja en blanco nueva al final. x/y: esquina superior izquierda del
    sello medida desde el borde izquierdo/superior de la página visible."""
    pagina: int | None
    x_mm: float
    y_mm: float


@dataclass
class Colocacion:
    pagina: int              # índice 0-based en el PDF certificado
    hoja_agregada: bool
    x_mm: float
    y_mm: float
    ancho_mm: float
    alto_mm: float
    pagina_ancho_mm: float
    pagina_alto_mm: float
    ultima_quitada: bool = False
    firmas_conservadas: bool = False  # se guardó como actualización incremental
    fojas: int = 0                    # fojas escritas en el sello


@dataclass
class Opciones:
    esquina: str = ESQUINA_AUTO
    hoja_en_blanco: bool = False
    ancho_mm: float = 55.0
    margen_x_mm: float = 12.0
    margen_y_mm: float = 12.0
    manual: PosicionManual | None = None
    quitar_ultima_en_blanco: bool = False
    fojas_manual: int | None = None   # número de fojas corregido a mano (None = automático)


@dataclass
class Analisis:
    nombre: str
    paginas: int = 0
    firma_previa: bool = False
    tipo_sugerido: str = TIPO_COMPULSA
    motivo_sugerencia: str = ""
    error: str | None = None
    ultima_en_blanco: bool = False   # la última foja (de 2 o más) está en blanco

    @property
    def valido(self) -> bool:
        return self.error is None


@dataclass
class Resultado:
    nombre: str
    tipo: str
    paginas: int = 0
    fojas: str = ""
    ubicacion: str = ""
    firma_previa: bool = False
    estado: str = ""
    avisos: list[str] = field(default_factory=list)
    pdf: bytes | None = None
    nombre_salida: str | None = None
    colocacion: Colocacion | None = None
    tamanos_mm: list[tuple[float, float]] = field(default_factory=list)
    ultima_en_blanco: bool = False   # en el original
    ultima_quitada: bool = False
    ancho_sello_mm: float = 0.0      # ancho solicitado para este archivo
    firmas_conservadas: bool = False # firma previa sigue válida (guardado incremental)
    fojas_num: int = 0               # fojas escritas en el sello
    fojas_manual: int | None = None  # si el usuario corrigió el número a mano
    no_certificado: bool = False     # el fedatario decidió no certificarlo (va sin sello al ZIP)
    motivo: str = ""                 # por qué no se certifica (opcional)
    original: bytes | None = None    # PDF original sin tocar, solo si no se certifica
    firma_estado: str = ""           # resultado de la firma electrónica (vacío si no se firmó)

    @property
    def ok(self) -> bool:
        return self.pdf is not None


# --------------------------------------------------------------------------- apertura

def abrir_pdf(datos: bytes) -> fitz.Document:
    if not datos:
        raise RechazoPDF("Archivo vacío")
    try:
        doc = fitz.open(stream=datos, filetype="pdf")
    except Exception as e:  # noqa: BLE001 - PyMuPDF lanza tipos variados
        raise RechazoPDF("PDF corrupto o ilegible") from e
    if doc.needs_pass or doc.is_encrypted:
        doc.close()
        raise RechazoPDF("PDF cifrado o protegido con contraseña")
    if doc.page_count == 0:
        doc.close()
        raise RechazoPDF("PDF sin páginas")
    try:
        doc[-1].get_text("blocks")
    except Exception as e:  # noqa: BLE001
        doc.close()
        raise RechazoPDF("PDF corrupto o ilegible") from e
    return doc


# --------------------------------------------------------------------------- firmas y sugerencia

def _widgets_firma(doc: fitz.Document):
    for pagina in doc:
        yield from pagina.widgets(types=[fitz.PDF_WIDGET_TYPE_SIGNATURE])


def _valor_firma(doc: fitz.Document, widget) -> str | None:
    tipo, valor = doc.xref_get_key(widget.xref, "V")
    if tipo == "xref":
        return doc.xref_object(int(valor.split()[0]), compressed=False)
    if tipo == "dict":
        return valor
    return None


def detectar_firma_previa(doc: fitz.Document) -> bool:
    if any(_valor_firma(doc, w) for w in _widgets_firma(doc)):
        return True
    return doc.get_sigflags() > 0


def _contenidos_firmas(doc: fitz.Document):
    for w in _widgets_firma(doc):
        obj = _valor_firma(doc, w)
        if not obj:
            continue
        m = re.search(r"/Contents\s*<([0-9A-Fa-f\s]*)>", obj)
        if m:  # cadena hexadecimal (lo habitual en FirmaEC)
            hexa = re.sub(r"\s", "", m.group(1))
            yield bytes.fromhex(hexa + "0" * (len(hexa) % 2))
        else:  # cadena literal: el texto del certificado aparece tal cual
            yield obj.encode("latin-1", "ignore")


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texto).upper()


def _patron_institucion() -> re.Pattern:
    return re.compile(rf"{re.escape(_normalizar(INSTITUCION))}|\b{re.escape(_normalizar(SIGLA))}\b")


_PATRON_INSTITUCION = _patron_institucion()


def sugerir_tipo(doc: fitz.Document, nombre: str = "") -> tuple[str, str]:
    """Sugerencia no vinculante: (tipo, motivo). Señales: encabezado de la primera página,
    certificado de la firma electrónica y nombre del archivo (útil en escaneos sin texto)."""
    pagina = doc[0]
    limite = pagina.rect.height * 0.25
    encabezado = []
    for b in pagina.get_text("blocks"):
        r = fitz.Rect(b[:4]) * pagina.rotation_matrix
        if r.y0 < limite:
            encabezado.append(b[4])
    if _PATRON_INSTITUCION.search(_normalizar(" ".join(encabezado))):
        return TIPO_FIEL, "El encabezado menciona a la institución"
    for contenido in _contenidos_firmas(doc):
        for texto in (contenido.decode("utf-8", "ignore"), contenido.decode("latin-1")):
            if _PATRON_INSTITUCION.search(_normalizar(texto)):
                return TIPO_FIEL, "Firma electrónica con certificado de la institución"
    base = nombre.replace("\\", "/").rsplit("/", 1)[-1]
    if _PATRON_INSTITUCION.search(_normalizar(re.sub(r"[_.]", " ", base))):
        return TIPO_FIEL, "El nombre del archivo menciona a la institución"
    if not any(p.get_text("text").strip() for p in doc.pages(0, min(3, doc.page_count))):
        return TIPO_COMPULSA, "Escaneo sin texto: no se pudo analizar, verifique el tipo"
    return TIPO_COMPULSA, "Sin referencias a la institución"


def analizar_pdf(nombre: str, datos: bytes) -> Analisis:
    a = Analisis(nombre=nombre)
    try:
        doc = abrir_pdf(datos)
    except RechazoPDF as e:
        a.error = str(e)
        return a
    try:
        a.paginas = doc.page_count
        a.firma_previa = detectar_firma_previa(doc)
        a.tipo_sugerido, a.motivo_sugerencia = sugerir_tipo(doc, nombre)
        a.ultima_en_blanco = doc.page_count > 1 and pagina_en_blanco(doc[-1])
    except Exception as e:  # noqa: BLE001
        a.error = f"PDF corrupto o ilegible ({type(e).__name__})"
    finally:
        doc.close()
    return a


# --------------------------------------------------------------------------- sello

def texto_fecha(fecha: _dt.date) -> tuple[str, str]:
    return f"{fecha.day:02d}", mes_en_letras(fecha.month)


def _escribir_en_caja(pagina: fitz.Page, caja: Caja, ancho_px: int, alto_px: int,
                      texto: str, centrado: bool) -> None:
    x0, y0, x1, y1 = caja.x0 * ancho_px, caja.y0 * alto_px, caja.x1 * ancho_px, caja.y1 * alto_px
    ancho = x1 - x0
    tam = (y1 - y0) / ALTURA_MAYUSCULA_HELV * 0.97
    while fitz.get_text_length(texto, fontname=FUENTE, fontsize=tam) > ancho and tam > 4:
        tam -= 0.25
    largo = fitz.get_text_length(texto, fontname=FUENTE, fontsize=tam)
    x = x0 + (ancho - largo) / 2 if centrado else x0 + 2
    # línea base apenas sobre los puntos: estos quedan como subrayado
    pagina.insert_text((x, y1 - 2), texto, fontname=FUENTE, fontsize=tam, color=COLOR_TEXTO)


def _escribir_anio(pagina: fitz.Page, plantilla: Plantilla, anio: int) -> None:
    """Escribe el año con el mismo alto, ancho y color que el impreso en el sello."""
    c, w, h = plantilla.caja_anio, plantilla.ancho_px, plantilla.alto_px
    x0, y0, x1, y1 = c.x0 * w, c.y0 * h, c.x1 * w, c.y1 * h
    texto = str(anio)
    tam = (y1 - y0) / ALTURA_CIFRA_HELV
    base = fitz.Point(x0, y1 - 0.02 * tam)
    angosto = (x1 - x0) / fitz.get_text_length(texto, fontname=FUENTE, fontsize=tam)
    pagina.insert_text(base, texto, fontname=FUENTE, fontsize=tam, color=plantilla.color_anio,
                       fill=plantilla.color_anio, render_mode=2, border_width=0.025,
                       morph=(base, fitz.Matrix(angosto, 1)))


def construir_sello(plantilla: Plantilla, fecha: _dt.date, fojas: int) -> fitz.Document:
    """PDF de una página con la imagen del sello y el texto vectorial."""
    w, h = plantilla.ancho_px, plantilla.alto_px
    doc = fitz.open()
    pagina = doc.new_page(width=w, height=h)
    otro_anio = fecha.year != ANIO_IMPRESO_EN_SELLO and plantilla.png_sin_anio is not None
    pagina.insert_image(pagina.rect, stream=plantilla.png_sin_anio if otro_anio else plantilla.png)
    if otro_anio:
        _escribir_anio(pagina, plantilla, fecha.year)
    dia, mes = texto_fecha(fecha)
    _escribir_en_caja(pagina, plantilla.caja_dia, w, h, dia, centrado=True)
    _escribir_en_caja(pagina, plantilla.caja_mes, w, h, mes, centrado=True)
    _escribir_en_caja(pagina, plantilla.caja_fojas, w, h, fojas_en_letras(fojas), centrado=False)
    return doc


# --------------------------------------------------------------------------- ubicación

def _obstaculos(pagina: fitz.Page) -> list[fitz.Rect]:
    """Rectángulos ocupados, en coordenadas visibles (con rotación aplicada)."""
    rot = pagina.rotation_matrix
    area_pagina = abs(pagina.rect)
    crudos: list[fitz.Rect] = []
    for b in pagina.get_text("blocks"):
        if b[6] == 0 and not b[4].strip():
            continue
        crudos.append(fitz.Rect(b[:4]))
    for info in pagina.get_image_info():
        crudos.append(fitz.Rect(info["bbox"]))
    for d in pagina.get_drawings():
        relleno, trazo = d.get("fill"), d.get("color")
        if trazo is None and relleno is not None and all(c > 0.97 for c in relleno):
            continue  # relleno blanco invisible
        crudos.append(fitz.Rect(d["rect"]))
    for w in pagina.widgets():
        crudos.append(fitz.Rect(w.rect))
    for a in pagina.annots():
        if a.type[0] not in (fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_POPUP, fitz.PDF_ANNOT_WIDGET):
            crudos.append(fitz.Rect(a.rect))
    resultado = []
    for r in crudos:
        v = (r * rot).normalize()
        v = fitz.Rect(v.x0 - 1, v.y0 - 1, v.x1 + 1, v.y1 + 1)  # líneas de grosor 0
        if abs(v) > _FRACCION_GRANDE * area_pagina:
            continue  # fondo o escaneo de página completa: lo decide el análisis de tinta
        resultado.append(v)
    return resultado


class _Tinta:
    """Render en escala de grises a baja resolución (en memoria) para medir tinta."""

    def __init__(self, pagina: fitz.Page):
        pix = pagina.get_pixmap(dpi=_DPI_TINTA, colorspace=fitz.csGRAY, alpha=False)
        self.ancho, self.alto = pix.width, pix.height
        self.escala = _DPI_TINTA / 72
        # tabla acumulada (imagen integral) de píxeles oscuros: consultas O(1)
        muestras, paso = pix.samples, pix.stride
        tabla = [[0] * (self.ancho + 1)]
        for y in range(self.alto):
            fila, previa, acumulado = [0], tabla[-1], 0
            for x, v in enumerate(muestras[y * paso:y * paso + self.ancho]):
                acumulado += v < 160
                fila.append(previa[x + 1] + acumulado)
            tabla.append(fila)
        self.tabla = tabla

    def fraccion(self, r: fitz.Rect) -> float:
        s, t = self.escala, self.tabla
        x0, x1 = max(0, int(r.x0 * s)), min(self.ancho, int(r.x1 * s) + 1)
        y0, y1 = max(0, int(r.y0 * s)), min(self.alto, int(r.y1 * s) + 1)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        oscuros = t[y1][x1] - t[y0][x1] - t[y1][x0] + t[y0][x0]
        return oscuros / ((x1 - x0) * (y1 - y0))


def pagina_en_blanco(pagina: fitz.Page) -> bool:
    """Foja sin contenido propio: el cuerpo (sin membrete ni pie de página, que se repiten en
    todas las hojas, y sin los bordes, donde quedan marcas del escáner) no tiene texto ni
    tinta, y la página no tiene campos de firma."""
    if any(True for _ in pagina.widgets()):
        return False
    r = pagina.rect
    mx = r.width * 0.06
    cuerpo = fitz.Rect(mx, r.height * _FRANJA_MEMBRETE, r.width - mx, r.height * (1 - _FRANJA_PIE))
    for b in pagina.get_text("blocks"):
        if b[4].strip() and (fitz.Rect(b[:4]) * pagina.rotation_matrix).intersects(cuerpo):
            return False
    return _Tinta(pagina).fraccion(cuerpo) < _UMBRAL_BLANCO


def _rect_esquina(pagina: fitz.Page, w: float, h: float, mx: float, my: float, esquina: str) -> fitz.Rect:
    W, H = pagina.rect.width, pagina.rect.height
    x0 = mx if esquina.endswith("izq") else W - mx - w
    y0 = my if esquina.startswith("sup") else H - my - h
    return fitz.Rect(x0, y0, x0 + w, y0 + h)


def _tamano_sello(pagina: fitz.Page, plantilla: Plantilla, opc: Opciones) -> tuple[float, float, float, float]:
    mx, my = opc.margen_x_mm * MM, opc.margen_y_mm * MM
    w = opc.ancho_mm * MM
    h = w * plantilla.alto_px / plantilla.ancho_px
    factor = min(1.0, (pagina.rect.width - 2 * mx) / w, (pagina.rect.height - 2 * my) / h)
    return w * factor, h * factor, mx, my


def colisiona(pagina: fitz.Page, r: fitz.Rect, obstaculos=None, tinta=None) -> bool:
    """True si el rectángulo (más una holgura) toca contenido de la página."""
    obstaculos = _obstaculos(pagina) if obstaculos is None else obstaculos
    r = fitz.Rect(r.x0 - _HOLGURA, r.y0 - _HOLGURA, r.x1 + _HOLGURA, r.y1 + _HOLGURA)
    if any(r.intersects(o) for o in obstaculos):
        return True
    tinta = tinta or _Tinta(pagina)
    return tinta.fraccion(r) > _UMBRAL_TINTA


def _buscar_hueco(pagina: fitz.Page, w: float, h: float, mx: float, my: float):
    """Recorre cada costado (der., izq.) de abajo hacia arriba y devuelve el hueco
    libre más bajo: (rect visible, costado) o None. Así el sello puede quedar justo
    sobre un pie de página en lugar de exigir la esquina exacta."""
    obst, tinta = _obstaculos(pagina), _Tinta(pagina)
    W, H = pagina.rect.width, pagina.rect.height
    mejor = None
    for costado in ("der", "izq"):
        x0 = W - mx - w if costado == "der" else mx
        y0 = H - my - h
        while y0 >= my - 0.01:
            r = fitz.Rect(x0, y0, x0 + w, y0 + h)
            if not colisiona(pagina, r, obst, tinta):
                if mejor is None or r.y0 > mejor[0].y0 + 0.01:
                    mejor = (r, costado)
                break
            y0 -= _PASO_BUSQUEDA
    return mejor


def _describir_posicion(pagina: fitz.Page, r: fitz.Rect, costado: str, my: float) -> str:
    lado = "derecha" if costado == "der" else "izquierda"
    H = pagina.rect.height
    if abs(r.y1 - (H - my)) < 0.5:
        return f"inferior {lado}"
    if abs(r.y0 - my) < 0.5:
        return f"superior {lado}"
    return f"{lado}, a {round((H - r.y1) / MM)} mm del borde inferior"


def _agregar_hoja(doc: fitz.Document) -> fitz.Page:
    return doc.new_page(-1, width=A4[0], height=A4[1])


def estampar(doc: fitz.Document, sello: fitz.Document, plantilla: Plantilla,
             opc: Opciones) -> tuple[str, list[str], Colocacion]:
    """Coloca el sello y devuelve (ubicación usada, avisos, colocación)."""
    avisos: list[str] = []
    forzada = opc.esquina if opc.esquina in ESQUINAS else None
    pagina = doc[-1]
    agregada = False
    w, h, mx, my = _tamano_sello(pagina, plantilla, opc)
    manual = opc.manual

    if manual is not None:
        if manual.pagina is None or manual.pagina >= doc.page_count:
            pagina, agregada = _agregar_hoja(doc), True
        else:
            pagina = doc[max(0, manual.pagina)]
        w, h, mx, my = _tamano_sello(pagina, plantilla, opc)
        x = min(max(0.0, manual.x_mm * MM), pagina.rect.width - w)
        y = min(max(0.0, manual.y_mm * MM), pagina.rect.height - h)
        visible = fitz.Rect(x, y, x + w, y + h)
        posicion = f"{round(x / MM)} mm desde la izquierda, {round(y / MM)} mm desde arriba"
        if not agregada and colisiona(pagina, visible):
            avisos.append("La posición elegida se superpone con contenido de la página.")
    elif opc.hoja_en_blanco:
        pagina, agregada = _agregar_hoja(doc), True
        w, h, mx, my = _tamano_sello(pagina, plantilla, opc)
        visible = _rect_esquina(pagina, w, h, mx, my, forzada or "inf_der")
        posicion = ESQUINAS[forzada or "inf_der"]
    elif forzada:
        visible = _rect_esquina(pagina, w, h, mx, my, forzada)
        posicion = ESQUINAS[forzada]
        if colisiona(pagina, visible):
            avisos.append(f"La esquina forzada ({posicion}) se superpone con contenido.")
    else:
        hueco = _buscar_hueco(pagina, w, h, mx, my)
        if hueco:
            visible, costado = hueco
            posicion = _describir_posicion(pagina, visible, costado, my)
        else:
            pagina, agregada = _agregar_hoja(doc), True
            w, h, mx, my = _tamano_sello(pagina, plantilla, opc)
            visible = _rect_esquina(pagina, w, h, mx, my, "inf_der")
            posicion = ESQUINAS["inf_der"]
            avisos.append("Sin espacio libre en la última página: se agregó una hoja A4 en blanco.")

    destino = visible * pagina.derotation_matrix
    pagina.show_pdf_page(destino, sello, 0, rotate=pagina.rotation)
    modo = "manual" if manual is not None else ("forzada" if forzada else "automática")
    ubicacion = f"Pág. {pagina.number + 1}, {posicion} ({modo})"
    if agregada:
        ubicacion += " – hoja en blanco agregada"
    colocacion = Colocacion(
        pagina=pagina.number, hoja_agregada=agregada,
        x_mm=visible.x0 / MM, y_mm=visible.y0 / MM, ancho_mm=w / MM, alto_mm=h / MM,
        pagina_ancho_mm=pagina.rect.width / MM, pagina_alto_mm=pagina.rect.height / MM,
    )
    return ubicacion, avisos, colocacion


# --------------------------------------------------------------------------- certificación

def guardar_incremental(doc: fitz.Document, original: bytes) -> bytes | None:
    """Guarda los cambios como actualización incremental, en memoria: el resultado es el PDF
    original byte a byte seguido de los cambios, así las firmas previas siguen cubriendo
    exactamente lo que firmaron. Devuelve None si no es posible (p. ej., PDF reparado).

    PyMuPDF solo permite el guardado incremental sobre un archivo en disco; aquí se usa la
    misma función interna de MuPDF (pdf_write_document) escribiendo a un BytesIO."""
    if doc.is_repaired:
        return None
    try:
        pdf = fitz._as_pdf_document(doc)
        opciones = fitz.mupdf.PdfWriteOptions()
        opciones.do_incremental = 1
        opciones.do_compress = 1
        opciones.dont_regenerate_id = 1
        buffer = io.BytesIO()
        salida = fitz.JM_new_output_fileptr(buffer)
        fitz.mupdf.pdf_write_document(pdf, salida, opciones)
        salida.fz_close_output()
    except Exception:  # noqa: BLE001
        return None
    resultado = buffer.getvalue()
    return resultado if resultado.startswith(original) and len(resultado) > len(original) else None


def certificar_pdf_detallado(datos: bytes, tipo: str, fecha: _dt.date, plantilla: Plantilla,
                             opc: Opciones | None = None):
    """Devuelve (pdf, ubicación, avisos, fojas certificadas, colocación, tamaños de página en mm)."""
    opc = opc or Opciones()
    doc = abrir_pdf(datos)
    sello = None
    try:
        quitada, avisos_previos = False, []
        if opc.quitar_ultima_en_blanco:
            if doc.page_count > 1 and pagina_en_blanco(doc[-1]):
                doc.delete_page(-1)
                quitada = True
            else:
                avisos_previos.append("No se quitó la última foja: no está en blanco o es la única.")
        paginas = doc.page_count
        tamanos = [(p.rect.width / MM, p.rect.height / MM) for p in doc]
        fojas = opc.fojas_manual or paginas
        if not 1 <= fojas <= 999:
            raise RechazoPDF(f"Número de fojas fuera de rango (1–999): {fojas}")
        sello = construir_sello(plantilla, fecha, fojas)
        ubicacion, avisos, colocacion = estampar(doc, sello, plantilla, opc)
        avisos = avisos_previos + avisos
        colocacion.ultima_quitada = quitada
        colocacion.fojas = fojas
        if quitada:
            ubicacion += " – última foja en blanco quitada"
        salida = None
        if detectar_firma_previa(doc):
            salida = guardar_incremental(doc, datos)
            if salida is None:
                avisos.append("No se pudo conservar la firma electrónica previa: quedará como no válida.")
            colocacion.firmas_conservadas = salida is not None
        if salida is None:
            salida = doc.tobytes(garbage=3, deflate=True)
    finally:
        if sello is not None:
            sello.close()
        doc.close()
    return salida, ubicacion, avisos, paginas, colocacion, tamanos


def certificar_pdf(datos: bytes, tipo: str, fecha: _dt.date, plantilla: Plantilla,
                   opc: Opciones | None = None) -> tuple[bytes, str, list[str], int]:
    """Devuelve (pdf certificado, ubicación usada, avisos, páginas originales)."""
    return certificar_pdf_detallado(datos, tipo, fecha, plantilla, opc)[:4]


def nombres_salida(nombres: list[str], prefijo: str = "CERT_", carpetas: bool = False) -> list[str]:
    """'CERT_<nombre original>', desambiguando duplicados: 'CERT_x (2).pdf'.
    Con carpetas=True (lotes ZIP) conserva la carpeta: '<carpeta>/<prefijo><nombre>'."""
    usados: set[str] = set()
    salida = []
    for nombre in nombres:
        carpeta, base = posixpath.split(nombre.replace("\\", "/"))
        if not carpetas:
            carpeta = ""
        base = base or "documento.pdf"
        if not base.lower().endswith(".pdf"):
            base += ".pdf"
        raiz, ext = base[:-4], base[-4:]
        candidato, n = posixpath.join(carpeta, f"{prefijo}{base}"), 2
        while candidato.lower() in usados:
            candidato = posixpath.join(carpeta, f"{prefijo}{raiz} ({n}){ext}")
            n += 1
        usados.add(candidato.lower())
        salida.append(candidato)
    return salida


def procesar_lote(archivos: list[tuple[str, bytes]], tipos: list[str], fecha: _dt.date,
                  plantillas: dict[str, Plantilla], opc: Opciones | None = None,
                  ajustes: list[dict | None] | None = None, prefijo: str = "CERT_",
                  carpetas: bool = False) -> list[Resultado]:
    """Certifica cada archivo; un archivo rechazado no aborta el lote.
    `prefijo` antecede al nombre de salida ("" lo conserva) y `carpetas` conserva la carpeta
    de origen en el nombre de salida (lotes ZIP).
    `ajustes[i]` sobrescribe campos de Opciones para el archivo i
    (p. ej. {"manual": PosicionManual(...), "quitar_ultima_en_blanco": True})."""
    resultados = []
    for i, ((nombre, datos), tipo) in enumerate(zip(archivos, tipos)):
        r = Resultado(nombre=nombre, tipo=tipo)
        try:
            analisis = analizar_pdf(nombre, datos)
            if not analisis.valido:
                raise RechazoPDF(analisis.error)
            r.firma_previa, r.ultima_en_blanco = analisis.firma_previa, analisis.ultima_en_blanco
            opc_archivo = opc or Opciones()
            if ajustes and ajustes[i]:
                opc_archivo = replace(opc_archivo, **ajustes[i])
            (r.pdf, r.ubicacion, r.avisos, r.paginas, r.colocacion,
             r.tamanos_mm) = certificar_pdf_detallado(datos, tipo, fecha, plantillas[tipo], opc_archivo)
            r.ultima_quitada = r.colocacion.ultima_quitada
            r.ancho_sello_mm = opc_archivo.ancho_mm
            r.firmas_conservadas = r.colocacion.firmas_conservadas
            r.fojas_num, r.fojas_manual = r.colocacion.fojas, opc_archivo.fojas_manual
            r.fojas = fojas_en_letras(r.fojas_num)
            r.estado = "Certificado" + (" (con avisos)" if r.avisos else "")
        except RechazoPDF as e:
            r.estado = f"Rechazado: {e}"
        except Exception as e:  # noqa: BLE001 - nunca abortar el lote
            r.estado = f"Error: {type(e).__name__}: {e}"
        resultados.append(r)
    for r, nombre in zip([r for r in resultados if r.ok],
                         nombres_salida([r.nombre for r in resultados if r.ok], prefijo, carpetas)):
        r.nombre_salida = nombre
    return resultados


PREFIJO_NO_CERTIFICADO = "NO_CERTIFICADO_"


def marcar_no_certificado(r: Resultado, datos: bytes, motivo: str = "") -> Resultado:
    """Resultado de un documento que el fedatario decide no certificar: sin sello, sin firma y
    sin avisos; el original va al ZIP con el nombre 'NO_CERTIFICADO_<nombre>'."""
    motivo = " ".join((motivo or "").split())
    return Resultado(nombre=r.nombre, tipo=r.tipo, paginas=r.paginas, firma_previa=r.firma_previa,
                     estado="No certificado" + (f": {motivo}" if motivo else ""),
                     no_certificado=True, motivo=motivo, original=datos)


def renombrar_no_certificados(resultados: list[Resultado], carpetas: bool = False) -> None:
    """Asigna 'NO_CERTIFICADO_<nombre>' a los no certificados, sin repetir nombres entre ellos."""
    marcados = [r for r in resultados if r.no_certificado]
    for r, nombre in zip(marcados, nombres_salida([r.nombre for r in marcados], PREFIJO_NO_CERTIFICADO,
                                                  carpetas)):
        r.nombre_salida = nombre


def crear_zip(resultados: list[Resultado]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for r in resultados:
            if r.ok:
                z.writestr(r.nombre_salida, r.pdf)
            elif r.no_certificado and r.original is not None:
                z.writestr(r.nombre_salida, r.original)
    return buffer.getvalue()


def renderizar_png(pdf: bytes, indice: int = -1, dpi: int = 110) -> bytes:
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        return doc[indice].get_pixmap(dpi=dpi, alpha=False).tobytes("png")
