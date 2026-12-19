import io
import zipfile

import fitz
import pytest

from conftest import A4, CARTA, OFICIO, lineas_visibles, pdf_sintetico
from certificador.nucleo import (
    NOMBRE_ZIP, Opciones, analizar_pdf, certificar_pdf, crear_zip, nombres_salida,
    procesar_lote, renderizar_png,
)
from certificador.sellos import TIPO_COMPULSA, TIPO_FIEL

try:
    import pikepdf
except ImportError:  # pragma: no cover
    pikepdf = None


def chequear_pdf(pdf: bytes):
    """Equivalente a `qpdf --check` (pikepdf enlaza libqpdf)."""
    if pikepdf is None:
        pytest.skip("pikepdf no instalado")
    with pikepdf.open(io.BytesIO(pdf)) as p:
        problemas = p.check_pdf_syntax()
    assert problemas == [], problemas


def sello_en_pagina(pdf, indice=-1):
    lineas, pagina = lineas_visibles(pdf, indice)
    fecha = [x for x in lineas if "noviembre" in x[0]]
    fojas = [x for x in lineas if "útil" in x[0]]
    assert fecha and fojas, [x[0] for x in lineas]
    return fecha[0], fojas[0], pagina


# ---------------------------------------------------------------- multipágina, rotación, tamaños

PAGINAS_PREVIAS = [{"tam": A4}, {"tam": CARTA, "rot": 90}, {"tam": OFICIO, "rot": 180}]


