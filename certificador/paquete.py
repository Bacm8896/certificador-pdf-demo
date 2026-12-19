"""Lotes en ZIP: lectura segura del ZIP de entrada, ZIP de salida con la misma estructura de
carpetas y el informe de certificación en Excel. Todo en memoria: nada se escribe a disco."""
from __future__ import annotations

import datetime as _dt
import hashlib
import io
import posixpath
import re
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from xml.sax.saxutils import escape

NOMBRE_INFORME = "Informe_Certificacion.xlsx"
LIMITE_BYTES = 2 * 1024 ** 3      # 2 GB descomprimidos por lote (evita "bombas" ZIP)
LIMITE_ENTRADAS = 10_000
PROFUNDIDAD_MAXIMA = 3            # ZIP dentro de ZIP: niveles que se abren
ZONA_ECUADOR = _dt.timezone(_dt.timedelta(hours=-5))
_IGNORADOS = ("__MACOSX/",)        # metadatos que agrega macOS al comprimir


class ErrorZip(Exception):
    """ZIP que no se puede procesar (mensaje apto para el usuario)."""


@dataclass
class Entrada:
    """Archivo o carpeta del lote, en el orden en que venía. ruta: relativa, con '/'."""
    ruta: str
    datos: bytes | None = None
    es_carpeta: bool = False
    fecha: tuple | None = None    # fecha/hora del archivo dentro del ZIP original
    contenedor: str = ""          # ruta del ZIP interno que lo contiene ("" = ZIP principal)
    zip_abierto: bool = False     # ZIP interno que se abrió: se arma de nuevo con sus PDF certificados
    nota: str = ""                # aviso para el informe (p. ej., ZIP interno que no se pudo abrir)

    @property
    def es_pdf(self) -> bool:
        return not self.es_carpeta and self.ruta.lower().endswith(".pdf")

    @property
    def es_zip(self) -> bool:
        return not self.es_carpeta and self.ruta.lower().endswith(".zip")

    @property
    def ruta_relativa(self) -> str:
        """Ruta dentro del ZIP que la contiene (el principal o uno interno)."""
        return self.ruta[len(self.contenedor) + 1:] if self.contenedor else self.ruta

    @property
    def extension(self) -> str:
        ext = posixpath.splitext(self.ruta)[1].lstrip(".").upper()
        return ext or "(sin extensión)"


def sha256(datos: bytes | None) -> str:
    return hashlib.sha256(datos).hexdigest() if datos is not None else ""


# --------------------------------------------------------------------------- lectura

def _nombre_real(info: zipfile.ZipInfo) -> str:
    """Nombre del archivo tal como lo escribió quien comprimió. Si el ZIP no marca UTF-8,
    Python lo lee como cp437; se prueba UTF-8 (lo habitual hoy) y luego cp850, la página de
    códigos de Windows en español (Explorador de Windows y WinRAR antiguos)."""
    if info.flag_bits & 0x800:
        nombre = info.filename
    else:
        crudo = info.filename.encode("cp437")
        try:
            nombre = crudo.decode("utf-8")
        except UnicodeDecodeError:
            nombre = crudo.decode("cp850")
    return unicodedata.normalize("NFC", nombre)


def _ruta_segura(nombre: str) -> str:
    """Ruta relativa normalizada; rechaza rutas absolutas o que salen de la carpeta ('..')."""
    ruta = nombre.replace("\\", "/")
    if ruta.startswith("/") or re.match(r"^[A-Za-z]:", ruta):
        raise ErrorZip(f"El ZIP contiene una ruta absoluta no permitida: {nombre}")
    partes = [p for p in ruta.split("/") if p not in ("", ".")]
    if any(p == ".." for p in partes):
        raise ErrorZip(f"El ZIP contiene una ruta no permitida (con «..»): {nombre}")
    return "/".join(partes)


class _Cuenta:
    """Archivos y bytes leídos en todo el lote, sumando los ZIP internos."""
    def __init__(self) -> None:
        self.entradas = 0
        self.bytes = 0


