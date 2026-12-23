"""Render agent findings into a fixed ReportLab layout. Model output is data, never code."""

import os
from uuid import uuid4
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

GENERATED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "generated")


def write_pdf_report(title: str, paragraphs: list[str], columns: list[str], rows: list[list]) -> str:
    """Write the report to a unique file in GENERATED_DIR and return its filename."""
    os.makedirs(GENERATED_DIR, exist_ok=True)
    filename = f"{uuid4().hex}.pdf"
    styles = getSampleStyleSheet()
    story = [Paragraph(escape(title), styles["Title"]), Spacer(1, 12)]
    for text in paragraphs:
        story += [Paragraph(escape(text), styles["BodyText"]), Spacer(1, 8)]
    if columns:
        body = [[Paragraph(escape(str(cell)), styles["BodyText"]) for cell in row[:len(columns)]] for row in rows]
        table = Table([[Paragraph(f"<b>{escape(c)}</b>", styles["BodyText"]) for c in columns], *body], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8efec")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c4cfca")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story += [Spacer(1, 8), table]
    SimpleDocTemplate(os.path.join(GENERATED_DIR, filename), pagesize=letter, title=title).build(story)
    return filename