@pytest.mark.parametrize("ultima", [
    {"tam": A4},
    {"tam": CARTA, "rot": 90},
    {"tam": OFICIO, "rot": 180},
    {"tam": A4, "rot": 270},
    {"tam": (700, 900), "cropbox": (50, 60, 662, 852)},            # cropbox ≠ mediabox
    {"tam": (700, 900), "cropbox": (40, 30, 652, 822), "rot": 90},  # ambos
], ids=["A4", "carta-90", "oficio-180", "A4-270", "cropbox", "cropbox-90"])
@pytest.mark.parametrize("tipo", [TIPO_FIEL, TIPO_COMPULSA])
def test_multipagina_rotada(plantillas, fecha, ultima, tipo):
    datos = pdf_sintetico(PAGINAS_PREVIAS + [ultima])
    pdf, ubicacion, avisos, n = certificar_pdf(datos, tipo, fecha, plantillas[tipo])
    assert n == 4 and avisos == []
    assert "inferior derecha" in ubicacion
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert doc.page_count == 4
        assert doc[-1].rotation == ultima.get("rot", 0)
    (t_fecha, r_fecha, d_fecha), (t_fojas, r_fojas, _), pagina = sello_en_pagina(pdf)
    assert "19" in t_fecha or any("19" in x[0] for x in lineas_visibles(pdf)[0])
    assert "04 (cuatro) fojas útiles" in t_fojas
    # texto derecho en la vista (dirección horizontal hacia la derecha)
    assert d_fecha.x > 0.99 and abs(d_fecha.y) < 0.01
    # dentro de la página visible y en el cuadrante inferior derecho
    assert pagina.contains(r_fecha) and pagina.contains(r_fojas)
    assert r_fecha.x0 > pagina.width * 0.4 and r_fecha.y0 > pagina.height * 0.5
    # el sello se ve al renderizar (tinta azul en la esquina)
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        pix = doc[-1].get_pixmap(dpi=36, clip=None)
    azules = 0
    for y in range(pix.height // 2, pix.height):
        for x in range(pix.width // 2, pix.width):
            r, g, b = pix.pixel(x, y)[:3]
            azules += b > r + 25 and b < 140
    assert azules > 50
    chequear_pdf(pdf)


# ---------------------------------------------------------------- ubicación

def _pdf_con(dibujar, tam=A4):
    doc = fitz.open()
    pg = doc.new_page(width=tam[0], height=tam[1])
    pg.insert_text((60, 60), "Encabezado", fontsize=12)
    dibujar(pg)
    datos = doc.tobytes()
    doc.close()
    return datos


def rect_sello(pdf, indice=-1):
    """Rectángulo visible de la imagen del sello (la más grande de la página)."""
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        pg = doc[indice]
        cajas = [fitz.Rect(i["bbox"]) * pg.rotation_matrix for i in pg.get_image_info()]
    return max(cajas, key=lambda r: abs(r))


def test_evita_texto_en_esquina(plantillas, fecha):
    texto = fitz.Rect(440, 785, 560, 805)
    datos = _pdf_con(lambda pg: pg.insert_text((450, 800), "Texto al pie derecho", fontsize=10))
    pdf, ubicacion, avisos, _ = certificar_pdf(datos, TIPO_FIEL, fecha, plantillas[TIPO_FIEL])
    assert "Pág. 1" in ubicacion and "agregada" not in ubicacion and not avisos
    assert not rect_sello(pdf).intersects(texto)
    chequear_pdf(pdf)


def test_sube_sobre_pie_de_pagina(plantillas, fecha):
    """Esquinas inferiores ocupadas por un pie de página y superiores por el cuerpo:
    el sello debe subir y quedar sobre el pie, sin agregar hoja."""
    def dibujar(pg):
        for y in range(100, 330, 14):
            pg.insert_text((60, y), "Cuerpo del oficio " * 7, fontsize=10)
        pg.draw_line((50, 790), (550, 790), color=(0, 0, 0), width=2)
        pg.insert_text((50, 805), "Av. Ejemplo y Calle Ficticia", fontsize=7)
        pg.insert_text((480, 805), "www.ejemplo.test", fontsize=7)
    pdf, ubicacion, avisos, n = certificar_pdf(_pdf_con(dibujar), TIPO_FIEL, fecha, plantillas[TIPO_FIEL])
    assert "Pág. 1, derecha, a" in ubicacion and "mm del borde inferior" in ubicacion and not avisos
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert doc.page_count == 1
    r = rect_sello(pdf)
    assert 330 < r.y0 and r.y1 < 790 and r.x1 > 400  # entre el cuerpo y el pie, a la derecha
    chequear_pdf(pdf)


def test_pagina_llena_agrega_hoja(plantillas, fecha):
    def llenar(pg):
        y = 30
        while y < pg.rect.height - 10:
            pg.insert_text((20, y), "Lorem ipsum dolor sit amet " * 6, fontsize=9)
            y += 12
    datos = _pdf_con(llenar)
    pdf, ubicacion, avisos, n = certificar_pdf(datos, TIPO_COMPULSA, fecha, plantillas[TIPO_COMPULSA])
    assert n == 1
    assert "hoja en blanco agregada" in ubicacion and avisos
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert doc.page_count == 2
        assert abs(doc[-1].rect.width - 595.28) < 1 and abs(doc[-1].rect.height - 841.89) < 1
    _, (t_fojas, _, _), _ = sello_en_pagina(pdf)
    assert "01 (una) foja útil" in t_fojas  # fojas = páginas del documento original
    chequear_pdf(pdf)


def _pdf_escaneado(tinta_completa: bool):
    """Página con imagen de página completa (escaneo)."""
    ancho, alto = 120, 170
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, ancho, alto), 0)
    pix.set_rect(pix.irect, (255,))
    if tinta_completa:
        for y in range(0, alto, 3):
            pix.set_rect(fitz.IRect(0, y, ancho, y + 1), (0,))
    else:
        pix.set_rect(fitz.IRect(10, 10, 110, 40), (0,))  # solo arriba
    doc = fitz.open()
    pg = doc.new_page(width=A4[0], height=A4[1])
    pg.insert_image(pg.rect, pixmap=pix)
    datos = doc.tobytes()
    doc.close()
    return datos


def test_escaneo_con_esquina_libre(plantillas, fecha):
    pdf, ubicacion, avisos, _ = certificar_pdf(_pdf_escaneado(False), TIPO_COMPULSA, fecha,
                                               plantillas[TIPO_COMPULSA])
    assert "inferior derecha" in ubicacion and "agregada" not in ubicacion


def test_escaneo_lleno_agrega_hoja(plantillas, fecha):
    pdf, ubicacion, avisos, _ = certificar_pdf(_pdf_escaneado(True), TIPO_COMPULSA, fecha,
                                               plantillas[TIPO_COMPULSA])
    assert "agregada" in ubicacion and avisos