def _leer(datos: bytes, prefijo: str, profundidad: int, cuenta: _Cuenta, vistas: set[str]) -> list[Entrada]:
    try:
        z = zipfile.ZipFile(io.BytesIO(datos))
    except zipfile.BadZipFile as e:
        raise ErrorZip("El archivo no es un ZIP válido o está dañado.") from e
    with z:
        infos = z.infolist()
        cuenta.entradas += len(infos)
        cuenta.bytes += sum(i.file_size for i in infos)
        if cuenta.entradas > LIMITE_ENTRADAS:
            raise ErrorZip(f"El ZIP tiene demasiados archivos (más de {LIMITE_ENTRADAS}).")
        if cuenta.bytes > LIMITE_BYTES:
            raise ErrorZip("El ZIP descomprimido supera 2 GB: divídalo en lotes más pequeños.")
        entradas: list[Entrada] = []
        for info in infos:
            nombre = _nombre_real(info)
            if nombre.replace("\\", "/").startswith(_IGNORADOS):
                continue
            relativa = _ruta_segura(nombre)
            if not relativa:
                continue
            ruta = f"{prefijo}/{relativa}" if prefijo else relativa
            if ruta.lower() in vistas:
                continue
            vistas.add(ruta.lower())
            if info.is_dir() or nombre.endswith(("/", "\\")):
                entradas.append(Entrada(ruta, es_carpeta=True, fecha=info.date_time, contenedor=prefijo))
                continue
            if info.flag_bits & 0x1:
                raise ErrorZip(f"El ZIP tiene archivos protegidos con contraseña ({ruta}).")
            try:
                contenido = z.read(info)
            except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError, zlib.error) as e:
                raise ErrorZip(f"No se pudo leer «{ruta}» dentro del ZIP: está dañado o usa una "
                               "compresión no admitida.") from e
            entrada = Entrada(ruta, contenido, fecha=info.date_time, contenedor=prefijo)
            entradas.append(entrada)
            if entrada.es_zip:
                entradas.extend(_abrir_interno(entrada, profundidad + 1, cuenta, vistas))
    return entradas


def _abrir_interno(entrada: Entrada, profundidad: int, cuenta: _Cuenta, vistas: set[str]) -> list[Entrada]:
    """Abre un ZIP que viene dentro del lote. Si tiene PDF, sus archivos se agregan al lote y el
    ZIP se arma de nuevo en la salida; si no tiene PDF o no se puede abrir, se copia tal cual
    (con el motivo en `entrada.nota`). Nunca detiene el lote."""
    if profundidad > PROFUNDIDAD_MAXIMA:
        entrada.nota = (f"ZIP dentro de más de {PROFUNDIDAD_MAXIMA} niveles de ZIP: no se abrió; "
                        "se copió tal cual")
        return []
    prueba, vistas_prueba = _Cuenta(), set(vistas)
    prueba.entradas, prueba.bytes = cuenta.entradas, cuenta.bytes
    try:
        hijos = _leer(entrada.datos, entrada.ruta, profundidad, prueba, vistas_prueba)
    except ErrorZip as e:
        entrada.nota = f"ZIP interno que no se pudo abrir ({str(e).rstrip('.')}); se copió tal cual"
        return []
    if not any(h.es_pdf for h in hijos):
        problema = next((h for h in hijos if h.nota and "sin PDF" not in h.nota), None)
        entrada.nota = (f"ZIP interno que no se pudo abrir del todo («{problema.ruta}»: {problema.nota})"
                        if problema else "ZIP interno sin PDF: se copió tal cual")
        return []
    cuenta.entradas, cuenta.bytes = prueba.entradas, prueba.bytes
    vistas.update(vistas_prueba)
    entrada.zip_abierto = True
    return hijos


