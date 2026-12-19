"""Institución que emite los documentos («Fiel Copia del Original»). Configurable por variables de entorno."""
import os

INSTITUCION = os.environ.get("CERT_INSTITUCION", "Institución Ejemplo")
SIGLA = os.environ.get("CERT_SIGLA", "IEJ")