def test_esquina_forzada_y_hoja_en_blanco(plantillas, fecha):
    datos = pdf_sintetico([{"tam": CARTA}])
    pdf, ubicacion, _, _ = certificar_pdf(datos, TIPO_FIEL, fecha, plantillas[TIPO_FIEL],
                                          Opciones(esquina="sup_izq"))
    assert "superior izquierda (forzada)" in ubicacion
    (_, r, _), _, pagina = sello_en_pagina(pdf)
    assert r.x1 < pagina.width * 0.6 and r.y1 < pagina.height * 0.6  # cuadrante sup. izq.
    pdf, ubicacion, _, _ = certificar_pdf(datos, TIPO_FIEL, fecha, plantillas[TIPO_FIEL],
                                          Opciones(hoja_en_blanco=True, ancho_mm=70, margen_x_mm=20))
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert doc.page_count == 2
    assert "Pág. 2" in ubicacion
    chequear_pdf(pdf)


# ---------------------------------------------------------------- firma previa

def _pdf_firmado(org="INSTITUCION EJEMPLO", encabezado="Ciudadano"):
    doc = fitz.open()
    pg = doc.new_page(width=A4[0], height=A4[1])
    pg.insert_text((60, 60), encabezado, fontsize=12)
    w = fitz.Widget()
    w.field_type = fitz.PDF_WIDGET_TYPE_SIGNATURE
    w.field_name = "FirmaEC"
    w.rect = fitz.Rect(420, 720, 570, 800)  # esquina inferior derecha
    pg.add_widget(w)
    # /V simulado con un "certificado" que contiene la organización
    contenido = (b"\x30\x82\x01\x00" + b"O=" + org.encode() + b"\x00" * 16).hex().upper()
    sig = doc.get_new_xref()
    doc.update_object(sig, f"<</Type/Sig/Filter/Adobe.PPKLite/SubFilter/adbe.pkcs7.detached"
                           f"/ByteRange[0 0 0 0]/Contents<{contenido}>>>")
    wid = next(pg.widgets())
    doc.xref_set_key(wid.xref, "V", f"{sig} 0 R")
    datos = doc.tobytes()
    doc.close()
    return datos


def test_firma_previa_no_bloquea(plantillas, fecha):
    datos = _pdf_firmado()
    a = analizar_pdf("firmado.pdf", datos)
    assert a.valido and a.firma_previa
    res = procesar_lote([("firmado.pdf", datos)], [TIPO_FIEL], fecha, plantillas)
    assert res[0].ok and res[0].firma_previa and res[0].estado == "Certificado"
    # el sello no cae sobre el widget de firma (inferior derecha ocupada)
    assert not rect_sello(res[0].pdf).intersects(fitz.Rect(420, 720, 570, 800))
    assert "agregada" not in res[0].ubicacion
    chequear_pdf(res[0].pdf)


# ---------------------------------------------------------------- sugerencia de tipo

def test_sugerencia_encabezado_institucion():
    datos = pdf_sintetico([{"tam": A4}], encabezado="INSTITUCIÓN EJEMPLO")
    a = analizar_pdf("x.pdf", datos)
    assert a.tipo_sugerido == TIPO_FIEL and "encabezado" in a.motivo_sugerencia
    a = analizar_pdf("x.pdf", pdf_sintetico([{"tam": A4}], encabezado="Memorando Nro. IEJ-ADM-2026-0001-M"))
    assert a.tipo_sugerido == TIPO_FIEL


def test_sugerencia_sin_institucion():
    a = analizar_pdf("x.pdf", pdf_sintetico([{"tam": A4}], encabezado="Comercial Andina S.A."))
    assert a.tipo_sugerido == TIPO_COMPULSA and not a.firma_previa


def test_sugerencia_por_certificado_de_firma():
    a = analizar_pdf("x.pdf", _pdf_firmado())
    assert a.tipo_sugerido == TIPO_FIEL and "certificado" in a.motivo_sugerencia
    a = analizar_pdf("x.pdf", _pdf_firmado(org="BANCO EJEMPLO"))
    assert a.tipo_sugerido == TIPO_COMPULSA and a.firma_previa


# ---------------------------------------------------------------- rechazos y lote

PDF_CERO_PAGINAS = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
                    b"trailer<</Root 1 0 R>>\n%%EOF\n")


def _pdf_cifrado():
    doc = fitz.open()
    doc.new_page()
    datos = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    doc.close()
    return datos