def leer_zip(datos: bytes) -> list[Entrada]:
    """Lee el ZIP en memoria y devuelve sus carpetas y archivos en el orden original. Los ZIP
    que vienen dentro se abren (hasta PROFUNDIDAD_MAXIMA niveles): sus archivos siguen a la
    entrada del ZIP interno, con rutas «carpeta/interno.zip/archivo»."""
    return _leer(datos, "", 0, _Cuenta(), set())


# --------------------------------------------------------------------------- salida

def _descripcion_firma_previa(r) -> str:
    if not r.firma_previa:
        return "No"
    if r.ok:
        return "Sí, sigue válida" if r.firmas_conservadas else "Sí, queda no válida"
    return "Sí"


def _fila_pdf(e: Entrada, r, revision: dict | None) -> tuple[str, str, str]:
    """(decisión, resultado, firma) de un PDF del lote."""
    if r.no_certificado:
        return "Excluido", "Va sin sello ni firma (NO_CERTIFICADO_)", "—"
    decision = "Aprobado" if revision and revision.get("decision") == "aprobado" else "Sin revisión"
    if r.ok:
        return decision, r.estado, r.firma_estado or "Sin firmar"
    if r.firma_estado:
        return decision, r.estado + " (no se incluyó en el ZIP)", r.firma_estado
    return "Rechazado", r.estado + " (no se incluyó en el ZIP)", "—"


