"""Test per la logica pura dell'interfaccia grafica (gui.py).

La GUI stessa richiede Tkinter e un display: qui si testa solo la logica
che non dipende da Tk, così la suite resta verde anche in ambienti senza
interfaccia grafica (es. CI headless). Su Windows, dove il programma gira
davvero, Tkinter è sempre incluso nell'installazione standard di Python.
"""

import pytest

pytest.importorskip("tkinter")

from file_classifier.gui import _terms_from_values


def test_terms_from_values_keeps_non_empty_in_order():
    rows = [("", "fattura"), ("AND", "iva"), ("OR", "bozza"), ("NOT", "torta")]
    assert _terms_from_values(rows) == rows


def test_terms_from_values_drops_empty_rows():
    rows = [("", "fattura"), ("AND", ""), ("OR", "iva"), ("NOT", "")]
    assert _terms_from_values(rows) == [("", "fattura"), ("OR", "iva")]


def test_terms_from_values_strips_whitespace():
    rows = [("", "  fattura  "), ("AND", "   ")]
    assert _terms_from_values(rows) == [("", "fattura")]


def test_terms_from_values_all_empty():
    assert _terms_from_values([("", ""), ("AND", ""), ("OR", ""), ("NOT", "")]) == []


def test_terms_from_values_empty_input():
    assert _terms_from_values([]) == []
