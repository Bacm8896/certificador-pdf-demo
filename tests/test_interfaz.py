"""Flujo de revisión en la interfaz (app.py ejecutada con AppTest, sin navegador)."""
import io
from pathlib import Path

import pytest

from conftest import A4, pdf_sintetico
from test_lote_zip import zip_de

pytest.importorskip("streamlit.testing.v1")
import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def app(monkeypatch, plantillas_prueba):
    """App con un ZIP de dos PDF ya certificado."""
    pdf = pdf_sintetico([{"tam": A4}])
    datos = zip_de({"Lote/a.pdf": pdf, "Lote/b.pdf": pdf})

    def subir(etiqueta, *_, **__):
        if "ZIP" not in etiqueta:
            return None
        archivo = io.BytesIO(datos)
        archivo.name = "Lote.zip"
        return [archivo]

    monkeypatch.setattr(st, "file_uploader", subir)
    monkeypatch.setattr("certificador.sellos.validar_sellos", lambda: [])
    monkeypatch.setattr("certificador.sellos.cargar_plantillas", lambda: plantillas_prueba)
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=300).run()
    pulsar(at, "Certificar documentos")
    yield at
    st.cache_resource.clear()


def pulsar(at, texto):
    next(b for b in at.button if b.label.startswith(texto)).click().run()
    assert not at.exception


def campo(at, etiqueta):
    return next(x for x in at.text_input if x.label == etiqueta)


def descarga_habilitada(at) -> bool:
    (boton,) = at.get("download_button")
    return not boton.proto.disabled


def test_descarga_solo_con_todo_aprobado(app):
    campo(app, "Revisado por").set_value("Ana").run()
    assert not descarga_habilitada(app)
    pulsar(app, "Aprobar este documento")
    assert not descarga_habilitada(app)
    pulsar(app, "Aprobar este documento")
    assert descarga_habilitada(app)


def test_descarga_con_todos_excluidos(app):
    """Al excluir el último documento, el revisor no se pierde y la descarga sigue disponible."""
    campo(app, "Revisado por").set_value("Ana").run()
    for _ in range(2):
        campo(app, "Motivo para no certificar").set_value("Incompleto").run()
        pulsar(app, "No certificar este documento")
    for _ in range(2):
        app.run()
        assert campo(app, "Revisado por").value == "Ana" and descarga_habilitada(app)
