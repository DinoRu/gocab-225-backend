"""Comparaison des tarifs fournisseurs en Excel : tous les articles, une colonne par fournisseur."""
from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

_NAVY = "1F3A5F"
_GREEN = "15803D"
_MUTED = "666666"


def _font(**style) -> Font:
    return Font(name="Calibri", **{"size": 11, **style})


_thin = Side(style="thin", color="DDDDDD")
_border = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
_header_fill = PatternFill("solid", fgColor=_NAVY)
_stripe = PatternFill("solid", fgColor="F5F5F5")
_best_fill = PatternFill("solid", fgColor="DCFCE7")

_MONEY = "#,##0"
_HEADER_ROW = 5
_FIXED = [("Référence", 14), ("Désignation", 34), ("Véhicules", 34)]
_SUMMARY = [("Meilleur prix", 15), ("Moins cher chez", 26), ("Écart", 13), ("Écart %", 10)]
_DETAIL = [("Référence", 14), ("Désignation", 34), ("Véhicules", 34), ("Fournisseur", 26),
           ("Dernier prix", 15), ("Date du prix", 14), ("Note", 34)]


def build_tariff_comparison_workbook(data: dict) -> BytesIO:
    """`data` : résultat de TariffArticleService.comparison()."""
    wb = Workbook()
    _comparison_sheet(wb.active, data)
    _detail_sheet(wb.create_sheet("Détail des prix"), data)
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _comparison_sheet(ws, data: dict) -> None:
    ws.title = "Comparaison"
    suppliers, articles = data["suppliers"], data["articles"]
    columns = _FIXED + [(s["name"], 17) for s in suppliers] + _SUMMARY
    _title(ws, f"{len(articles)} article(s) · {len(suppliers)} fournisseur(s) · dernier prix connu, en FCFA · "
               "en vert : le moins cher")
    _headers(ws, columns)

    first_price = len(_FIXED) + 1
    first_summary = first_price + len(suppliers)
    for idx, a in enumerate(articles):
        r = _HEADER_ROW + 1 + idx
        prices = {sid: p["price"] for sid, p in a["prices"].items()}
        best = min(prices.values()) if prices else None
        # L'écart n'a de sens qu'entre deux fournisseurs au moins.
        gap = max(prices.values()) - best if len(prices) > 1 else None
        cheapest = ", ".join(s["name"] for s in suppliers if prices.get(s["id"]) == best) if prices else "Aucun prix"
        values = [a["reference"], a["designation"], a["vehicle"], *(prices.get(s["id"]) for s in suppliers),
                  best, cheapest, gap, gap / best if gap is not None and best else None]
        for col, value in enumerate(values, start=1):
            cell = _cell(ws, r, col, value, striped=idx % 2 == 1)
            if first_price <= col < first_summary and value is not None and value == best:
                cell.fill = _best_fill
                cell.font = _font(bold=True, color=_GREEN)
        ws.cell(row=r, column=first_summary).font = _font(bold=True)
        ws.cell(row=r, column=first_summary + 3).number_format = "0%"
        if not prices:
            ws.cell(row=r, column=first_summary + 1).font = _font(italic=True, color=_MUTED)
    _finish(ws, len(columns), len(articles), freeze_column=3)


def _detail_sheet(ws, data: dict) -> None:
    _title(ws, "Dernier prix de chaque fournisseur, du moins cher au plus cher pour chaque article")
    _headers(ws, _DETAIL)
    names = {s["id"]: s["name"] for s in data["suppliers"]}
    rows = [(a, sid, p) for a in data["articles"]
            for sid, p in sorted(a["prices"].items(), key=lambda x: (x[1]["price"], names[x[0]].lower()))]
    for idx, (a, sid, p) in enumerate(rows):
        values = [a["reference"], a["designation"], a["vehicle"], names[sid], p["price"], p["date"], p["notes"]]
        for col, value in enumerate(values, start=1):
            _cell(ws, _HEADER_ROW + 1 + idx, col, value, striped=idx % 2 == 1)
    _finish(ws, len(_DETAIL), len(rows), freeze_column=1)


def _title(ws, subtitle: str) -> None:
    ws["A1"] = "Kickas — Comparaison des tarifs fournisseurs"
    ws["A1"].font = _font(size=14, bold=True, color=_NAVY)
    ws["A2"] = subtitle
    ws["A3"] = f"Généré le : {date.today():%d/%m/%Y}"
    for ref in ("A2", "A3"):
        ws[ref].font = _font(italic=True, color=_MUTED)


def _headers(ws, columns: list[tuple[str, int]]) -> None:
    for i, (label, width) in enumerate(columns, start=1):
        cell = _cell(ws, _HEADER_ROW, i, label)
        cell.font = _font(bold=True, color="FFFFFF")
        cell.fill = _header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[_HEADER_ROW].height = 32


def _cell(ws, row: int, col: int, value, *, striped: bool = False):
    cell = ws.cell(row=row, column=col, value=value)
    cell.border = _border
    cell.font = _font()
    if striped:
        cell.fill = _stripe
    if isinstance(value, str):
        cell.data_type = "s"  # un nom saisi « =… » reste du texte, jamais une formule
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    elif isinstance(value, date):
        cell.number_format = "dd/mm/yyyy"
        cell.alignment = Alignment(horizontal="center", vertical="center")
    elif value is not None:
        cell.number_format = _MONEY
        cell.alignment = Alignment(horizontal="right", vertical="center")
    return cell


def _finish(ws, columns: int, rows: int, *, freeze_column: int) -> None:
    ws.freeze_panes = ws.cell(row=_HEADER_ROW + 1, column=freeze_column)
    ws.sheet_view.showGridLines = False
    ws.auto_filter.ref = f"A{_HEADER_ROW}:{get_column_letter(columns)}{_HEADER_ROW + max(rows, 1)}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{_HEADER_ROW}:{_HEADER_ROW}"
