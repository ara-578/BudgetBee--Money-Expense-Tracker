from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO

from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _summary(queryset) -> tuple[Decimal, Decimal]:
    income = sum(
        (item.amount for item in queryset if item.transaction_type == "income"),
        Decimal("0"),
    )
    expenses = sum(
        (item.amount for item in queryset if item.transaction_type == "expense"),
        Decimal("0"),
    )
    return income, expenses


def csv_response(queryset, filename: str) -> HttpResponse:
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Date", "Transaction Type", "Description", "Category",
        "Amount", "Payment Method", "Notes",
    ])
    for item in queryset.select_related("category"):
        writer.writerow([
            item.date.isoformat(),
            item.transaction_type,
            item.description,
            item.category.name,
            f"{item.amount:.2f}",
            item.payment_method,
            item.notes,
        ])
    response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def pdf_response(queryset, filename: str, period_label: str) -> HttpResponse:
    records = list(queryset.select_related("category"))
    income, expenses = _summary(records)
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    story = [
        Paragraph("BudgetBee Financial Report", styles["Title"]),
        Paragraph(period_label, styles["Heading2"]),
        Spacer(1, 12),
        Paragraph(
            f"Total income: INR {income:.2f}<br/>"
            f"Total expenses: INR {expenses:.2f}<br/>"
            f"Remaining balance: INR {income - expenses:.2f}",
            styles["BodyText"],
        ),
        Spacer(1, 18),
    ]
    table_data = [["Date", "Type", "Description", "Category", "Amount"]]
    for item in records:
        table_data.append([
            item.date.isoformat(),
            item.transaction_type.title(),
            item.description[:40],
            item.category.name,
            f"{item.amount:.2f}",
        ])
    table = Table(table_data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#257049")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(table)
    document.build(story)
    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
