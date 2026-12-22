import base64
from decimal import Decimal
from io import BytesIO
import os

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as RLImage,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

ACCENT = "#5B48C8"   # violet (comme ton document Word)


# Chemin du logo : app/assets/sep_ci.png (ce fichier est dans app/services/)
LOGO_PATH = os.path.join(os.path.dirname(__file__), "..", "assets", "sep_ci.png")


# --- Coordonnées SEP-CI (extraites de ton BL officiel) ---
COMPANY_NAME = "SEP-CI"
COMPANY_LINES = [
    "ZONE : COCODY ENA",
    "ADRESSE : 02 BP 1323 ABJ 02",
    "E-MAIL : Losseni.diarrassouba@sep-ci.com",
    "TÉL : +225 25 22 00 68 28",
    "       +225 07 00 51 51 00",
    "       +225 01 03 67 43 73",
]

def _logo_flowable(width_mm: float = 32):
    """Image du logo si le fichier existe, sinon None."""
    if os.path.exists(LOGO_PATH):
        try:
            return RLImage(LOGO_PATH, width=width_mm * mm, height=width_mm * mm, kind="proportional")
        except Exception:
            return None
    return None


def _fcfa(v) -> str:
    return f"{int(Decimal(str(v))):,}".replace(",", " ")


def build_delivery_pdf(dn: dict, company_signature: str | None = None) -> BytesIO:
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        topMargin=15 * mm, bottomMargin=15 * mm,
        leftMargin=15 * mm, rightMargin=15 * mm,
    )
    styles = getSampleStyleSheet()

    normal = ParagraphStyle("n", parent=styles["Normal"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#444444"), leading=11)
    label = ParagraphStyle("lbl", parent=styles["Normal"], fontSize=8.5, leading=12)
    company_name_style = ParagraphStyle("cn", parent=styles["Normal"], fontSize=13, leading=16,
                                        textColor=colors.HexColor(ACCENT), spaceAfter=2)
    title_style = ParagraphStyle("t", parent=styles["Normal"], fontSize=15, leading=18,
                                 alignment=1)  # centré

    story = []

    # ============ EN-TÊTE : SEP-CI (gauche) + bloc numéro (droite) ============
    # Bloc SEP-CI
       # Bloc SEP-CI : logo au-dessus, puis nom + coordonnées
    sep_elems = []
    logo = _logo_flowable(32)
    if logo:
        sep_elems.append(logo)
        sep_elems.append(Spacer(1, 2 * mm))
    sep_elems.append(Paragraph(f"<b>{COMPANY_NAME}</b>", company_name_style))
    for line in COMPANY_LINES:
        sep_elems.append(Paragraph(line, small))

    # Bloc numéro (tableau encadré CODE / DATE)
    num_data = [
        [Paragraph("<b>CODE BL</b>", label), Paragraph("<b>DATE</b>", label)],
        [Paragraph(dn["delivery_number"], normal), Paragraph(str(dn["delivery_date"]), normal)],
    ]
    num_tbl = Table(num_data, colWidths=[30 * mm, 28 * mm])
    num_tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f0f0")),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    header = Table([[sep_elems, num_tbl]], colWidths=[110 * mm, 70 * mm])
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, 0), "RIGHT"),
    ]))
    story.append(header)
    story.append(Spacer(1, 6 * mm))

    # ============ BLOC CLIENT (encadré) ============
    client_lines = [Paragraph(f"<b>CLIENT :</b> {dn['client_name']}", normal)]
    if dn.get("client_address"):
        client_lines.append(Paragraph(f"<b>ADRESSE :</b> {dn['client_address']}", normal))
    if dn.get("client_phone"):
        client_lines.append(Paragraph(f"<b>TÉL :</b> {dn['client_phone']}", normal))
    if dn.get("client_email"):
        client_lines.append(Paragraph(f"<b>E-MAIL :</b> {dn['client_email']}", normal))
    if dn.get("client_ncc"):
        client_lines.append(Paragraph(f"<b>NCC :</b> {dn['client_ncc']}", normal))

    client_tbl = Table([[client_lines]], colWidths=[95 * mm])
    client_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, colors.black),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(client_tbl)
    story.append(Spacer(1, 6 * mm))

    # ============ TITRE ============
    story.append(Paragraph("<b>BON DE LIVRAISON</b>", title_style))
    story.append(Spacer(1, 4 * mm))

    # ============ TABLEAU DES ARTICLES (en-tête violet) ============
    data = [["Désignation", "Qté", "Prix unitaire", "Total"]]
    for it in dn["items"]:
        data.append([
            it["designation"],
            str(it["quantity"]),
            _fcfa(it["sale_price"]),
            _fcfa(it["line_total"]),
        ])
    data.append(["", "", "TOTAL", _fcfa(dn["total"])])

    table = Table(data, colWidths=[90 * mm, 20 * mm, 35 * mm, 35 * mm])
    table.setStyle(TableStyle([
        # en-tête violet, texte blanc
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(ACCENT)),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("ALIGN", (0, 0), (0, -1), "LEFT"),
        # filet violet sous chaque ligne de données
        ("LINEBELOW", (0, 1), (-1, -2), 0.75, colors.HexColor(ACCENT)),
        ("LINEABOVE", (0, -1), (-1, -1), 1, colors.HexColor(ACCENT)),
        ("FONTNAME", (2, -1), (-1, -1), "Helvetica-Bold"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(table)

    if dn.get("notes"):
        story.append(Spacer(1, 5 * mm))
        story.append(Paragraph(f"<b>Notes :</b> {dn['notes']}", small))

    # ============ SIGNATURES ============
    story.append(Spacer(1, 16 * mm))
    deliverer_elems = [Paragraph("<b>Livré par :</b>", small)]
    if company_signature and company_signature.startswith("data:image/"):
        try:
            _, b64 = company_signature.split(",", 1)
            img = RLImage(BytesIO(base64.b64decode(b64)), width=50 * mm, height=20 * mm, kind="proportional")
            deliverer_elems.append(img)
        except Exception:
            deliverer_elems.append(Spacer(1, 20 * mm))
    else:
        deliverer_elems.append(Spacer(1, 20 * mm))
    deliverer_elems.append(Paragraph(COMPANY_NAME, small))

    receiver_elems = [
        Paragraph("<b>Reçu par :</b>", small),
        Spacer(1, 18 * mm),
        Paragraph("Nom : _______________________", small),
        Spacer(1, 2 * mm),
        Paragraph("Signature &amp; date : _______________", small),
    ]

    sign = Table([[deliverer_elems, receiver_elems]], colWidths=[85 * mm, 85 * mm])
    sign.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(sign)

    doc.build(story)
    buffer.seek(0)
    return buffer