def armar_paquete(entradas: list[Entrada], resultados: list, *, revisiones: list[dict | None] | None = None,
                  fecha_certificacion: _dt.date | None = None, firmante: str = "",
                  generado: _dt.datetime | None = None, con_informe: bool = True) -> bytes:
    """ZIP de salida con la misma estructura y el mismo orden que la entrada.

    `resultados` va en paralelo con los PDF de `entradas` (mismo orden). Los PDF aprobados van
    certificados (y firmados, si `resultados` son los firmados) con su `nombre_salida`; los
    excluidos, sin tocar como 'NO_CERTIFICADO_<nombre>'; los rechazados o con error de firma
    quedan fuera. Los demás archivos (Word, Excel, etc.) se copian tal cual. Al final se agrega
    el informe Excel en la raíz del ZIP."""
    revisiones = revisiones or [None] * len(resultados)
    generado = (generado or _dt.datetime.now(ZONA_ECUADOR)).astimezone(ZONA_ECUADOR)
    pdfs = [e for e in entradas if e.es_pdf]
    if len(pdfs) != len(resultados):
        raise ValueError("Los resultados no corresponden a los PDF del lote.")
    por_pdf = {id(e): (r, rev) for e, r, rev in zip(pdfs, resultados, revisiones)}

    # Cada ZIP (el principal "" y cada interno abierto) junta sus archivos en orden; al final
    # se arman de adentro hacia afuera para que cada ZIP interno quede en su lugar.
    contenido: dict[str, list] = {"": []}
    escritas: dict[str, set[str]] = {"": set()}
    nivel: dict[str, int] = {"": 0}
    filas: list[list] = []

    def unico(destino: str, ruta: str) -> str:
        usadas = escritas[destino]
        raiz, ext = posixpath.splitext(ruta)
        candidato, n = ruta, 2
        while candidato.lower() in usadas:
            candidato, n = f"{raiz} ({n}){ext}", n + 1
        usadas.add(candidato.lower())
        return candidato

    def relativa(destino: str, ruta: str) -> str:
        if destino and ruta.startswith(destino + "/"):
            return ruta[len(destino) + 1:]
        return posixpath.basename(ruta) if destino else ruta

    def escribir(destino: str, ruta: str, datos, fecha) -> str:
        """Agrega un archivo al ZIP `destino` y devuelve su ruta completa en la entrega."""
        ruta = unico(destino, relativa(destino, ruta))
        contenido[destino].append((ruta, datos, fecha))
        return f"{destino}/{ruta}" if destino else ruta

    for e in entradas:
        destino = e.contenedor
        if e.es_carpeta:
            ruta = unico(destino, e.ruta_relativa.rstrip("/") + "/")
            contenido[destino].append((ruta, b"", e.fecha or (1980, 1, 1, 0, 0, 0)))
            continue
        carpeta, archivo = posixpath.split(e.ruta)
        if not e.es_pdf:
            if e.zip_abierto:
                contenido[e.ruta], escritas[e.ruta] = [], set()
                nivel[e.ruta] = nivel[destino] + 1
                salida = escribir(destino, e.ruta, ("zip", e.ruta), e.fecha)
                filas.append([carpeta, archivo, "ZIP", None, "—", "—", "—", "—",
                              "ZIP interno: se abrió y se armó de nuevo con sus PDF certificados",
                              "", "", "", "—", sha256(e.datos), ("zip", e.ruta), salida])
            else:
                salida = escribir(destino, e.ruta, e.datos, e.fecha)
                filas.append([carpeta, archivo, e.extension, None, "—", "—", "—", "—",
                              e.nota or "Copiado sin cambios", "", "", "", "—",
                              sha256(e.datos), sha256(e.datos), salida])
            continue
        r, rev = por_pdf[id(e)]
        decision, resultado, firma = _fila_pdf(e, r, rev)
        if r.ok:
            datos_salida = r.pdf
        elif r.no_certificado and r.original is not None:
            datos_salida = r.original
        else:
            datos_salida = None
        salida = escribir(destino, r.nombre_salida or e.ruta, datos_salida, e.fecha) if datos_salida else "—"
        rev = rev or {}
        filas.append([carpeta, archivo, "PDF", r.paginas or None, r.tipo if not r.no_certificado else "—",
                      r.fojas or "—", _descripcion_firma_previa(r), decision, resultado,
                      r.motivo, rev.get("revisor", ""), rev.get("hora", ""), firma,
                      sha256(e.datos), sha256(datos_salida), salida])

    armados: dict[str, bytes] = {}

    def armar(destino: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for ruta, datos, fecha in contenido[destino]:
                if isinstance(datos, tuple):
                    datos = armados[datos[1]]
                info = zipfile.ZipInfo(ruta, date_time=fecha or generado.timetuple()[:6])
                info.compress_type = zipfile.ZIP_STORED if ruta.endswith("/") else zipfile.ZIP_DEFLATED
                z.writestr(info, datos)
            if not destino and con_informe:
                for fila in filas:
                    if isinstance(fila[14], tuple):
                        fila[14] = sha256(armados[fila[14][1]])
                informe = informe_xlsx(filas, fecha_certificacion=fecha_certificacion,
                                       firmante=firmante, generado=generado)
                info = zipfile.ZipInfo(unico("", NOMBRE_INFORME), date_time=generado.timetuple()[:6])
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, informe)
        return buffer.getvalue()

    for destino in sorted((d for d in contenido if d), key=nivel.__getitem__, reverse=True):
        armados[destino] = armar(destino)
    buffer = io.BytesIO(armar(""))
    return buffer.getvalue()


COLUMNAS_INFORME = [
    ("Carpeta", 28), ("Archivo", 40), ("Tipo de archivo", 12), ("Páginas", 9), ("Sello", 22),
    ("Fojas", 18), ("Firma previa", 18), ("Decisión", 12), ("Resultado", 34), ("Motivo", 30),
    ("Revisado por", 26), ("Revisado el", 18), ("Firma electrónica", 24),
    ("SHA-256 original", 66), ("SHA-256 entregado", 66), ("Archivo de salida", 44),
]


