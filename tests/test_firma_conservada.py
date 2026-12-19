"""La certificación no debe invalidar firmas electrónicas previas del documento.

Se firma un PDF de verdad (PAdES, certificado autofirmado generado en memoria) con pyHanko,
se certifica con la app y se valida que la firma siga intacta.
"""
import datetime as dt
import io
import logging

import fitz
import pytest

from conftest import A4, pdf_sintetico
from certificador.nucleo import Opciones, procesar_lote
from certificador.sellos import TIPO_COMPULSA, TIPO_FIEL

pytest.importorskip("pyhanko")
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.hazmat.primitives.serialization import pkcs12  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter  # noqa: E402
from pyhanko.pdf_utils.reader import PdfFileReader  # noqa: E402
from pyhanko.sign import fields, signers  # noqa: E402
from pyhanko.sign.validation import validate_pdf_signature  # noqa: E402

logging.getLogger("pyhanko").setLevel(logging.CRITICAL)  # sin raíces de confianza: solo ruido


@pytest.fixture(scope="module")
def firmante():
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "FUNCIONARIO DE PRUEBA"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "INSTITUCION EJEMPLO"),
    ])
    ahora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre)
            .public_key(clave.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ahora - dt.timedelta(days=1)).not_valid_after(ahora + dt.timedelta(days=30))
            .sign(clave, hashes.SHA256()))
    p12 = pkcs12.serialize_key_and_certificates(
        b"prueba", clave, cert, None, serialization.BestAvailableEncryption(b"clave"))
    return signers.SimpleSigner.load_pkcs12_data(p12, other_certs=None, passphrase=b"clave")


def firmar(pdf: bytes, firmante, caja=(420, 40, 570, 100)) -> bytes:
    escritor = IncrementalPdfFileWriter(io.BytesIO(pdf))
    salida = signers.sign_pdf(
        escritor, signers.PdfSignatureMetadata(field_name="FirmaEC"), signer=firmante,
        new_field_spec=fields.SigFieldSpec("FirmaEC", box=caja))
    return salida.getvalue()


def estado_firma(pdf: bytes):
    firma = PdfFileReader(io.BytesIO(pdf)).embedded_signatures[0]
    return validate_pdf_signature(firma)


@pytest.mark.parametrize("ajuste", [
    None,
    {"hoja_en_blanco": True},
], ids=["mismo-documento", "con-hoja-agregada"])
def test_firma_previa_sigue_valida(plantillas, fecha, firmante, ajuste):
    firmado = firmar(pdf_sintetico([{"tam": A4}] * 2), firmante)
    st = estado_firma(firmado)
    assert st.intact and st.valid  # punto de partida

    opc = Opciones(**ajuste) if ajuste else None
    r = procesar_lote([("firmado.pdf", firmado)], [TIPO_FIEL], fecha, plantillas, opc)[0]
    assert r.ok and r.firma_previa and r.firmas_conservadas, r.estado
    assert r.pdf.startswith(firmado)  # el original queda intacto byte a byte
    st = estado_firma(r.pdf)
    assert st.intact and st.valid
    with fitz.open(stream=r.pdf, filetype="pdf") as d:  # y el sello está
        assert "noviembre" in d[-1].get_text()


def test_quitar_ultima_foja_en_firmado(plantillas, fecha, firmante):
    from test_certificacion import _reverso_escaneado
    doc = fitz.open(stream=pdf_sintetico([{"tam": A4}] * 2), filetype="pdf")
    _reverso_escaneado(doc)
    firmado = firmar(doc.tobytes(), firmante)
    r = procesar_lote([("x.pdf", firmado)], [TIPO_COMPULSA], fecha, plantillas,
                      ajustes=[{"quitar_ultima_en_blanco": True}])[0]
    assert r.ok and r.ultima_quitada and r.paginas == 2 and r.firmas_conservadas
    assert estado_firma(r.pdf).intact


def test_sin_firma_se_guarda_normal(plantillas, fecha):
    r = procesar_lote([("x.pdf", pdf_sintetico([{"tam": A4}]))], [TIPO_FIEL], fecha, plantillas)[0]
    assert r.ok and not r.firma_previa and not r.firmas_conservadas


def test_certificado_institucion_sugiere_fiel_copia(firmante):
    from certificador.nucleo import analizar_pdf
    a = analizar_pdf("x.pdf", firmar(pdf_sintetico([{"tam": A4}], encabezado="Ciudadano"), firmante))
    assert a.firma_previa and a.tipo_sugerido == TIPO_FIEL
