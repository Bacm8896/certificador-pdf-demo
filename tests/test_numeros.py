import pytest

from certificador.numeros import fojas_en_letras, mes_en_letras, numero_en_letras_femenino


@pytest.mark.parametrize("n, esperado", [
    (1, "una"), (2, "dos"), (10, "diez"), (15, "quince"), (16, "dieciséis"),
    (20, "veinte"), (21, "veintiuna"), (22, "veintidós"), (23, "veintitrés"),
    (26, "veintiséis"), (30, "treinta"), (31, "treinta y una"), (99, "noventa y nueve"),
    (100, "cien"), (101, "ciento una"), (110, "ciento diez"), (121, "ciento veintiuna"),
    (200, "doscientas"), (201, "doscientas una"), (500, "quinientas"),
    (551, "quinientas cincuenta y una"), (700, "setecientas"), (900, "novecientas"),
    (999, "novecientas noventa y nueve"),
])
def test_numero_femenino(n, esperado):
    assert numero_en_letras_femenino(n) == esperado


@pytest.mark.parametrize("n, esperado", [
    (1, "01 (una) foja útil"),
    (2, "02 (dos) fojas útiles"),
    (21, "21 (veintiuna) fojas útiles"),
    (100, "100 (cien) fojas útiles"),
    (101, "101 (ciento una) fojas útiles"),
    (121, "121 (ciento veintiuna) fojas útiles"),
    (200, "200 (doscientas) fojas útiles"),
    (500, "500 (quinientas) fojas útiles"),
    (999, "999 (novecientas noventa y nueve) fojas útiles"),
])
def test_fojas(n, esperado):
    assert fojas_en_letras(n) == esperado


@pytest.mark.parametrize("n", [0, -1, 1000, 1.5, True, "3"])
def test_fuera_de_rango(n):
    with pytest.raises(ValueError):
        numero_en_letras_femenino(n)


def test_meses_minusculas():
    assert mes_en_letras(1) == "enero"
    assert mes_en_letras(9) == "septiembre"
    assert mes_en_letras(11) == "noviembre"
    with pytest.raises(ValueError):
        mes_en_letras(13)