def informe_xlsx(filas: list[list], *, fecha_certificacion: _dt.date | None, firmante: str,
                 generado: _dt.datetime) -> bytes:
    """Informe de certificación (hojas «Resumen» y «Detalle»)."""
    def contar(columna: int, valor: str) -> int:
        return sum(1 for f in filas if f[columna] == valor)

    pdfs = [f for f in filas if f[2] == "PDF"]
    firmados = sum(1 for f in pdfs if f[12] == "Firmada y verificada")
    resumen = [
        ["Informe de certificación de documentos", ""],
        ["Generado el", generado.strftime("%d/%m/%Y %H:%M:%S")],
        ["Fecha de certificación", fecha_certificacion.strftime("%d/%m/%Y") if fecha_certificacion else ""],
        ["Firmado electrónicamente por", firmante or "Sin firma electrónica"],
        ["Revisado por", ", ".join(sorted({f[10] for f in pdfs if f[10]}))],
        ["", ""],
        ["Archivos en el lote", len(filas)],
        ["PDF", len(pdfs)],
        ["Aprobados", contar(7, "Aprobado")],
        ["Firmados y verificados", firmados],
        ["Excluidos (no certificados)", contar(7, "Excluido")],
        ["Rechazados (no se pudieron procesar)", contar(7, "Rechazado")],
        ["Otros archivos copiados sin cambios",
         sum(1 for f in filas if f[2] != "PDF" and f[13] == f[14])],
    ]
    detalle = [[nombre for nombre, _ in COLUMNAS_INFORME]] + filas
    return escribir_xlsx([("Resumen", resumen, [40, 60]),
                          ("Detalle", detalle, [ancho for _, ancho in COLUMNAS_INFORME])])


# --------------------------------------------------------------------------- xlsx mínimo
# Excel sin dependencias nuevas (la app se instala sin conexión): texto en línea, números,
# encabezado en negrita y fila superior inmovilizada.

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _columna(n: int) -> str:
    letras = ""
    while n:
        n, resto = divmod(n - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def _celda(ref: str, valor, negrita: bool) -> str:
    estilo = ' s="1"' if negrita else ""
    if valor is None or valor == "":
        return ""
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return f'<c r="{ref}"{estilo}><v>{valor}</v></c>'
    texto = escape(_CONTROL.sub("", str(valor)))
    return f'<c r="{ref}" t="inlineStr"{estilo}><is><t xml:space="preserve">{texto}</t></is></c>'


def _hoja(filas: list[list], anchos: list[int]) -> str:
    columnas = "".join(f'<col min="{i}" max="{i}" width="{a}" customWidth="1"/>'
                       for i, a in enumerate(anchos, 1))
    cuerpo = []
    for n, fila in enumerate(filas, 1):
        celdas = "".join(_celda(f"{_columna(j)}{n}", v, n == 1) for j, v in enumerate(fila, 1))
        cuerpo.append(f'<row r="{n}">{celdas}</row>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '</sheetView></sheetViews>'
            f'<cols>{columnas}</cols><sheetData>{"".join(cuerpo)}</sheetData></worksheet>')


def escribir_xlsx(hojas: list[tuple[str, list[list], list[int]]]) -> bytes:
    ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    tipo_hoja = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
    tipos = "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{tipo_hoja}"/>'
                    for i in range(1, len(hojas) + 1))
    partes = {
        "[Content_Types].xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            f'{tipos}</Types>',
        "_rels/.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{ns}/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{ns}">'
            '<sheets>' + "".join(f'<sheet name="{escape(nombre)}" sheetId="{i}" r:id="rId{i}"/>'
                                 for i, (nombre, _, _) in enumerate(hojas, 1)) + '</sheets></workbook>',
        "xl/_rels/workbook.xml.rels":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="{ns}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                      for i in range(1, len(hojas) + 1))
            + f'<Relationship Id="rId{len(hojas) + 1}" Type="{ns}/styles" Target="styles.xml"/>'
            '</Relationships>',
        "xl/styles.xml":
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            '</styleSheet>',
    }
    for i, (_, filas, anchos) in enumerate(hojas, 1):
        partes[f"xl/worksheets/sheet{i}.xml"] = _hoja(filas, anchos)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for nombre, contenido in partes.items():
            z.writestr(nombre, contenido.encode("utf-8"))
    return buffer.getvalue()