def test_lote_con_rechazos_no_aborta(plantillas, fecha):
    validos = pdf_sintetico([{"tam": A4}, {"tam": CARTA}])
    archivos = [
        ("bueno.pdf", validos),
        ("cifrado.pdf", _pdf_cifrado()),
        ("corrupto.pdf", b"%PDF-1.7\nbasura sin estructura"),
        ("vacio.pdf", PDF_CERO_PAGINAS),
        ("cero_bytes.pdf", b""),
        ("bueno.pdf", validos),
    ]
    res = procesar_lote(archivos, [TIPO_COMPULSA] * len(archivos), fecha, plantillas)
    estados = {r.nombre + str(i): r.estado for i, r in enumerate(res)}
    assert res[0].ok and res[5].ok
    assert "cifrado" in res[1].estado
    assert res[2].estado.startswith("Rechazado")
    assert "sin páginas" in res[3].estado or "corrupto" in res[3].estado, estados
    assert res[4].estado.startswith("Rechazado")
    assert [r.nombre_salida for r in res if r.ok] == ["CERT_bueno.pdf", "CERT_bueno (2).pdf"]
    assert res[0].fojas == "02 (dos) fojas útiles"


# ---------------------------------------------------------------- ZIP y PNG

def test_nombres_salida():
    assert nombres_salida(["a.pdf", "a.pdf", "A.pdf", "b.PDF", "carpeta/c", "C:\\x\\d.pdf"]) == [
        "CERT_a.pdf", "CERT_a (2).pdf", "CERT_A (3).pdf", "CERT_b.PDF", "CERT_c.pdf", "CERT_d.pdf",
    ]


def test_zip_valido(plantillas, fecha):
    datos = pdf_sintetico([{"tam": A4}])
    res = procesar_lote([("acta.pdf", datos), ("acta.pdf", datos), ("roto.pdf", b"xx")],
                        [TIPO_FIEL, TIPO_COMPULSA, TIPO_FIEL], fecha, plantillas)
    contenido = crear_zip(res)
    assert NOMBRE_ZIP == "Documentos_Certificados.zip"
    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
        assert z.testzip() is None
        assert z.namelist() == ["CERT_acta.pdf", "CERT_acta (2).pdf"]
        for nombre in z.namelist():
            pdf = z.read(nombre)
            with fitz.open(stream=pdf, filetype="pdf") as d:
                assert d.page_count == 1
            chequear_pdf(pdf)


def test_render_png(plantillas, fecha):
    pdf, *_ = certificar_pdf(pdf_sintetico([{"tam": A4}]), TIPO_FIEL, fecha, plantillas[TIPO_FIEL])
    png = renderizar_png(pdf)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------- posición manual

def test_posicion_manual(plantillas, fecha):
    from certificador.nucleo import PosicionManual, certificar_pdf_detallado
    datos = pdf_sintetico([{"tam": A4}, {"tam": CARTA, "rot": 90}, {"tam": A4}])
    pl = plantillas[TIPO_FIEL]
    # en la penúltima foja (rotada), a 20 mm / 30 mm del borde izquierdo / superior visible
    pdf, ub, avisos, n, col, tam = certificar_pdf_detallado(
        datos, TIPO_FIEL, fecha, pl, Opciones(manual=PosicionManual(1, 20, 30)))
    assert "Pág. 2" in ub and "(manual)" in ub and col.pagina == 1 and not col.hoja_agregada
    assert abs(col.x_mm - 20) < 0.01 and abs(col.y_mm - 30) < 0.01
    r = rect_sello(pdf, 1)
    assert abs(r.x0 - 20 * 72 / 25.4) < 1.5 and abs(r.y0 - 30 * 72 / 25.4) < 1.5
    with fitz.open(stream=pdf, filetype="pdf") as d:
        assert d.page_count == 3 and not d[2].get_image_info()
    # fuera de la página: se ajusta al borde
    _, _, _, _, col, _ = certificar_pdf_detallado(datos, TIPO_FIEL, fecha, pl,
                                                  Opciones(manual=PosicionManual(2, 999, 999)))
    assert abs(col.x_mm + col.ancho_mm - col.pagina_ancho_mm) < 0.01
    assert abs(col.y_mm + col.alto_mm - col.pagina_alto_mm) < 0.01
    # hoja en blanco nueva
    pdf, ub, _, _, col, _ = certificar_pdf_detallado(datos, TIPO_COMPULSA, fecha, plantillas[TIPO_COMPULSA],
                                                     Opciones(manual=PosicionManual(None, 50, 50)))
    assert col.hoja_agregada and col.pagina == 3 and "hoja en blanco agregada" in ub
    chequear_pdf(pdf)


