from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from tracker.models import Category, RecurringExpense, Transaction
from tracker.templatetags.money import indian_format


READ_ONLY_PATTERNS = (
    r"\b(?:spending culture|spending behaviour|spending behavior|financial habits?|kind of spender|"
    r"spending more than i earn|manage my money|bad spending habits?|unnecessary expenses?|"
    r"where does most of my money go|which.*(?:high|highest|most).*expenditure|"
    r"for which.*(?:high|highest|most).*expenditure)\b",
)


def handles(text: str) -> bool:
    normalized = (text or "").casefold()
    if re.search(r"\b(?:add|create|record|delete|remove|edit|update|change|set)\b", normalized):
        return False
    if re.search(r"\bi (?:bought|purchased|paid|spent)\b", normalized) and not re.search(
        r"\b(?:how much|how many|which|what|when|compare|analyse|analyze)\b",
        normalized,
    ):
        return False
    return any(re.search(pattern, normalized) for pattern in READ_ONLY_PATTERNS)


def _money(value: Decimal | str) -> str:
    amount = Decimal(str(value or "0"))
    return f"₹{indian_format(amount)}"


def _period(text: str, today: date) -> tuple[date | None, date | None, str]:
    normalized = text.casefold()
    if re.search(r"\blast\s*30\s*days\b", normalized):
        return today - timedelta(days=29), today + timedelta(days=1), "the last 30 days"
    if re.search(r"\byesterday\b", normalized):
        start = today - timedelta(days=1)
        return start, today, "yesterday"
    if re.search(r"\btoday\b", normalized):
        return today, today + timedelta(days=1), "today"
    if re.search(r"\b(?:this week|current week)\b", normalized):
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=7), "this week"
    if re.search(r"\b(?:last week|previous week)\b", normalized):
        end = today - timedelta(days=today.weekday())
        return end - timedelta(days=7), end, "last week"
    if re.search(r"\b(?:last month|previous month)\b", normalized):
        end = today.replace(day=1)
        if end.month == 1:
            start = date(end.year - 1, 12, 1)
        else:
            start = date(end.year, end.month - 1, 1)
        return start, end, "last month"
    if re.search(r"\b(?:this month|current month|monthly)\b", normalized):
        start = today.replace(day=1)
        if start.month == 12:
            end = date(start.year + 1, 1, 1)
        else:
            end = date(start.year, start.month + 1, 1)
        return start, end, "this month"
    if re.search(r"\blast year\b", normalized):
        year = today.year - 1
        return date(year, 1, 1), date(year + 1, 1, 1), "last year"
    if re.search(r"\b(?:this year|yearly|annual)\b", normalized):
        return date(today.year, 1, 1), date(today.year + 1, 1, 1), "this year"

    iso = re.findall(r"\b20\d{2}-\d{1,2}-\d{1,2}\b", normalized)
    if len(iso) == 2:
        try:
            start = date.fromisoformat(iso[0])
            end = date.fromisoformat(iso[1]) + timedelta(days=1)
            return start, end, f"{iso[0]} to {iso[1]}"
        except ValueError:
            pass
    return None, None, "all recorded time"


def _dated(queryset, start: date | None, end: date | None):
    if start is not None:
        queryset = queryset.filter(date__gte=start)
    if end is not None:
        queryset = queryset.filter(date__lt=end)
    return queryset


def _category(queryset, text: str):
    normalized = text.casefold()
    for category in queryset.model.category.field.remote_field.model.objects.filter(category_type="expense"):
        name = category.name.casefold()
        if re.search(rf"\b{re.escape(name)}\b", normalized) or any(
            alias in normalized for alias in (("groceries", "grocery") if "grocery" in name else ())
        ):
            return category
    for alias, canonical in (
        ("grocer", "Groceries"), ("grocery", "Groceries"), ("food", "Food & Dining"),
        ("transport", "Transportation"), ("shopping", "Shopping"),
        ("electric", "Bills & Utilities"), ("utility", "Bills & Utilities"),
    ):
        if re.search(rf"\b{re.escape(alias)}", normalized):
            return Category.objects.filter(category_type="expense", name__iexact=canonical).first()
    return None


def _sum(queryset) -> Decimal:
    return queryset.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")


