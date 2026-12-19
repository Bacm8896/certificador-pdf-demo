"""Números en letras (género femenino) y fechas en español, sin dependencias."""

MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)

_UNIDADES = ("", "una", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve")
_DIEZ_A_DIECINUEVE = (
    "diez", "once", "doce", "trece", "catorce", "quince",
    "dieciséis", "diecisiete", "dieciocho", "diecinueve",
)
_VEINTI = (
    "veinte", "veintiuna", "veintidós", "veintitrés", "veinticuatro",
    "veinticinco", "veintiséis", "veintisiete", "veintiocho", "veintinueve",
)
_DECENAS = ("", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa")
_CENTENAS = (
    "", "ciento", "doscientas", "trescientas", "cuatrocientas", "quinientas",
    "seiscientas", "setecientas", "ochocientas", "novecientas",
)


def _menor_que_cien(n: int) -> str:
    if n < 10:
        return _UNIDADES[n]
    if n < 20:
        return _DIEZ_A_DIECINUEVE[n - 10]
    if n < 30:
        return _VEINTI[n - 20]
    decena, unidad = divmod(n, 10)
    return _DECENAS[decena] + (f" y {_UNIDADES[unidad]}" if unidad else "")


def numero_en_letras_femenino(n: int) -> str:
    """1..999 en letras, concordancia femenina (una, veintiuna, doscientas...)."""
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 999:
        raise ValueError("El número debe ser un entero entre 1 y 999")
    if n == 100:
        return "cien"
    centena, resto = divmod(n, 100)
    partes = []
    if centena:
        partes.append(_CENTENAS[centena])
    if resto:
        partes.append(_menor_que_cien(resto))
    return " ".join(partes)


def fojas_en_letras(n: int) -> str:
    """'01 (una) foja útil', '21 (veintiuna) fojas útiles', ..."""
    letras = numero_en_letras_femenino(n)
    sufijo = "foja útil" if n == 1 else "fojas útiles"
    return f"{n:02d} ({letras}) {sufijo}"


def mes_en_letras(mes: int) -> str:
    if not 1 <= mes <= 12:
        raise ValueError("Mes inválido")
    return MESES[mes - 1]
