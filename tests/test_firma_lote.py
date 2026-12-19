"""Firma electrónica en lote con un .p12 (certificado de prueba generado en memoria)."""
import datetime as dt
import io
import logging
import sys

import fitz
import pytest

from conftest import A4, pdf_sintetico
from certificador.nucleo import crear_zip, procesar_lote
from certificador.sellos import TIPO_COMPULSA, TIPO_FIEL

pytest.importorskip("pyhanko")
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.hazmat.primitives.serialization import pkcs12  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from pyhanko.pdf_utils.reader import PdfFileReader  # noqa: E402
from pyhanko.sign.validation import validate_pdf_signature  # noqa: E402

from certificador.firma import (  # noqa: E402
    ErrorFirma, cargar_certificado, firmar_lote, firmar_pdf, rect_firma_visible,
)

logging.getLogger("pyhanko").setLevel(logging.CRITICAL)
TITULAR = "JOSÉ ANDRÉS PÉREZ NÚÑEZ"


def _p12(dias=300, clave=b"clave-secreta"):
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, TITULAR)])
    ahora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre)
            .public_key(k.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ahora - dt.timedelta(days=400))
            .not_valid_after(ahora + dt.timedelta(days=dias)).sign(k, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(
        b"firma", k, cert, None, serialization.BestAvailableEncryption(clave))


@pytest.fixture(scope="module")
def cert():
    return cargar_certificado(_p12(), "clave-secreta")


def firmas(pdf):
    return [validate_pdf_signature(s) for s in PdfFileReader(io.BytesIO(pdf)).embedded_signatures]


def test_carga_del_certificado(cert):
    assert cert.titular == TITULAR and cert.vigente
    with pytest.raises(ErrorFirma, match="clave es incorrecta"):
        cargar_certificado(_p12(), "otra")
    with pytest.raises(ErrorFirma):
        cargar_certificado(b"no es un p12", "x")
    with pytest.raises(ErrorFirma, match="vacío"):
        cargar_certificado(b"", "x")


def test_firma_en_el_espacio_del_sello(plantillas, fecha, cert):
    r = procesar_lote([("a.pdf", pdf_sintetico([{"tam": A4}] * 2))], [TIPO_FIEL], fecha, plantillas)[0]
    pdf, avisos = firmar_pdf(r.pdf, cert, r.colocacion, plantillas[TIPO_FIEL])
    assert avisos == [] and pdf.startswith(r.pdf)  # incremental: el sello no se toca
    (estado,) = firmas(pdf)
    assert estado.intact and estado.bottom_line is not None
    with fitz.open(stream=pdf, filetype="pdf") as d:
        pg = d[r.colocacion.pagina]
        (w,) = [w for w in pg.widgets() if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE]
        esperado = rect_firma_visible(r.colocacion, plantillas[TIPO_FIEL])
        assert all(abs(a - b) < 0.5 for a, b in zip(w.rect, esperado))


def test_lote_con_rotada_cropbox_y_firma_previa(plantillas, fecha, cert):
    from test_firma_conservada import firmar
    otro = cargar_certificado(_p12(clave=b"x"), "x").firmante
    previo = firmar(pdf_sintetico([{"tam": A4}]), otro, caja=(60, 700, 200, 760))
    archivos = [("rot.pdf", pdf_sintetico([{"tam": A4, "rot": 90}])),
                ("crop.pdf", pdf_sintetico([{"tam": A4, "cropbox": (20, 30, 575, 812)}])),
                ("previo.pdf", previo)]
    res = procesar_lote(archivos, [TIPO_FIEL, TIPO_COMPULSA, TIPO_COMPULSA], fecha, plantillas)
    firmados, errores = firmar_lote(res, cert, plantillas)
    assert errores == [] and len(firmados) == 3
    assert all(a.pdf != b.pdf for a, b in zip(res, firmados))  # los originales no se modifican
    rot, crop, prev = firmados
    assert any("girada" in a for a in rot.avisos)
    assert all(e.intact for e in firmas(rot.pdf) + firmas(crop.pdf))
    estados = firmas(prev.pdf)
    assert len(estados) == 2 and all(e.intact for e in estados)  # la firma previa sigue válida
    with fitz.open(stream=crop.pdf, filetype="pdf") as d:
        pg = d[-1]
        (w,) = [w for w in pg.widgets() if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE]
        esperado = rect_firma_visible(crop.colocacion, plantillas[TIPO_COMPULSA])
        assert all(abs(a - b) < 0.5 for a, b in zip(w.rect, esperado))
    import zipfile
    with zipfile.ZipFile(io.BytesIO(crear_zip(firmados))) as z:
        assert len(z.namelist()) == 3


def test_certificado_vencido_no_firma(plantillas, fecha):
    vencido = cargar_certificado(_p12(dias=-1), "clave-secreta")
    assert not vencido.vigente
    res = procesar_lote([("a.pdf", pdf_sintetico([{"tam": A4}]))], [TIPO_FIEL], fecha, plantillas)
    with pytest.raises(ErrorFirma, match="venció"):
        firmar_lote(res, vencido, plantillas)


_RED = {"on": False, "eventos": []}
_LOCAL = ("127.0.0.1", "::1")


def _hook(evento, args):
    """Registra conexiones fuera del equipo, resoluciones DNS y escrituras a disco. El socket
    local 127.0.0.1 que asyncio crea en Windows para despertar su bucle no sale del equipo."""
    if not _RED["on"]:
        return
    if evento in ("socket.connect", "socket.sendto", "socket.bind"):
        direccion = args[1]
        if not (isinstance(direccion, tuple) and direccion[0] in _LOCAL):
            _RED["eventos"].append((evento, str(direccion)))
    elif evento in ("socket.getaddrinfo", "socket.gethostbyname"):
        _RED["eventos"].append((evento, str(args[0])))
    elif evento == "open" and len(args) > 1 and isinstance(args[1], str) and any(c in args[1] for c in "wax+"):
        _RED["eventos"].append((evento, str(args[0])))


sys.addaudithook(_hook)


def test_firma_sin_red_ni_disco(plantillas, fecha, cert):
    res = procesar_lote([("a.pdf", pdf_sintetico([{"tam": A4}] * 2))], [TIPO_FIEL], fecha, plantillas)
    _RED["on"] = True
    try:
        firmados, _ = firmar_lote(res, cert, plantillas)
        crear_zip(firmados)
    finally:
        _RED["on"] = False
    assert _RED["eventos"] == [], _RED["eventos"]
