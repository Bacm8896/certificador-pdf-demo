"""Lotes en ZIP: lectura segura, misma estructura de salida, archivos no PDF, informe Excel."""
import datetime as dt
import io
import zipfile

import pytest

from conftest import A4, pdf_sintetico
from certificador.nucleo import marcar_no_certificado, nombres_salida, procesar_lote, renombrar_no_certificados
from certificador.paquete import NOMBRE_INFORME, ErrorZip, armar_paquete, leer_zip, sha256
from certificador.sellos import TIPO_COMPULSA, TIPO_FIEL

PDF = pdf_sintetico([{"tam": A4}] * 2)
WORD = b"PK\x03\x04 contenido de un .docx de prueba"
FECHA = dt.date(2026, 12, 18)


def zip_de(archivos: dict[str, bytes], carpetas=()) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for c in carpetas:
            z.writestr(c, b"")
        for ruta, datos in archivos.items():
            z.writestr(ruta, datos)
    return buffer.getvalue()


class _InfoLegado(zipfile.ZipInfo):
    """Nombre guardado en la página de códigos de Windows, sin la marca UTF-8 (ZIP antiguo)."""
    codificacion = "cp850"

    def _encodeFilenameFlags(self):
        return self.filename.encode(self.codificacion), self.flag_bits & ~0x800


