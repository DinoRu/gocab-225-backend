"""Fichier de comparaison des tarifs : contenu des cellules, sans base de données."""
from datetime import date
from decimal import Decimal

from openpyxl import load_workbook

from app.services.tariff_export import build_tariff_comparison_workbook


def _price(value, notes=None):
    return {"price": Decimal(value), "date": date(2026, 12, 22), "notes": notes}


def _article(reference, designation, prices):
    return {"reference": reference, "designation": designation, "vehicle": "Toyota Yaris", "prices": prices}


def _load(articles, suppliers=({"id": 1, "name": "Alpha"}, {"id": 2, "name": "Beta"})):
    return load_workbook(build_tariff_comparison_workbook({"suppliers": list(suppliers), "articles": articles}))


def _row(ws, r):
    return [c.value for c in ws[r]]


def test_one_row_per_article_with_best_price_and_gap():
    ws = _load([_article("ART-1", "Filtre", {1: _price("3000"), 2: _price("2500")})])["Comparaison"]
    assert _row(ws, 5) == ["Référence", "Désignation", "Véhicules", "Alpha", "Beta",
                           "Meilleur prix", "Moins cher chez", "Écart", "Écart %"]
    assert _row(ws, 6) == ["ART-1", "Filtre", "Toyota Yaris", 3000, 2500, 2500, "Beta", 500, 0.2]
    assert ws["E6"].font.bold and not ws["D6"].font.bold


def test_missing_single_equal_and_free_prices():
    ws = _load([
        _article("A", "Sans prix", {}),
        _article("B", "Un seul", {1: _price("1000")}),
        _article("C", "Égalité", {1: _price("1000"), 2: _price("1000")}),
        _article("D", "Gratuit", {1: _price("0"), 2: _price("10")}),
    ])["Comparaison"]
    assert _row(ws, 6)[3:] == [None, None, None, "Aucun prix", None, None]
    assert _row(ws, 7)[3:] == [1000, None, 1000, "Alpha", None, None]
    assert _row(ws, 8)[5:] == [1000, "Alpha, Beta", 0, 0]
    assert _row(ws, 9)[5:] == [0, "Alpha", 10, None]


def test_detail_is_sorted_by_price_and_typed_formulas_stay_text():
    wb = _load([_article("A", "=1+1", {1: _price("3000", "promo"), 2: _price("2500")})])
    detail = wb["Détail des prix"]
    assert [detail.cell(r, 4).value for r in (6, 7)] == ["Beta", "Alpha"]
    assert detail["G7"].value == "promo"
    assert wb["Comparaison"]["B6"].data_type == "s"


def test_empty_catalogue_still_opens():
    assert _load([], suppliers=()).sheetnames == ["Comparaison", "Détail des prix"]


def test_vehicle_label_groups_by_brand_and_names_universal_parts():
    from app.models.tariff import TariffBrand, TariffModel
    from app.services.tariff import vehicle_label

    toyota, suzuki = TariffBrand(name="Toyota"), TariffBrand(name="Suzuki")
    models = [TariffModel(name=n, brand=b) for n, b in (("Yaris", toyota), ("Dzire", suzuki), ("Corolla", toyota))]
    assert vehicle_label(models) == "Suzuki Dzire · Toyota Corolla, Yaris"
    assert vehicle_label([]) == "Universel"
