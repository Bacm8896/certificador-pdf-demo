"""Firma electrónica PAdES de los PDF certificados con el archivo .p12 del fedatario.

Todo ocurre en memoria: el .p12 y su clave nunca se escriben a disco ni se guardan entre
sesiones. La firma se agrega como actualización incremental (no altera el sello ni las firmas
previas del documento) y su apariencia visible cae en el espacio de firma del sello.
"""
from __future__ import annotations

import datetime as _dt
import io
from dataclasses import dataclass

import fitz

from .sellos import Plantilla

MM = 72 / 25.4
CAMPO_FIRMA = "Firma_Fedatario"
ZONA_ECUADOR = _dt.timezone(_dt.timedelta(hours=-5))


class ErrorFirma(Exception):
    """Problema con el certificado o al firmar (mensaje apto para el usuario)."""


@dataclass(frozen=True)
class Certificado:
    titular: str
    emisor: str
    vence: _dt.datetime
    firmante: object  # pyhanko.sign.signers.SimpleSigner

    @property
    def vigente(self) -> bool:
        return self.vence > _dt.datetime.now(_dt.timezone.utc)

    @property
    def dias_restantes(self) -> int:
        """Días completos que faltan para que venza (negativo si ya venció)."""
        return (self.vence - _dt.datetime.now(_dt.timezone.utc)).days


DIAS_AVISO_VENCIMIENTO = 30


def _nombre(nombre) -> str:
    """CN del sujeto/emisor (o el nombre completo si no tiene CN)."""
    try:
        return nombre.native.get("common_name") or nombre.human_friendly
    except Exception:  # noqa: BLE001
        return str(nombre)


def cargar_certificado(p12: bytes, clave: str) -> Certificado:
    """Abre el .p12 en memoria. Lanza ErrorFirma con un mensaje claro si falla."""
    from pyhanko.sign import signers

    if not p12:
        raise ErrorFirma("El archivo de firma está vacío.")
    try:
        firmante = signers.SimpleSigner.load_pkcs12_data(
            p12, other_certs=None, passphrase=clave.encode("utf-8"))
    except Exception:  # noqa: BLE001
        firmante = None
    if firmante is None or getattr(firmante, "signing_cert", None) is None:
        raise ErrorFirma("No se pudo abrir el archivo de firma: la clave es incorrecta o el "
                         "archivo no es un certificado .p12/.pfx válido.")
    cert = firmante.signing_cert
    vence = cert["tbs_certificate"]["validity"]["not_after"].native
    return Certificado(titular=_nombre(cert.subject), emisor=_nombre(cert.issuer),
                       vence=vence, firmante=firmante)


def rect_firma_visible(colocacion, plantilla: Plantilla) -> fitz.Rect:
    """Rectángulo (puntos, coordenadas visibles de la página) del espacio de firma del sello."""
    c = plantilla.caja_firma
    x, y = colocacion.x_mm * MM, colocacion.y_mm * MM
    w, h = colocacion.ancho_mm * MM, colocacion.alto_mm * MM
    return fitz.Rect(x + c.x0 * w, y + c.y0 * h, x + c.x1 * w, y + c.y1 * h)


def _caja_pdf(pdf: bytes, indice: int, visible: fitz.Rect) -> tuple[tuple[float, float, float, float], int]:
    """Convierte el rectángulo visible al espacio de usuario PDF (origen abajo a la izquierda,
    sin rotación). Devuelve (caja, rotación de la página)."""
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        pagina = doc[indice]
        r = (visible * pagina.derotation_matrix) * ~pagina.transformation_matrix
        return (r.x0, r.y0, r.x1, r.y1), pagina.rotation


def _nombre_campo(pdf: bytes) -> str:
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        usados = {w.field_name for p in doc for w in (p.widgets() or [])}
    if CAMPO_FIRMA not in usados:
        return CAMPO_FIRMA
    n = 2
    while f"{CAMPO_FIRMA}_{n}" in usados:
        n += 1
    return f"{CAMPO_FIRMA}_{n}"