def zip_legado(nombre: str, datos: bytes, codificacion: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        info = _InfoLegado(nombre)
        info.codificacion = codificacion
        z.writestr(info, datos)
    return buffer.getvalue()


# --------------------------------------------------------------------------- lectura

def test_lee_carpetas_tildes_y_orden():
    datos = zip_de({"Lote/Año 2026/Señal_ÁÉÍÓÚ.pdf": PDF, "Lote/Año 2026/acta.docx": WORD,
                    "Lote/b.pdf": PDF}, carpetas=["Lote/", "Lote/Vacía/"])
    entradas = leer_zip(datos)
    assert [e.ruta for e in entradas] == ["Lote", "Lote/Vacía", "Lote/Año 2026/Señal_ÁÉÍÓÚ.pdf",
                                          "Lote/Año 2026/acta.docx", "Lote/b.pdf"]
    assert [e.es_pdf for e in entradas] == [False, False, True, False, True]
    assert entradas[3].datos == WORD and entradas[3].extension == "DOCX"


@pytest.mark.parametrize("codificacion", ["cp850", "utf-8"])
def test_nombres_sin_marca_utf8(codificacion):
    (e,) = leer_zip(zip_legado("Carpeta/Ñandú_Índice.pdf", PDF, codificacion))
    assert e.ruta == "Carpeta/Ñandú_Índice.pdf"


@pytest.mark.parametrize("ruta", ["../fuera.pdf", "a/../../fuera.pdf", "/etc/x.pdf", "C:/x.pdf"])
def test_rechaza_rutas_peligrosas(ruta):
    with pytest.raises(ErrorZip, match="ruta"):
        leer_zip(zip_de({ruta: PDF}))


def test_rechaza_zip_danado_y_omite_macosx():
    with pytest.raises(ErrorZip, match="no es un ZIP"):
        leer_zip(b"esto no es un zip")
    entradas = leer_zip(zip_de({"__MACOSX/._a.pdf": b"x", "a.pdf": PDF}))
    assert [e.ruta for e in entradas] == ["a.pdf"]


def _zip_con_datos_danados() -> bytes:
    """ZIP con el índice correcto pero el contenido comprimido dañado (descarga incompleta, etc.)."""
    datos = bytearray(zip_de({"a.pdf": PDF}))
    datos[40:60] = b"\xff" * 20
    return bytes(datos)


def test_contenido_danado_da_un_mensaje_claro():
    with pytest.raises(ErrorZip, match="dañado"):
        leer_zip(_zip_con_datos_danados())


def test_zip_interno_danado_no_detiene_el_lote():
    entradas = leer_zip(zip_de({"interno.zip": _zip_con_datos_danados(), "ok.pdf": PDF}))
    assert [e.ruta for e in entradas] == ["interno.zip", "ok.pdf"]
    assert not entradas[0].zip_abierto and "dañado" in entradas[0].nota


def test_rechaza_zip_cifrado():
    datos = bytearray(zip_de({"a.pdf": PDF}))
    datos[6] |= 0x1                          # bit «cifrado» en el encabezado local
    i = datos.find(b"PK\x01\x02")
    datos[i + 8] |= 0x1                      # y en el directorio central
    with pytest.raises(ErrorZip, match="contraseña"):
        leer_zip(bytes(datos))


def test_nombres_salida_conservan_carpeta():
    assert nombres_salida(["A/x.pdf", "B/x.pdf", "A/X.pdf"], "", carpetas=True) == [
        "A/x.pdf", "B/x.pdf", "A/X (2).pdf"]
    assert nombres_salida(["x.pdf", "x.pdf"]) == ["CERT_x.pdf", "CERT_x (2).pdf"]


# --------------------------------------------------------------------------- salida

def _lote(plantillas):
    datos = zip_de({"Lote/Año 2026/Señal ñ.pdf": PDF, "Lote/Año 2026/acta.docx": WORD,
                    "Lote/dañado.pdf": b"%PDF-1.7 roto", "Lote/excluido.pdf": PDF,
                    "Lote/cuadro.xlsx": b"excel"}, carpetas=["Lote/Vacía/"])
    entradas = leer_zip(datos)
    archivos = [(e.ruta, e.datos) for e in entradas if e.es_pdf]
    res = procesar_lote(archivos, [TIPO_FIEL, TIPO_COMPULSA, TIPO_COMPULSA], FECHA, plantillas, prefijo="",
                        carpetas=True)
    res[2] = marcar_no_certificado(res[2], archivos[2][1], "Documento incompleto")
    renombrar_no_certificados(res, carpetas=True)
    revisiones = [{"decision": "aprobado", "revisor": "Revisora Ñ", "hora": "18/12/2026 10:00:00", "sha": ""},
                  None,
                  {"decision": "excluido", "revisor": "Revisora Ñ", "hora": "18/12/2026 10:01:00", "sha": ""}]
    return entradas, res, revisiones


def test_zip_de_salida_igual_al_de_entrada(plantillas_prueba):
    entradas, res, revisiones = _lote(plantillas_prueba)
    assert [r.ok for r in res] == [True, False, False] and res[1].estado.startswith("Rechazado")
    salida = armar_paquete(entradas, res, revisiones=revisiones, fecha_certificacion=FECHA)
    with zipfile.ZipFile(io.BytesIO(salida)) as z:
        nombres = z.namelist()
        assert nombres == ["Lote/Vacía/", "Lote/Año 2026/Señal ñ.pdf", "Lote/Año 2026/acta.docx",
                           "Lote/NO_CERTIFICADO_excluido.pdf", "Lote/cuadro.xlsx", NOMBRE_INFORME]
        assert all(i.flag_bits & 0x800 for i in z.infolist() if not i.filename.isascii())  # UTF-8
        assert z.read("Lote/Año 2026/acta.docx") == WORD                 # copiado tal cual
        assert z.read("Lote/NO_CERTIFICADO_excluido.pdf") == entradas[4].datos  # excluido sin tocar
        assert z.read("Lote/Año 2026/Señal ñ.pdf") == res[0].pdf          # certificado
        informe = z.read(NOMBRE_INFORME)
    assert "dañado" not in " ".join(nombres)                              # rechazado: fuera del ZIP

    openpyxl = pytest.importorskip("openpyxl")
    libro = openpyxl.load_workbook(io.BytesIO(informe))
    assert libro.sheetnames == ["Resumen", "Detalle"]
    filas = list(libro["Detalle"].iter_rows(values_only=True))
    encabezado, datos = filas[0], {f[1]: dict(zip(filas[0], f)) for f in filas[1:]}
    assert encabezado[0] == "Carpeta" and len(filas) == 6
    certificado = datos["Señal ñ.pdf"]
    assert certificado["Carpeta"] == "Lote/Año 2026" and certificado["Decisión"] == "Aprobado"
    assert certificado["Sello"] == TIPO_FIEL and certificado["Revisado por"] == "Revisora Ñ"
    assert certificado["Páginas"] == 2 and certificado["Firma electrónica"] == "Sin firmar"
    assert certificado["SHA-256 original"] == sha256(PDF)
    assert certificado["SHA-256 entregado"] == sha256(res[0].pdf)
    assert datos["dañado.pdf"]["Decisión"] == "Rechazado"
    assert datos["excluido.pdf"]["Decisión"] == "Excluido"
    assert datos["excluido.pdf"]["Motivo"] == "Documento incompleto"
    assert datos["acta.docx"]["Resultado"] == "Copiado sin cambios"
    assert datos["acta.docx"]["SHA-256 original"] == datos["acta.docx"]["SHA-256 entregado"]
    resumen = dict(libro["Resumen"].iter_rows(values_only=True))
    assert resumen["Aprobados"] == 1 and resumen["Excluidos (no certificados)"] == 1
    assert resumen["Rechazados (no se pudieron procesar)"] == 1
    assert resumen["Otros archivos copiados sin cambios"] == 2
    assert resumen["Fecha de certificación"] == "18/12/2026"


def test_pdf_sueltos_conservan_prefijo(plantillas_prueba):
    from certificador.paquete import Entrada

    entradas = [Entrada("a.pdf", PDF), Entrada("a.pdf", PDF)]
    res = procesar_lote([(e.ruta, e.datos) for e in entradas], [TIPO_FIEL] * 2, FECHA, plantillas_prueba)
    with zipfile.ZipFile(io.BytesIO(armar_paquete(entradas, res))) as z:
        assert z.namelist() == ["CERT_a.pdf", "CERT_a (2).pdf", NOMBRE_INFORME]


def test_firma_verificada_en_el_lote(plantillas_prueba):
    pytest.importorskip("pyhanko")
    from test_firma_lote import _p12

    from certificador.firma import FIRMA_OK, cargar_certificado, firmar_resultados, verificar_firma

    cert = cargar_certificado(_p12(dias=20), "clave-secreta")
    assert 18 <= cert.dias_restantes <= 20
    entradas, res, revisiones = _lote(plantillas_prueba)
    firmados = firmar_resultados(res, cert, plantillas_prueba)
    assert len(firmados) == len(res) and firmados[0].firma_estado == FIRMA_OK
    assert firmados[1] is res[1] and firmados[2] is res[2]     # rechazado y excluido no se firman
    assert verificar_firma(firmados[0].pdf) == (True, "íntegra y válida")
    assert verificar_firma(res[0].pdf)[0] is False              # sin firma del fedatario
    pdf = firmados[0].pdf
    alterado = pdf[:20] + bytes([pdf[20] ^ 0x01]) + pdf[21:]   # un byte del original cambiado
    assert verificar_firma(alterado)[0] is False
    salida = armar_paquete(entradas, firmados, revisiones=revisiones, firmante=cert.titular)
    with zipfile.ZipFile(io.BytesIO(salida)) as z:
        assert verificar_firma(z.read("Lote/Año 2026/Señal ñ.pdf"))[0]
        openpyxl = pytest.importorskip("openpyxl")
        libro = openpyxl.load_workbook(io.BytesIO(z.read(NOMBRE_INFORME)))
    fila = [f for f in libro["Detalle"].iter_rows(values_only=True) if f[1] == "Señal ñ.pdf"][0]
    assert fila[12] == FIRMA_OK


# --------------------------------------------------------------------------- ZIP dentro de ZIP

def test_zip_interno_se_abre_y_se_arma_de_nuevo(plantillas_prueba):
    nieto = zip_de({"último.pdf": PDF})
    interno = zip_de({"Anexos/ñandú.pdf": PDF, "Anexos/nota.docx": WORD, "otro.zip": nieto},
                     carpetas=["Anexos/"])
    sin_pdf = zip_de({"solo.docx": WORD})
    datos = zip_de({"Lote/principal.pdf": PDF, "Lote/anexos.zip": interno, "Lote/fotos.zip": sin_pdf,
                    "Lote/roto.zip": b"PK\x03\x04 no es un zip"})
    entradas = leer_zip(datos)
    assert [e.ruta for e in entradas if e.es_pdf] == [
        "Lote/principal.pdf", "Lote/anexos.zip/Anexos/ñandú.pdf", "Lote/anexos.zip/otro.zip/último.pdf"]
    abiertos = {e.ruta for e in entradas if e.zip_abierto}
    assert abiertos == {"Lote/anexos.zip", "Lote/anexos.zip/otro.zip"}
    notas = {e.ruta: e.nota for e in entradas if e.nota}
    assert "sin PDF" in notas["Lote/fotos.zip"] and "no se pudo abrir" in notas["Lote/roto.zip"]

    archivos = [(e.ruta, e.datos) for e in entradas if e.es_pdf]
    res = procesar_lote(archivos, [TIPO_FIEL, TIPO_COMPULSA, TIPO_FIEL], FECHA, plantillas_prueba,
                        prefijo="", carpetas=True)
    assert all(r.ok for r in res)
    res[2] = marcar_no_certificado(res[2], archivos[2][1], "Ilegible")
    renombrar_no_certificados(res, carpetas=True)
    salida = armar_paquete(entradas, res, fecha_certificacion=FECHA)

    with zipfile.ZipFile(io.BytesIO(salida)) as z:
        assert z.namelist() == ["Lote/principal.pdf", "Lote/anexos.zip", "Lote/fotos.zip", "Lote/roto.zip",
                                NOMBRE_INFORME]
        assert z.read("Lote/principal.pdf") == res[0].pdf
        assert z.read("Lote/fotos.zip") == sin_pdf                    # sin PDF: tal cual
        assert z.read("Lote/roto.zip") == b"PK\x03\x04 no es un zip"  # dañado: tal cual
        nuevo_interno = z.read("Lote/anexos.zip")
        informe = z.read(NOMBRE_INFORME)
    with zipfile.ZipFile(io.BytesIO(nuevo_interno)) as z:
        assert z.namelist() == ["Anexos/", "Anexos/ñandú.pdf", "Anexos/nota.docx", "otro.zip"]
        assert z.read("Anexos/ñandú.pdf") == res[1].pdf
        assert z.read("Anexos/nota.docx") == WORD
        with zipfile.ZipFile(io.BytesIO(z.read("otro.zip"))) as z2:
            assert z2.namelist() == ["NO_CERTIFICADO_último.pdf"]
            assert z2.read("NO_CERTIFICADO_último.pdf") == PDF

    openpyxl = pytest.importorskip("openpyxl")
    filas = list(openpyxl.load_workbook(io.BytesIO(informe))["Detalle"].iter_rows(values_only=True))
    datos_inf = {f[1]: dict(zip(filas[0], f)) for f in filas[1:]}
    assert datos_inf["ñandú.pdf"]["Carpeta"] == "Lote/anexos.zip/Anexos"
    assert datos_inf["ñandú.pdf"]["Archivo de salida"] == "Lote/anexos.zip/Anexos/ñandú.pdf"
    assert datos_inf["anexos.zip"]["SHA-256 entregado"] == sha256(nuevo_interno)
    assert "se abrió" in datos_inf["anexos.zip"]["Resultado"]
    assert "no se pudo abrir" in datos_inf["roto.zip"]["Resultado"]
    assert datos_inf["último.pdf"]["Decisión"] == "Excluido"


def test_zip_interno_peligroso_o_demasiado_profundo_se_copia_tal_cual():
    malo = zip_de({"../fuera.pdf": PDF})
    profundo = zip_de({"a.pdf": PDF})
    for _ in range(4):
        profundo = zip_de({"capa.zip": profundo})
    entradas = leer_zip(zip_de({"malo.zip": malo, "hondo.zip": profundo, "ok.pdf": PDF}))
    notas = {e.ruta: e.nota for e in entradas if e.nota}
    assert "no permitida" in notas["malo.zip"]
    assert any("niveles" in n for n in notas.values())
    assert not any(e.ruta.endswith("a.pdf") for e in entradas)
    assert [e.ruta for e in entradas if e.es_pdf] == ["ok.pdf"]
