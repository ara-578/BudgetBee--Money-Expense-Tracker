from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re

from django.utils import timezone


_ISO_DATE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
_AMOUNT_PATTERNS = (
    re.compile(r"(?:₹|rs\.?|inr)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![\d.])", re.I),
    re.compile(r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![\d.])\s*(?:rupees|rs\.?)\b", re.I),
    re.compile(r"\b([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![\d.])"),
)


def extract_amount(text: str) -> Decimal | None:
    if re.search(r"(?:₹|rs\.?|inr)?\s*-\s*[0-9]", text, re.IGNORECASE):
        return None
    without_dates = _ISO_DATE.sub(" ", text)
    for pattern in _AMOUNT_PATTERNS:
        match = pattern.search(without_dates)
        if not match:
            continue
        try:
            amount = Decimal(match.group(1).replace(",", ""))
        except InvalidOperation:
            return None
        if (
            Decimal("0") < amount <= Decimal("9999999999.99")
            and amount.as_tuple().exponent >= -2
        ):
            return amount
    return None


def extract_date(text: str) -> date:
    normalized = text.casefold()
    today = timezone.localdate()
    if "day before yesterday" in normalized:
        return today - timedelta(days=2)
    if "yesterday" in normalized:
        return today - timedelta(days=1)
    match = _ISO_DATE.search(normalized)
    if match:
        try:
            return date.fromisoformat(match.group(0))
        except ValueError:
            return today
    return today


def extract_payment_method(text: str) -> str:
    normalized = text.casefold()
    methods = {
        "upi": ("upi", "gpay", "google pay", "phonepe", "paytm"),
        "cash": ("cash",),
        "card": ("credit card", "debit card", "card"),
        "bank": ("bank transfer", "net banking", "bank"),
    }
    for method, words in methods.items():
        if any(word in normalized for word in words):
            return method
    return "other"


def extract_description(text: str) -> str:
    description = _ISO_DATE.sub(" ", text)
    for pattern in _AMOUNT_PATTERNS:
        description = pattern.sub(" ", description, count=1)
    description = re.sub(
        r"\b(?:i|we|my|a|an|the|spent|spend|paid|pay|bought|purchased|"
        r"purchase|expense|record|add|save|log|income|received|earned|"
        r"got|salary|as|for|on|using|via|today|yesterday|rupees|rs|inr|"
        r"cash|upi|card|bank|transfer|credit|debit)\b",
        " ",
        description,
        flags=re.I,
    )
    description = re.sub(r"[₹,.;:!?()\-]", " ", description)
    description = re.sub(r"\s+", " ", description).strip()
    return description[:255]