def firmar_pdf(pdf: bytes, cert: Certificado, colocacion, plantilla: Plantilla,
               razon: str = "Certificación de documento (fedatario)",
               ahora: _dt.datetime | None = None) -> tuple[bytes, list[str]]:
    """Firma el PDF certificado. Devuelve (pdf firmado, avisos)."""
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    from pyhanko.stamp import QRStampStyle, TextStampStyle

    avisos: list[str] = []
    ahora = (ahora or _dt.datetime.now(ZONA_ECUADOR)).astimezone(ZONA_ECUADOR)
    caja, rotacion = _caja_pdf(pdf, colocacion.pagina, rect_firma_visible(colocacion, plantilla))
    campo = _nombre_campo(pdf)
    if rotacion:
        # La apariencia de pyHanko no gira con la página: firma válida pero sin dibujo.
        caja = None
        avisos.append("La foja del sello está girada: la firma se agregó sin imagen visible "
                      "(sigue siendo válida; se ve en el panel de firmas del lector PDF).")
    fecha_txt = ahora.strftime("%Y-%m-%d %H:%M:%S")
    titular = cert.titular.replace("%", "%%")  # el texto de pyHanko usa formato con %
    texto = f"Firmado electrónicamente por:\n{titular}\nFecha: {fecha_txt}"
    contenido_qr = f"FIRMADO POR: {cert.titular}\nRAZON: {razon}\nFECHA: {ahora.isoformat()}"
    if caja is not None:
        ancho, alto = caja[2] - caja[0], caja[3] - caja[1]
        estilo = (QRStampStyle(stamp_text=texto, border_width=0, background=None)
                  if ancho >= 2.4 * alto else TextStampStyle(stamp_text=texto, border_width=0,
                                                              background=None))
    else:
        estilo = None
    try:
        escritor = IncrementalPdfFileWriter(io.BytesIO(pdf), strict=False)
        meta = signers.PdfSignatureMetadata(field_name=campo, reason=razon, name=cert.titular)
        pdf_signer = signers.PdfSigner(
            meta, signer=cert.firmante, stamp_style=estilo,
            new_field_spec=fields.SigFieldSpec(campo, on_page=colocacion.pagina,
                                               box=caja if caja is not None else None))
        salida = io.BytesIO()
        pdf_signer.sign_pdf(escritor, output=salida,
                            appearance_text_params={"url": contenido_qr} if isinstance(estilo, QRStampStyle) else None)
    except Exception as e:  # noqa: BLE001
        raise ErrorFirma(f"No se pudo firmar: {e}") from e
    return salida.getvalue(), avisos


NOMBRE_ZIP_FIRMADO = "Documentos_Certificados_Firmados.zip"


def verificar_firma(pdf: bytes) -> tuple[bool, str]:
    """Verifica la última firma del fedatario agregada por la app: que el documento no cambió
    después de firmar, que la firma es criptográficamente válida y que cubre todo el archivo.
    No juzga la cadena de confianza (sin conexión no se consulta OCSP/CRL) ni toca las firmas
    previas del documento (p. ej., FirmaEC). Devuelve (correcta, detalle)."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.sign.validation.status import SignatureCoverageLevel
    from pyhanko_certvalidator import ValidationContext

    try:
        lector = PdfFileReader(io.BytesIO(pdf), strict=False)
        propias = [s for s in lector.embedded_signatures if (s.field_name or "").startswith(CAMPO_FIRMA)]
        if not propias:
            return False, "no se encontró la firma del fedatario"
        firma = max(propias, key=lambda s: s.signed_revision)
        contexto = ValidationContext(trust_roots=[firma.signer_cert], allow_fetching=False)
        estado = validate_pdf_signature(firma, contexto)
    except Exception as e:  # noqa: BLE001
        return False, f"no se pudo verificar ({type(e).__name__})"
    if not estado.intact:
        return False, "el documento cambió después de firmar"
    if not estado.valid:
        return False, "la firma no es válida"
    if estado.coverage != SignatureCoverageLevel.ENTIRE_FILE:
        return False, "la firma no cubre todo el documento"
    return True, "íntegra y válida"


FIRMA_OK = "Firmada y verificada"


def firmar_resultados(resultados, cert: Certificado, plantillas: dict[str, Plantilla]):
    """Firma y verifica cada resultado correcto. Devuelve una lista paralela a `resultados`
    (copias; los originales no se tocan). Un documento que no se pudo firmar o cuya firma no
    pasó la verificación queda sin PDF (fuera del ZIP) con el motivo en `estado` y
    `firma_estado`; los demás llevan `firma_estado = FIRMA_OK`. Uno que falla no detiene el lote."""
    from dataclasses import replace

    if not cert.vigente:
        raise ErrorFirma(f"El certificado de {cert.titular} venció el {cert.vence:%d/%m/%Y}.")
    salida = []
    for r in resultados:
        if not r.ok:
            salida.append(r)
            continue
        try:
            pdf, avisos = firmar_pdf(r.pdf, cert, r.colocacion, plantillas[r.tipo])
            correcta, detalle = verificar_firma(pdf)
            if not correcta:
                raise ErrorFirma(f"La firma no pasó la verificación: {detalle}.")
        except ErrorFirma as e:
            mensaje = str(e)
        except Exception as e:  # noqa: BLE001 - nunca abortar el lote
            mensaje = f"No se pudo firmar: {type(e).__name__}: {e}"
        else:
            salida.append(replace(r, pdf=pdf, avisos=list(r.avisos) + avisos, firma_estado=FIRMA_OK))
            continue
        salida.append(replace(r, pdf=None, nombre_salida=None, estado=f"Error al firmar: {mensaje}",
                              firma_estado=f"Error: {mensaje}"))
    return salida


def firmar_lote(resultados, cert: Certificado, plantillas: dict[str, Plantilla]):
    """Firma todos los resultados correctos. Devuelve (resultados firmados, errores), donde los
    resultados firmados son copias (los originales no se tocan) y errores es una lista de
    (nombre, mensaje) de los que no se pudieron firmar (quedan fuera del lote firmado)."""
    lista = firmar_resultados(resultados, cert, plantillas)
    firmados = [b for a, b in zip(resultados, lista) if a.ok and b.ok]
    errores = [(b.nombre, b.firma_estado.removeprefix("Error: "))
               for a, b in zip(resultados, lista) if a.ok and not b.ok]
    return firmados, errores