def test_posicion_manual_sobre_contenido_avisa(plantillas, fecha):
    from certificador.nucleo import PosicionManual
    datos = pdf_sintetico([{"tam": A4}])
    _, _, avisos, _ = certificar_pdf(datos, TIPO_FIEL, fecha, plantillas[TIPO_FIEL],
                                     Opciones(manual=PosicionManual(0, 15, 15)))
    assert any("superpone" in a for a in avisos)


# ---------------------------------------------------------------- quitar última foja en blanco

def _reverso_escaneado(doc):
    """Página escaneada en blanco con marcas del escáner en los bordes."""
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 210, 297), 0)
    pix.set_rect(pix.irect, (250,))
    pix.set_rect(fitz.IRect(0, 0, 3, 297), (20,))        # borde izquierdo oscuro
    pix.set_rect(fitz.IRect(0, 0, 210, 2), (40,))        # borde superior
    pix.set_rect(fitz.IRect(100, 150, 101, 151), (0,))   # mota
    pg = doc.new_page(width=A4[0], height=A4[1])
    pg.insert_image(pg.rect, pixmap=pix)


def test_quitar_ultima_foja_en_blanco(plantillas, fecha):
    from certificador.nucleo import certificar_pdf_detallado
    doc = fitz.open(stream=pdf_sintetico([{"tam": A4}] * 3), filetype="pdf")
    _reverso_escaneado(doc)
    datos = doc.tobytes()
    a = analizar_pdf("cv.pdf", datos)
    assert a.paginas == 4 and a.ultima_en_blanco
    res = procesar_lote([("cv.pdf", datos)], [TIPO_COMPULSA], fecha, plantillas,
                        ajustes=[{"quitar_ultima_en_blanco": True}])[0]
    assert res.ok and res.ultima_quitada and res.paginas == 3
    assert res.fojas == "03 (tres) fojas útiles" and "quitada" in res.ubicacion
    with fitz.open(stream=res.pdf, filetype="pdf") as d:
        assert d.page_count == 3
    _, (t_fojas, _, _), _ = sello_en_pagina(res.pdf)
    assert "03 (tres) fojas útiles" in t_fojas
    # sin la opción, la foja en blanco se conserva y cuenta
    sin = procesar_lote([("cv.pdf", datos)], [TIPO_COMPULSA], fecha, plantillas)[0]
    assert sin.paginas == 4 and not sin.ultima_quitada
    # una página con contenido no se quita aunque se pida
    pdf, ub, avisos, n, col, _ = certificar_pdf_detallado(
        pdf_sintetico([{"tam": A4}] * 2), TIPO_FIEL, fecha, plantillas[TIPO_FIEL],
        Opciones(quitar_ultima_en_blanco=True))
    assert n == 2 and not col.ultima_quitada and any("No se quitó" in x for x in avisos)
    chequear_pdf(res.pdf)


def test_documento_de_una_hoja_en_blanco_no_se_vacia(plantillas, fecha):
    doc = fitz.open()
    _reverso_escaneado(doc)
    datos = doc.tobytes()
    assert not analizar_pdf("x.pdf", datos).ultima_en_blanco
    res = procesar_lote([("x.pdf", datos)], [TIPO_FIEL], fecha, plantillas,
                        ajustes=[{"quitar_ultima_en_blanco": True}])[0]
    assert res.ok and res.paginas == 1 and not res.ultima_quitada


def test_sello_mas_pequeno_alcanza_en_la_foja(plantillas, fecha):
    def dibujar(pg):
        for y in range(100, 565, 14):
            pg.insert_text((60, y), "Cuerpo del documento " * 6, fontsize=10)
        pg.draw_line((50, 790), (550, 790), color=(0, 0, 0), width=2)
    datos = _pdf_con(dibujar)
    normal = procesar_lote([("a.pdf", datos)], [TIPO_FIEL], fecha, plantillas)[0]
    assert "agregada" in normal.ubicacion and normal.ancho_sello_mm == 55
    chico = procesar_lote([("a.pdf", datos)], [TIPO_FIEL], fecha, plantillas,
                          ajustes=[{"ancho_mm": 45.0}])[0]
    assert "Pág. 1" in chico.ubicacion and "agregada" not in chico.ubicacion
    assert chico.ancho_sello_mm == 45 and abs(chico.colocacion.ancho_mm - 45) < 0.01
    assert abs(rect_sello(chico.pdf).width - 45 * 72 / 25.4) < 1