def answer(text: str, user) -> dict:
    normalized = text.casefold().strip()
    today = timezone.localdate()
    start, end, period = _period(text, today)
    transactions = Transaction.objects.filter(user=user)
    expenses = _dated(transactions.filter(transaction_type="expense"), start, end)
    income = _dated(transactions.filter(transaction_type="income"), start, end)

    # Spending culture / financial habits
    if re.search(
        r"\b(?:spending culture|spending behaviour|spending behavior|financial habits?|kind of spender|"
        r"spending more than i earn|manage my money|bad spending habits?|unnecessary expenses?)\b",
        normalized,
    ):
        expense_rows = list(expenses.select_related("category").order_by("-date", "-id"))
        if not expense_rows:
            return {"reply": f"**Spending Culture**\n- No expenses are recorded for {period}; a behaviour analysis needs expense records."}
        total_expenses = sum((row.amount for row in expense_rows), Decimal("0.00"))
        total_income = _sum(income)
        category_totals = list(expenses.values("category__name").annotate(total=Sum("amount")).order_by("-total"))
        payment_totals = list(expenses.values("payment_method").annotate(total=Sum("amount"), count=Count("id")).order_by("-total"))
        net = total_income - total_expenses
        savings_rate = (net / total_income * Decimal("100")).quantize(Decimal("0.1")) if total_income else None
        labels = dict(Transaction.PAYMENT_METHODS)
        lines = [
            "**Your Personal Spending Behaviour Analysis**",
            "**1. Overall Financial Behaviour**",
            f"- Recorded income: {_money(total_income)}.",
            f"- Recorded expenditure: {_money(total_expenses)}.",
            f"- Net for {period}: {_money(net)}.",
        ]
        if savings_rate is not None:
            lines.append(f"- Savings rate: {savings_rate}%.")
        elif total_income == 0:
            lines.append("- Savings rate cannot be calculated because recorded income is zero.")
        lines.extend(["", "**2. Where Your Money Goes**"])
        for row in category_totals[:5]:
            amount = row["total"]
            share = (amount / total_expenses * Decimal("100")).quantize(Decimal("0.1"))
            lines.append(f"- {row['category__name']}: {_money(amount)} ({share}% of expenditure).")
        lines.extend(["", "**3. Payment Behaviour**"])
        if payment_totals:
            for row in payment_totals:
                share = (row["total"] / total_expenses * Decimal("100")).quantize(Decimal("0.1"))
                lines.append(
                    f"- {labels.get(row['payment_method'], row['payment_method'])}: "
                    f"{_money(row['total'])}, {row['count']} transactions ({share}%)."
                )
        amounts = [row.amount for row in expense_rows]
        lines.extend([
            "",
            "**4. Spending Patterns**",
            f"- Average expense: {_money(sum(amounts, Decimal('0.00')) / len(amounts))}.",
            f"- Highest expense: {_money(max(amounts))}.",
            f"- Lowest expense: {_money(min(amounts))}.",
            f"- Recorded expense transactions: {len(expense_rows)}.",
        ])
        if category_totals:
            lines.extend([
                "",
                "**5. Areas to Improve**",
                f"- Review {category_totals[0]['category__name']} first: it is the highest recorded expenditure category.",
            ])
        return {"reply": "\n".join(lines), "data": {"expense_count": len(expense_rows), "total_expenses": str(total_expenses)}}

    # Latest transactions
    if re.search(r"\b(?:latest|last)\b.*\b(?:five|5)\b.*\btransactions?\b|\b(?:show|list)\b.*\blast five transactions\b", normalized):
        rows = list(transactions.select_related("category").order_by("-date", "-id")[:5])
        if not rows:
            return {"reply": "**Latest Transactions**\n- No transactions are recorded."}
        lines = ["**Latest Transactions**"]
        for row in rows:
            lines.append(
                f"- #{row.pk}: {row.date:%d %b %Y} · {_money(row.amount)} · "
                f"{row.get_transaction_type_display()} · {row.category.name} · {row.description or 'No description'}"
            )
        return {"reply": "\n".join(lines)}

    # Highest expense
    if (
        re.search(r"\b(?:highest|largest|max(?:imum)?|most expensive)\b.*\b(?:expense|expenditure|spending)\b", normalized)
        and not re.search(r"\b(?:categor(?:y|ies)|for which|which category)\b", normalized)
    ):
        row = expenses.select_related("category").order_by("-amount", "-date", "-id").first()
        if not row:
            return {"reply": f"**Highest Expense**\n- No expenses are recorded for {period}."}
        return {
            "reply": (
                "**Highest Expense**\n"
                f"- {_money(row.amount)} · {row.date:%d %b %Y} · {row.category.name} · "
                f"{row.description or 'No description'}"
            )
        }

    # Payment method and comparison
    payment_match = re.search(r"\b(cash|upi|card|bank(?: transfer)?|other)\b", normalized)
    if payment_match or re.search(r"\b(?:payment method|payments? through|pay through)\b", normalized):
        method_alias = payment_match.group(1) if payment_match else ""
        method = "bank" if "bank" in method_alias else ("upi" if "upi" in method_alias else ("cash" if "cash" in method_alias else ("card" if "card" in method_alias else ("other" if "other" in method_alias else ""))))
        if method:
            rows = expenses.filter(payment_method=method)
            total = _sum(rows)
            count = rows.count()
            average = total / count if count else Decimal("0.00")
            return {
                "reply": (
                    f"**{dict(Transaction.PAYMENT_METHODS).get(method, method.title())} Payments**\n"
                    f"- Period: {period}\n- Total: {_money(total)}\n- Transactions: {count}\n"
                    f"- Average: {_money(average)}"
                )
            }
        grouped = list(expenses.values("payment_method").annotate(total=Sum("amount"), count=Count("id")).order_by("-total"))
        lines = [f"**Payment Analysis · {period}**"]
        for row in grouped:
            lines.append(
                f"- {dict(Transaction.PAYMENT_METHODS).get(row['payment_method'], row['payment_method'])}: "
                f"{_money(row['total'])} · {row['count']} transactions"
            )
        return {"reply": "\n".join(lines) if grouped else "**Payment Analysis**\n- No recorded expenses found."}

    # Recurring
    if re.search(r"\b(?:recurring expenses?|subscriptions|repeat(?:ing)? bills?)\b", normalized):
        rows = RecurringExpense.objects.filter(user=user, active=True).select_related("category").order_by("title")
        if not rows:
            return {"reply": "**Recurring Expenses**\n- No active recurring expenses are recorded."}
        lines = ["**Recurring Expenses**"]
        for row in rows:
            lines.append(f"- {row.title}: {_money(row.amount)} · {row.category.name} · next {row.next_date:%d %b %Y}")
        return {"reply": "\n".join(lines)}

    # Category-specific or category ranking
    category = _category(expenses, text)
    if category is not None:
        rows = expenses.filter(category=category)
        total = _sum(rows)
        count = rows.count()
        return {
            "reply": (
                f"**{category.name} Expenditure · {period}**\n"
                f"- Total: {_money(total)}\n- Transactions: {count}"
            )
        }
    if re.search(
        r"\b(?:which|for which|where)\b.*\b(?:high|highest|most)\b.*\b(?:expenditure|expense|spending)\b"
        r"|\b(?:highest|most|top)\b.*\bcategor"
        r"|which categor.*\b(?:highest|most)\b",
        normalized,
    ):
        rows = list(expenses.values("category__name").annotate(total=Sum("amount")).order_by("-total"))
        if not rows:
            return {"reply": "**Category Analysis**\n- No expenses are recorded for this period."}
        total_expenses = _sum(expenses)
        lines = ["**Category Expenditure**"]
        for row in rows[:5]:
            share = (row["total"] / total_expenses * Decimal("100")).quantize(Decimal("0.1")) if total_expenses else Decimal("0")
            lines.append(f"- {row['category__name']}: {_money(row['total'])} ({share}%)")
        return {"reply": "\n".join(lines)}

    # General expense and income totals
    if re.search(r"\b(?:how much|total|average|spend|spent|expenditure|expenses)\b", normalized):
        total_expenses = _sum(expenses)
        count = expenses.count()
        if re.search(r"\baverage (?:daily|day)\b|daily.*average", normalized):
            days = max(1, (min(end or timezone.now().date(), timezone.localdate()) - (start or timezone.localdate())).days)
            return {"reply": f"**Average Daily Expenditure · {period}**\n- {_money(total_expenses / days)} per day"}
        if re.search(r"\baverage\b", normalized):
            average = total_expenses / count if count else Decimal("0.00")
            return {"reply": f"**Average Expense · {period}**\n- {_money(average)} across {count} transactions"}
        if re.search(r"\b(?:income|earnings|earned|received)\b", normalized) and not re.search(r"\b(?:spend|spent|expense|expenditure)\b", normalized):
            return {"reply": f"**Income · {period}**\n- {_money(_sum(income))}"}
        return {"reply": f"**Expenditure · {period}**\n- {_money(total_expenses)}\n- Transactions: {count}"}

    # Balance
    if re.search(r"\bbalance\b", normalized):
        total_income = _sum(transactions.filter(transaction_type="income"))
        total_expenses = _sum(transactions.filter(transaction_type="expense"))
        return {"reply": f"**Recorded Balance**\n- Income: {_money(total_income)}\n- Expenses: {_money(total_expenses)}\n- Net: {_money(total_income - total_expenses)}"}

    return {"reply": "**Cashly**\n- Please include the financial item and period you want me to analyze."}