def test_sugerencia_por_nombre_y_escaneo():
    escaneo = _pdf_escaneado(False)  # solo imagen, sin texto
    a = analizar_pdf("Memorando IEJ-ADM-2025-0901- SOLICITUD.pdf", escaneo)
    assert a.tipo_sugerido == TIPO_FIEL and "nombre del archivo" in a.motivo_sugerencia
    a = analizar_pdf("C:\docs\TDR_IEJ_TEC_2025.pdf", escaneo)
    assert a.tipo_sugerido == TIPO_FIEL
    a = analizar_pdf("oficio ciudadano.pdf", escaneo)
    assert a.tipo_sugerido == TIPO_COMPULSA and "Escaneo sin texto" in a.motivo_sugerencia
    a = analizar_pdf("Memorando IEJX.pdf", escaneo)  # no es la sigla aislada
    assert a.tipo_sugerido == TIPO_COMPULSA


def _con_membrete_y_pie(cuerpo: bool) -> bytes:
    """Dos hojas con membrete y «Página x de 2»; la segunda tiene cuerpo solo si se pide."""
    doc = fitz.open()
    for n in (1, 2):
        pg = doc.new_page(width=A4[0], height=A4[1])
        pg.insert_text((60, 50), "INSTITUCIÓN EJEMPLO", fontsize=11)
        pg.insert_text((60, A4[1] - 30), f"Dirección institucional · Página {n} de 2", fontsize=8)
        if n == 1 or cuerpo:
            for j in range(10):
                pg.insert_text((60, 200 + j * 18), "Texto del cuerpo del oficio " * 3, fontsize=10)
    datos = doc.tobytes()
    doc.close()
    return datos


def test_hoja_en_blanco_con_membrete_y_pie():
    assert analizar_pdf("o.pdf", _con_membrete_y_pie(cuerpo=False)).ultima_en_blanco
    assert not analizar_pdf("o.pdf", _con_membrete_y_pie(cuerpo=True)).ultima_en_blanco


def test_fojas_corregidas_a_mano(plantillas, fecha):
    datos = _con_membrete_y_pie(cuerpo=False)
    res = procesar_lote([("o.pdf", datos)], [TIPO_FIEL], fecha, plantillas,
                        ajustes=[{"fojas_manual": 1}])[0]
    assert res.ok and res.paginas == 2 and res.fojas_num == 1 and res.fojas_manual == 1
    assert res.fojas == "01 (una) foja útil"
    _, (t_fojas, _, _), _ = sello_en_pagina(res.pdf)
    assert "01 (una) foja útil" in t_fojas
    auto = procesar_lote([("o.pdf", datos)], [TIPO_FIEL], fecha, plantillas)[0]
    assert auto.fojas_num == 2 and auto.fojas_manual is None


def test_no_certificado_va_sin_tocar_y_sin_alertas(plantillas, fecha):
    from certificador.nucleo import marcar_no_certificado, renombrar_no_certificados

    datos = pdf_sintetico([{"tam": A4}])
    archivos = [("acta.pdf", datos), ("oficio.pdf", datos), ("oficio.pdf", datos), ("roto.pdf", b"xx")]
    res = procesar_lote(archivos, [TIPO_FIEL] * 4, fecha, plantillas)
    for i, motivo in ((1, "  documento   incompleto "), (2, ""), (3, "ilegible")):
        res[i] = marcar_no_certificado(res[i], archivos[i][1], motivo)
    renombrar_no_certificados(res)

    assert [r.ok for r in res] == [True, False, False, False]
    assert all(r.no_certificado and not r.avisos for r in res[1:])
    assert res[1].estado == "No certificado: documento incompleto"
    assert res[2].estado == "No certificado"
    with zipfile.ZipFile(io.BytesIO(crear_zip(res))) as z:
        assert z.namelist() == ["CERT_acta.pdf", "NO_CERTIFICADO_oficio.pdf",
                                "NO_CERTIFICADO_oficio (2).pdf", "NO_CERTIFICADO_roto.pdf"]
        assert z.read("NO_CERTIFICADO_oficio.pdf") == datos          # el original, sin sello
        assert z.read("NO_CERTIFICADO_roto.pdf") == b"xx"
