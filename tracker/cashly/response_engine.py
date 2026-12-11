from __future__ import annotations

import calendar
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.urls import reverse
from sklearn.ensemble import IsolationForest

from tracker.models import Budget, Category, RecurringExpense, SavingsGoal, Transaction
from tracker.cashly.entity_extractor import extract_amount
from tracker.cashly.ml_engine import predict_category, predict_intent
from tracker.cashly.rag_engine import retrieve
from tracker.templatetags.money import indian_format


YES_WORDS = {"yes", "yes please", "confirm", "save", "save it", "do it"}
NO_WORDS = {"no", "no thanks", "cancel", "cancel it", "stop"}
MAX_TRANSACTION_AMOUNT = Decimal("9999999999.99")
PAYMENT_METHODS = {"cash", "upi", "card", "bank", "other"}
_CURRENT_USER = ContextVar("cashly_current_user", default=None)


def _current_user():
    user = _CURRENT_USER.get()
    if user is None or not getattr(user, "is_authenticated", False):
        raise PermissionError("Cashly finance actions require an authenticated user.")
    return user


def _transactions():
    return Transaction.objects.filter(user=_current_user())


def _budgets():
    return Budget.objects.filter(user=_current_user())


def _savings_goals():
    return SavingsGoal.objects.filter(user=_current_user())


def _recurring_expenses():
    return RecurringExpense.objects.filter(user=_current_user())


def _entity_records(entity: str):
    return {
        "budget": _budgets(),
        "goal": _savings_goals(),
        "recurring": _recurring_expenses(),
    }[entity]


def _format_money(value: Decimal | str | None) -> str:
    amount = value or "0.00"
    user = _current_user()
    try:
        profile = user.profile
        currency = profile.currency
    except Exception:
        currency = "INR"
    symbols = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}
    formatted = (
        indian_format(amount)
        if currency == "INR"
        else f"{Decimal(str(amount)):,.2f}"
    )
    return f"{symbols.get(currency, currency)}{formatted}"


def _sum_amounts(queryset) -> Decimal:
    return queryset.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")


def _dated_queryset(queryset, start: date | None, end: date | None):
    if start is not None:
        queryset = queryset.filter(date__gte=start)
    if end is not None:
        queryset = queryset.filter(date__lt=end)
    return queryset


def _period_for(intent: str, today: date) -> tuple[date | None, date | None, str]:
    if intent == "daily_summary":
        return today, today + timedelta(days=1), today.strftime("%d %B %Y")
    if intent == "weekly_summary":
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=7)
        return start, end, f"the week of {start:%d %B %Y}"
    if intent == "monthly_summary":
        start = today.replace(day=1)
        if start.month == 12:
            end = date(start.year + 1, 1, 1)
        else:
            end = date(start.year, start.month + 1, 1)
        return start, end, today.strftime("%B %Y")
    if intent == "yearly_summary":
        return date(today.year, 1, 1), date(today.year + 1, 1, 1), str(today.year)
    return None, None, "all recorded time"


def _period_label(text: str, today: date) -> tuple[date | None, date | None, str]:
    normalized = text.casefold()
    if re.search(r"\b(?:today|daily)\b", normalized):
        return _period_for("daily_summary", today)
    if re.search(r"\byesterday\b", normalized):
        start = today - timedelta(days=1)
        return start, today, start.strftime("%d %B %Y")
    if re.search(r"\b(?:this month|monthly|current month)\b", normalized):
        return _period_for("monthly_summary", today)
    if re.search(r"\b(?:last month|previous month)\b", normalized):
        end = today.replace(day=1)
        start = (
            date(end.year - 1, 12, 1)
            if end.month == 1
            else date(end.year, end.month - 1, 1)
        )
        return start, end, start.strftime("%B %Y")
    if re.search(r"\b(?:this week|current week|weekly)\b", normalized):
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=7)
        return start, end, f"the week of {start:%d %B %Y}"
    if re.search(r"\b(?:last week|previous week|past week)\b", normalized):
        end = today - timedelta(days=today.weekday())
        start = end - timedelta(days=7)
        return start, end, f"the week of {start:%d %B %Y}"
    if re.search(r"\b(?:this year|yearly|annual)\b", normalized):
        return _period_for("yearly_summary", today)
    if re.search(r"\b(?:last year|previous year)\b", normalized):
        previous_year = today.year - 1
        return date(previous_year, 1, 1), date(today.year, 1, 1), str(previous_year)
    year_match = re.search(r"\b(20\d{2})\b", normalized)
    if year_match:
        year = int(year_match.group(1))
        return date(year, 1, 1), date(year + 1, 1, 1), str(year)
    return None, None, "all recorded time"


def greeting_response() -> dict[str, Any]:
    user = _current_user()
    display_name = user.get_full_name().strip() or user.get_username()
    return {
        "reply": (
            "Hello! "
            f"I'm Cashly, your BudgetBee finance assistant for {display_name}. "
            "How can I help?"
        )
    }


def balance_response() -> dict[str, Any]:
    income = _sum_amounts(_transactions().filter(transaction_type="income"))
    expenses = _sum_amounts(_transactions().filter(transaction_type="expense"))
    return {
        "reply": (
            "**Recorded Balance**\n"
            f"Income: {_format_money(income)}\n"
            f"Expenses: {_format_money(expenses)}\n"
            f"Recorded net balance: {_format_money(income - expenses)}\n"
            "Calculated from recorded income minus expenses; it may differ from your bank balance."
        ),
        "data": {
            "income": str(income),
            "expenses": str(expenses),
            "balance": str(income - expenses),
        },
    }


def income_summary_response(text: str) -> dict[str, Any]:
    today = timezone.localdate()
    start, end, label = _period_label(text, today)
    income = _sum_amounts(
        _dated_queryset(
            _transactions().filter(transaction_type="income"),
            start,
            end,
        )
    )
    return {
        "reply": (
            f"**Income Summary · {label}**\n"
            f"Recorded income: {_format_money(income)}"
        ),
        "data": {"period": label, "income": str(income)},
    }


def net_savings_response(text: str) -> dict[str, Any]:
    start, end, label = _period_label(text, timezone.localdate())
    income = _sum_amounts(
        _dated_queryset(
            _transactions().filter(transaction_type="income"),
            start,
            end,
        )
    )
    expenses = _sum_amounts(
        _dated_queryset(
            _transactions().filter(transaction_type="expense"),
            start,
            end,
        )
    )
    net = income - expenses
    return {
        "reply": (
            f"Recorded savings · {label}\n"
            f"Income: {_format_money(income)}\n"
            f"Expenses: {_format_money(expenses)}\n"
            f"Net cash flow: {_format_money(net)}\n"
            "This is income minus recorded expenses, not a separate savings-account balance."
        ),
        "data": {
            "period": label,
            "income": str(income),
            "expenses": str(expenses),
            "net_savings": str(net),
        },
    }


def budgets_response() -> dict[str, Any]:
    today = timezone.localdate()
    budgets = list(
        _budgets().filter(month=today.month, year=today.year)
        .select_related("category")
        .order_by("category__name")
    )
    if not budgets:
        return {
            "reply": (
                f"You don't have any budgets set for {today:%B %Y}. "
                "BudgetBee has no budget amount to compare with your spending."
            ),
            "data": {"period": today.strftime("%B %Y"), "budgets": []},
        }

    expenses = _transactions().filter(
        transaction_type="expense",
        date__year=today.year,
        date__month=today.month,
    )
    lines = []
    details = []
    for budget in budgets:
        queryset = expenses
        label = "Overall"
        if budget.category_id:
            queryset = queryset.filter(category_id=budget.category_id)
            label = budget.category.name
        spent = _sum_amounts(queryset)
        remaining = budget.amount - spent
        usage = spent * Decimal("100") / budget.amount
        alert = ""
        if usage >= Decimal("100"):
            alert = " · OVER BUDGET"
        elif usage >= Decimal("90"):
            alert = " · 90%+ USED"
        elif usage >= Decimal("80"):
            alert = " · 80%+ USED"
        lines.append(
            f"#{budget.pk} · {label}: budget {_format_money(budget.amount)}, "
            f"spent {_format_money(spent)}, "
            f"{'remaining' if remaining >= 0 else 'over budget'} "
            f"{_format_money(abs(remaining))}{alert}"
        )
        details.append({
            "id": budget.pk,
            "category": budget.category.name if budget.category_id else None,
            "budget": str(budget.amount),
            "spent": str(spent),
            "remaining": str(remaining),
            "usage_percent": str(usage),
            "alert": alert.strip(" ·") or None,
        })
    return {
        "reply": f"Your {today:%B %Y} budget status:\n" + "\n".join(lines),
        "data": {"period": today.strftime("%B %Y"), "budgets": details},
    }


def savings_summary_response() -> dict[str, Any]:
    goals = list(_savings_goals().order_by("target_date", "title"))
    if not goals:
        return {
            "reply": (
                "You don't have any savings goals recorded in BudgetBee yet. "
                "I can't infer savings from your income or balance."
            ),
            "data": {"goals": [], "saved_total": "0.00"},
        }
    saved_total = sum(
        (goal.saved_amount for goal in goals),
        Decimal("0.00"),
    )
    lines = [
        f"#{goal.pk} · {goal.title}: {_format_money(goal.saved_amount)} saved of "
        f"{_format_money(goal.target_amount)} ({goal.progress:.0f}%)"
        for goal in goals
    ]
    return {
        "reply": (
            f"You have {_format_money(saved_total)} recorded toward "
            f"{len(goals)} savings goal{'s' if len(goals) != 1 else ''}:\n"
            + "\n".join(lines)
        ),
        "data": {
            "saved_total": str(saved_total),
            "goals": [
                {
                    "id": goal.pk,
                    "title": goal.title,
                    "saved": str(goal.saved_amount),
                    "target": str(goal.target_amount),
                    "progress": goal.progress,
                }
                for goal in goals
            ],
        },
    }


def expense_summary_response(intent: str, text: str) -> dict[str, Any]:
    today = timezone.localdate()
    start, end, label = _period_label(text, today)
    if start is None and end is None and intent in {
        "daily_summary", "monthly_summary", "yearly_summary",
    }:
        start, end, label = _period_for(intent, today)
    queryset = _transactions().filter(transaction_type="expense")
    dated_expenses = _dated_queryset(queryset, start, end)
    expenses = _sum_amounts(dated_expenses)
    income = _sum_amounts(
        _dated_queryset(
            _transactions().filter(transaction_type="income"),
            start,
            end,
        )
    )
    return {
        "reply": (
            f"**Expense Summary · {label}**\n"
            f"Your expenses for {label} total {_format_money(expenses)}.\n"
            f"Income recorded: {_format_money(income)}\n"
            f"Net cash flow: {_format_money(income - expenses)}"
        ),
        "data": {
            "period": label,
            "expenses": str(expenses),
            "income": str(income),
            "net_cash_flow": str(income - expenses),
        },
    }


def category_summary_response(
    text: str,
    context_text: str = "",
) -> dict[str, Any]:
    today = timezone.localdate()
    start, end, label = _period_label(text, today)
    if start is None and end is None and re.search(
        r"\b(?:too much|overspending|over budget)\b", text.casefold()
    ):
        start, end, label = _period_for("monthly_summary", today)
    queryset = _dated_queryset(
        _transactions().filter(transaction_type="expense"),
        start,
        end,
    )
    categories = list(Category.objects.filter(category_type="expense"))
    requested = None
    normalized = f"{context_text} {text}".casefold()

    for category in categories:
        simple_name = re.sub(r"[^a-z0-9 ]", " ", category.name.casefold())
        tokens = [token for token in simple_name.split() if token not in {"and"}]
        if tokens and all(token in normalized for token in tokens):
            requested = category
            break

    if requested is None:
        prediction = predict_category(text)
        if prediction["confidence"] >= 0.99:
            requested = next(
                (
                    category for category in categories
                    if category.name.casefold() == str(prediction["label"]).casefold()
                ),
                None,
            )

    if requested is not None:
        total = _sum_amounts(queryset.filter(category=requested))
        reply = (
            f"Your recorded spending in {requested.name} for {label} "
            f"is {_format_money(total)}."
        )
        budget_details = None
        if label == today.strftime("%B %Y"):
            budget = _budgets().filter(
                category=requested,
                month=today.month,
                year=today.year,
            ).first()
            if budget:
                remaining = budget.amount - total
                budget_details = {
                    "limit": str(budget.amount),
                    "spent": str(total),
                    "remaining": str(remaining),
                }
                if remaining < 0:
                    reply += (
                        f" This is {_format_money(abs(remaining))} over your "
                        f"{_format_money(budget.amount)} category budget."
                    )
                else:
                    reply += (
                        f" {_format_money(remaining)} remains in your "
                        f"{_format_money(budget.amount)} category budget."
                    )
            elif re.search(
                r"\b(?:too much|overspending|over budget)\b",
                text.casefold(),
            ):
                reply += (
                    " You don't have a category budget for this month, "
                    "so I can't compare the spending with a limit."
                )
        return {
            "reply": reply,
            "data": {
                "category": requested.name,
                "period": label,
                "expenses": str(total),
                "budget": budget_details,
            },
        }

    totals = list(
        queryset.values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")[:5]
    )
    if not totals:
        return {
            "reply": f"There are no recorded expenses for {label}.",
            "data": {"period": label, "categories": []},
        }
    lines = [
        f"{item['category__name']}: {_format_money(item['total'])}"
        for item in totals
    ]
    return {
        "reply": f"Your expense totals by category for {label}:\n" + "\n".join(lines),
        "data": {"period": label, "categories": totals},
    }


def transaction_history_response(query: str) -> dict[str, Any]:
    queryset = _transactions().select_related("category")
    normalized = query.casefold()
    if re.search(r"\bincome\b", normalized) and not re.search(
        r"\bexpenses?\b", normalized
    ):
        queryset = queryset.filter(transaction_type="income")
    elif re.search(r"\bexpenses?\b", normalized) and not re.search(
        r"\bincome\b", normalized
    ):
        queryset = queryset.filter(transaction_type="expense")
    transaction_type = (
        "income"
        if re.search(r"\bincome\b", normalized)
        and not re.search(r"\bexpenses?\b", normalized)
        else "expense"
        if re.search(r"\bexpenses?\b", normalized)
        and not re.search(r"\bincome\b", normalized)
        else None
    )
    if transaction_type:
        matched_category = None
        for category in _available_categories(transaction_type):
            category_terms = re.sub(
                r"[^a-z0-9 ]", " ", category.name.casefold()
            ).split()
            if category_terms and all(term in normalized for term in category_terms):
                matched_category = category
                break
        if matched_category is None:
            predicted_category = _find_category(query, transaction_type)
            predicted_terms = (
                re.sub(r"[^a-z0-9 ]", " ", predicted_category.name.casefold()).split()
                if predicted_category else []
            )
            if predicted_terms and any(term in normalized for term in predicted_terms):
                matched_category = predicted_category
        if matched_category:
            queryset = queryset.filter(category=matched_category)
    payment_method = _extract_explicit_payment_method(query)
    if payment_method:
        queryset = queryset.filter(payment_method=payment_method)
    start, end, _label = _period_label(query, timezone.localdate())
    queryset = _dated_queryset(queryset, start, end)
    explicit_dates = re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", normalized)
    parsed_dates = []
    for raw_date in explicit_dates[:2]:
        try:
            parsed_dates.append(date.fromisoformat(raw_date))
        except ValueError:
            continue
    if len(parsed_dates) == 1:
        queryset = queryset.filter(date=parsed_dates[0])
    elif len(parsed_dates) == 2:
        queryset = queryset.filter(
            date__gte=min(parsed_dates),
            date__lte=max(parsed_dates),
        )
    amount_op_match = re.search(
        r"\b(above|over|more than|greater than|at least|below|under|less than|at most)\b"
        r"\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        normalized,
    )
    if amount_op_match:
        op_phrase = amount_op_match.group(1)
        try:
            threshold = Decimal(amount_op_match.group(2).replace(",", ""))
        except InvalidOperation:
            threshold = None
        if threshold is not None:
            if op_phrase in {"above", "over", "more than", "greater than"}:
                queryset = queryset.filter(amount__gt=threshold)
            elif op_phrase == "at least":
                queryset = queryset.filter(amount__gte=threshold)
            elif op_phrase in {"below", "under", "less than"}:
                queryset = queryset.filter(amount__lt=threshold)
            elif op_phrase == "at most":
                queryset = queryset.filter(amount__lte=threshold)
    elif re.search(r"\b(?:amount|worth|costing)\b|₹|\b(?:inr|rs\.?)\b", normalized):
        amount = extract_amount(query)
        if amount is not None:
            queryset = queryset.filter(amount=amount)
    count_match = re.search(r"\b(?:last|latest|recent)\s+(\d{1,2})\b", normalized)
    if count_match:
        limit = max(1, min(int(count_match.group(1)), 50))
    elif re.search(r"\ball\b", normalized):
        limit = 50
    else:
        limit = 8
    transactions = queryset.order_by(
        "-date", "-created_at", "-id"
    )[:limit]
    records = list(transactions)
    if not records:
        kind = (
            "income records"
            if "income" in normalized and "expense" not in normalized
            else "expense records"
            if "expense" in normalized and "income" not in normalized
            else "transactions"
        )
        return {
            "reply": f"There are no recorded {kind} yet.",
            "data": {"transactions": []},
        }

    lines = [
        f"- {item.date:%d %b %Y} · {item.transaction_type.title()} · "
        f"{item.category.name} · {_format_money(item.amount)} · {item.description}"
        for item in records
    ]
    return {
        "reply": "**Recent transactions**\n" + "\n".join(lines),
        "data": {
            "transactions": [
                {
                    "date": item.date.isoformat(),
                    "type": item.transaction_type,
                    "category": item.category.name,
                    "amount": str(item.amount),
                    "description": item.description,
                    "payment_method": item.payment_method,
                    "id": item.pk,
                }
                for item in records
            ]
        },
    }


def payment_analysis_response() -> dict[str, Any]:
    totals = list(
        _transactions().filter(transaction_type="expense")
        .values("payment_method")
        .annotate(total=Sum("amount"))
        .order_by("-total")
    )
    if not totals:
        return {
            "reply": "There are no recorded expenses to compare by payment method.",
            "data": {"payment_methods": []},
        }
    labels = dict(Transaction.PAYMENT_METHODS)
    lines = [
        f"{labels.get(item['payment_method'], item['payment_method'])}: "
        f"{_format_money(item['total'])}"
        for item in totals
    ]
    return {
        "reply": "Expense totals by payment method:\n" + "\n".join(lines),
        "data": {
            "payment_methods": [
                {
                    "method": item["payment_method"],
                    "label": labels.get(item["payment_method"], item["payment_method"]),
                    "total": str(item["total"]),
                }
                for item in totals
            ]
        },
    }


def _detect_possible_recurring() -> list[dict[str, Any]]:
    expenses = list(
        _transactions()
        .filter(transaction_type="expense")
        .select_related("category")
        .order_by("date", "id")
    )
    groups: dict[tuple[str, str], list[Transaction]] = {}
    for item in expenses:
        key = (item.category.name, item.description.strip().casefold())
        groups.setdefault(key, []).append(item)

    candidates: list[dict[str, Any]] = []
    for (cat_name, _desc_key), items in groups.items():
        distinct_months = {(item.date.year, item.date.month) for item in items}
        if len(distinct_months) < 2:
            continue
        amounts = [item.amount for item in items]
        avg_amount = sum(amounts, Decimal("0.00")) / Decimal(len(amounts))
        if avg_amount <= 0:
            continue
        max_dev = max(abs(a - avg_amount) for a in amounts)
        if max_dev <= avg_amount * Decimal("0.15"):
            candidates.append({
                "category": cat_name,
                "description": items[-1].description,
                "average_amount": str(avg_amount.quantize(Decimal("0.01"))),
                "occurrences": len(items),
                "months": len(distinct_months),
            })
    return candidates[:5]


def recurring_expenses_response() -> dict[str, Any]:
    records = list(
        _recurring_expenses().filter(active=True)
        .select_related("category")
        .order_by("next_date", "title")
    )
    possible = _detect_possible_recurring()
    if not records and not possible:
        return {
            "reply": "No active recurring transactions are recorded.",
            "data": {"recurring_expenses": [], "possible_recurring": []},
        }
    lines = [
        f"{item.transaction_type.title()} · {item.title} · "
        f"{_format_money(item.amount)} · "
        f"{item.category.name} · {item.get_frequency_display()} · "
        f"next {item.next_date:%d %b %Y}"
        for item in records
    ]
    reply_parts = []
    if lines:
        reply_parts.append("Your active recurring transactions:\n" + "\n".join(lines))
    else:
        reply_parts.append("No active recurring schedules are configured.")
    if possible:
        possible_lines = [
            f"- {p['description']} ({p['category']}): ~{_format_money(Decimal(p['average_amount']))} across {p['months']} months"
            for p in possible
        ]
        reply_parts.append(
            "Possible recurring patterns detected in your history:\n" + "\n".join(possible_lines)
        )
    return {
        "reply": "\n\n".join(reply_parts),
        "data": {
            "recurring_expenses": [
                {
                    "id": item.pk,
                    "title": item.title,
                    "type": item.transaction_type,
                    "amount": str(item.amount),
                    "category": item.category.name,
                    "frequency": item.frequency,
                    "next_date": item.next_date.isoformat(),
                }
                for item in records
            ],
            "possible_recurring": possible,
        },
    }


def expense_forecast_response() -> dict[str, Any]:
    monthly_rows = list(
        _transactions()
        .filter(transaction_type="expense")
        .values("date__year", "date__month")
        .annotate(total=Sum("amount"))
        .order_by("date__year", "date__month")
    )
    if len(monthly_rows) < 2:
        return {
            "reply": (
                f"I need at least 2 months of recorded expenses to estimate next month's spending; "
                f"currently you have {len(monthly_rows)} month(s) recorded."
            ),
            "data": {"eligible": False, "months_recorded": len(monthly_rows)},
        }

    recent = monthly_rows[-6:]
    totals = [row["total"] for row in recent]
    avg_expense = (sum(totals, Decimal("0.00")) / Decimal(len(totals))).quantize(Decimal("0.01"))
    last_month_total = totals[-1]
    trend_note = (
        "higher than" if avg_expense > last_month_total
        else "lower than" if avg_expense < last_month_total
        else "equal to"
    )
    return {
        "reply": (
            f"**Expense Estimate for Next Month**\n"
            f"Estimated monthly spending: {_format_money(avg_expense)} "
            f"(based on your last {len(recent)} recorded months; {trend_note} your latest month of "
            f"{_format_money(last_month_total)}).\n"
            "Note: This is an estimate from past recorded expenses, not a guaranteed future outcome."
        ),
        "data": {
            "eligible": True,
            "estimated_amount": str(avg_expense),
            "months_used": len(recent),
            "is_estimate": True,
        },
    }


def saving_suggestions_response(query: str, intent: str) -> dict[str, Any]:
    result = retrieve(query, top_k=3)
    if not result["context"]:
        return {
            "reply": (
                "I couldn't find a matching note in the local finance knowledge "
                "base. Try asking about budgeting, saving, debt, or emergency funds."
            ),
            "sources": [],
        }

    context = result["context"][:1100].strip()
    source_text = ", ".join(result["sources"])
    disclaimer = (
        " These are general educational ideas, not personalized financial advice."
    )
    heading = "From the local saving guide" if intent == "saving_tips" else "From the local finance guide"
    personalization = ""
    if intent == "saving_tips":
        today = timezone.localdate()
        month_start = today.replace(day=1)
        monthly_expenses = _transactions().filter(
            transaction_type="expense",
            date__gte=month_start,
            date__lt=today + timedelta(days=1),
        )
        top_categories = list(
            monthly_expenses.values("category__name")
            .annotate(total=Sum("amount"))
            .order_by("-total")[:3]
        )
        if top_categories:
            top = top_categories[0]
            personalization = (
                f"Your highest recorded expense category this month is "
                f"**{top['category__name']} — {_format_money(top['total'])}**."
            )
            budget = _budgets().filter(
                category__name=top["category__name"],
                category__category_type="expense",
                month=today.month,
                year=today.year,
            ).first()
            if budget:
                remaining = budget.amount - top["total"]
                if remaining < 0:
                    personalization += (
                        f" That is {_format_money(abs(remaining))} above its "
                        f"{_format_money(budget.amount)} budget."
                    )
                else:
                    personalization += (
                        f" {_format_money(remaining)} remains in its "
                        f"{_format_money(budget.amount)} budget."
                    )
            personalization += (
                " Reviewing recent purchases in this category may reveal "
                "a realistic place to adjust, if you choose."
            )
        else:
            personalization = (
                "I don't have recorded expenses for this month yet, so I can't "
                "personalize a savings suggestion from your spending."
            )
    return {
        "reply": (
            f"{personalization}\n\n{heading}:\n{context}\n\n"
            f"Sources: {source_text}.{disclaimer}"
            if personalization
            else f"{heading}:\n{context}\n\nSources: {source_text}.{disclaimer}"
        ),
        "sources": result["sources"],
    }


def budget_recommendations_response(query: str) -> dict[str, Any]:
    result = saving_suggestions_response(query, "budget_advice")
    if result["sources"]:
        result["reply"] = result["reply"].replace(
            "From the local finance guide:",
            "Budget planning notes from the local knowledge base:",
            1,
        )
    return result


def spending_analysis_response() -> dict[str, Any]:
    today = timezone.localdate()
    month_start = today.replace(day=1)
    if month_start.month == 1:
        previous_start = date(month_start.year - 1, 12, 1)
    else:
        previous_start = date(month_start.year, month_start.month - 1, 1)
    current_total = _sum_amounts(
        _transactions().filter(
            transaction_type="expense",
            date__gte=month_start,
            date__lt=today + timedelta(days=1),
        )
    )
    previous_end = date(
        previous_start.year,
        previous_start.month,
        min(today.day, calendar.monthrange(previous_start.year, previous_start.month)[1]),
    ) + timedelta(days=1)
    previous_total = _sum_amounts(
        _transactions().filter(
            transaction_type="expense",
            date__gte=previous_start,
            date__lt=previous_end,
        )
    )
    top = (
        _transactions().filter(
            transaction_type="expense",
            date__gte=month_start,
            date__lt=today + timedelta(days=1),
        )
        .values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total")
        .first()
    )
    category_breakdown = list(
        _transactions().filter(
            transaction_type="expense",
            date__gte=month_start,
            date__lt=today + timedelta(days=1),
        )
        .values("category__name")
        .annotate(total=Sum("amount"))
        .order_by("-total", "category__name")[:5]
    )

    if previous_total:
        change = (current_total - previous_total) * Decimal("100") / previous_total
        comparison = (
            f"You've spent {_format_money(current_total)} this month so far, "
            f"compared with {_format_money(previous_total)} over the same "
            f"days last month "
            f"({change:+.1f}% change)."
        )
    else:
        comparison = (
            f"You've spent {_format_money(current_total)} this month so far. "
            "There is no comparable previous-month spending recorded."
        )
    budget_rows = list(
        _budgets().filter(month=today.month, year=today.year)
        .select_related("category")
        .order_by("category__name")
    )
    if not budget_rows:
        comparison += " No budget is set for this month, so I can't judge this against a limit."
    else:
        budget_lines = []
        for budget in budget_rows:
            spent = current_total
            label = "overall"
            if budget.category_id:
                label = budget.category.name
                spent = _sum_amounts(
                    _transactions().filter(
                        transaction_type="expense",
                        category_id=budget.category_id,
                        date__gte=month_start,
                        date__lt=today + timedelta(days=1),
                    )
                )
            remaining = budget.amount - spent
            if remaining < 0:
                budget_lines.append(
                    f"{label}: {_format_money(abs(remaining))} over its "
                    f"{_format_money(budget.amount)} budget"
                )
            else:
                budget_lines.append(
                    f"{label}: {_format_money(spent)} of "
                    f"{_format_money(budget.amount)} used"
                )
        comparison += "\nBudget check:\n" + "\n".join(budget_lines)
    if top:
        comparison += (
            f"\nYour top recorded category this month is "
            f"{top['category__name']} at {_format_money(top['total'])}."
        )
    return {"reply": comparison, "data": {
        "current_month": str(current_total),
        "previous_month": str(previous_total),
        "top_category": top["category__name"] if top else None,
        "category_breakdown": [
            {
                "name": item["category__name"],
                "total": str(item["total"]),
                "percentage": str(
                    item["total"] * Decimal("100") / current_total
                    if current_total
                    else Decimal("0.00")
                ),
            }
            for item in category_breakdown
        ],
    }}


def anomaly_detection_response() -> dict[str, Any]:
    expenses = list(
        _transactions().filter(transaction_type="expense")
        .select_related("category")
        .order_by("date", "id")
    )
    if len(expenses) < 8:
        return {
            "reply": (
                f"I need at least 8 recorded expenses to compare your own "
                f"spending history; there are {len(expenses)}. A high amount "
                "alone is not evidence of fraud."
            ),
            "data": {"eligible": False, "expense_count": len(expenses)},
        }

    values = [[float(item.amount)] for item in expenses]
    model = IsolationForest(random_state=42, contamination="auto")
    predictions = model.fit_predict(values)
    unusual = [
        item for item, prediction in zip(expenses, predictions)
        if prediction == -1
    ]
    ordered_amounts = sorted(item.amount for item in expenses)
    middle = len(ordered_amounts) // 2
    median_amount = (
        ordered_amounts[middle]
        if len(ordered_amounts) % 2
        else (ordered_amounts[middle - 1] + ordered_amounts[middle]) / 2
    )
    if not unusual:
        reply = (
            "The local outlier check did not flag any recorded expenses. "
            "This is only a statistical screening result, not a guarantee "
            "that every transaction is correct."
        )
    else:
        lines = [
            f"{item.date:%d %b %Y} · {item.category.name} · "
            f"{_format_money(item.amount)} · {item.description}. "
            f"Flagged by the amount-based outlier check at "
            f"{item.amount / median_amount:.1f}× the median recorded expense "
            f"({_format_money(median_amount)})."
            for item in unusual[-5:]
        ]
        reply = (
            "These expenses differed from the amount pattern in your recorded "
            "history and may be worth reviewing:\n"
            + "\n".join(lines)
            + "\nAn outlier is not proof of fraud or an error."
        )
    return {
        "reply": reply,
        "data": {
            "eligible": True,
            "flagged_ids": [item.pk for item in unusual],
        },
    }


def finance_question_response(query: str) -> dict[str, Any]:
    return saving_suggestions_response(query, "finance_question")


def receipt_help_response() -> dict[str, Any]:
    return {
        "reply": (
            "You can attach a JPG, JPEG, PNG, or PDF receipt while adding or "
            "editing an expense on the BudgetBee expense form."
        )
    }


def _receipt_dict(item: Transaction) -> dict[str, Any]:
    receipt_name = item.receipt.name if item.receipt else ""
    suffix = receipt_name.rsplit(".", 1)[-1].lower() if "." in receipt_name else "file"
    return {
        "id": item.pk,
        "transaction_id": item.pk,
        "date": item.date.isoformat(),
        "category": item.category.name,
        "amount": str(item.amount),
        "description": item.description,
        "payment_method": item.payment_method,
        "filename": receipt_name.rsplit("/", 1)[-1],
        "file_type": suffix,
        "view_url": reverse("tracker:receipt_view", args=[item.pk]),
        "download_url": reverse("tracker:receipt_download", args=[item.pk]),
    }


def receipt_request_response(text: str) -> dict[str, Any]:
    normalized = text.casefold()
    records = _transactions().filter(
        transaction_type="expense",
        receipt__isnull=False,
    ).exclude(receipt="").select_related("category").order_by("-date", "-created_at")

    if "previous month" in normalized or "last month" in normalized:
        today = timezone.localdate()
        previous_month_end = today.replace(day=1)
        previous_month_start = (previous_month_end - timedelta(days=32)).replace(day=1)
        records = records.filter(date__gte=previous_month_start, date__lt=previous_month_end)
    else:
        month_names = {name.casefold(): number for number, name in enumerate(calendar.month_name) if name}
        month_names.update({name[:3].casefold(): number for number, name in enumerate(calendar.month_name) if name})
        requested_month = next((number for name, number in month_names.items() if re.search(r"\b" + re.escape(name) + r"\b", normalized)), None)
        if requested_month:
            year_match = re.search(r"\b(20\d{2})\b", normalized)
            year = int(year_match.group(1)) if year_match else timezone.localdate().year
            records = records.filter(date__month=requested_month, date__year=year)

    amount_match = extract_amount(text)
    if amount_match:
        records = records.filter(amount=amount_match)

    category_keywords = [
        "grocery", "groceries", "food", "dining",
        "electric", "electricity", "utility", "utilities",
        "shopping", "shop", "rent", "travel", "transport",
        "entertainment", "subscription", "medical", "health",
    ]
    matching_keyword = next((keyword for keyword in category_keywords if re.search(r"\b" + re.escape(keyword) + r"\w*", normalized)), None)
    if matching_keyword:
        records = records.filter(
            Q(category__name__icontains=matching_keyword)
            | Q(description__icontains=matching_keyword)
        )

    explicit_id = re.search(r"(?:transaction|expense|entry|record)?\s*(?:id\s*)?#?\s*(\d+)\b", normalized)
    if explicit_id:
        records = records.filter(pk=int(explicit_id.group(1)))

    matches = list(records[:25])
    if not matches:
        return {
            "reply": "No matching uploaded bill or receipt was found for those transaction details.",
            "data": {"receipts": []},
        }
    if len(matches) == 1:
        item = matches[0]
        return {
            "reply": f"I found the matching {item.description or 'expense'} receipt.",
            "data": {"receipts": [_receipt_dict(item)]},
            "pending": {"workflow": "receipt_selection", "record_ids": [item.pk]},
        }

    record_ids = [item.pk for item in matches]
    return {
        "reply": "I found several matching receipts. Reply with the number shown below to select one.",
        "data": {"receipts": [_receipt_dict(item) for item in matches]},
        "pending": {"workflow": "receipt_selection", "record_ids": record_ids},
    }


def _available_categories(transaction_type: str) -> list[Category]:
    return list(
        Category.objects.filter(category_type=transaction_type).order_by("name")
    )


def _find_category(text: str, transaction_type: str) -> Category | None:
    category = Category.objects.filter(
        category_type=transaction_type,
        name__iexact=text.strip(),
    ).first()
    if category:
        return category
    prediction = predict_category(text)
    if prediction["confidence"] < 0.99:
        return None
    return Category.objects.filter(
        category_type=transaction_type,
        name__iexact=str(prediction["label"]),
    ).first()


def _extract_explicit_date(text: str) -> date | None:
    normalized = text.casefold().strip()
    today = timezone.localdate()
    if re.search(r"\bday before yesterday\b", normalized):
        return today - timedelta(days=2)
    if re.search(r"\byesterday\b", normalized):
        return today - timedelta(days=1)
    if re.search(r"\btoday\b", normalized):
        return today

    candidates = re.findall(
        r"\b(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|"
        r"\d{1,2}[-/]\d{1,2}[-/](?:20)?\d{2}|"
        r"\d{1,2}\s+[a-zA-Z]{3,9}\s+20\d{2}|"
        r"[a-zA-Z]{3,9}\s+\d{1,2},?\s+20\d{2})\b",
        text,
    )
    for candidate in candidates:
        for date_format in (
            "%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y",
            "%d-%m-%y", "%d/%m/%y", "%d %B %Y", "%d %b %Y",
            "%B %d %Y", "%B %d, %Y", "%b %d %Y", "%b %d, %Y",
        ):
            try:
                return datetime.strptime(candidate, date_format).date()
            except ValueError:
                continue
    return None


def _extract_explicit_payment_method(text: str) -> str | None:
    normalized = text.casefold()
    methods = (
        ("upi", ("upi", "gpay", "google pay", "phonepe", "paytm")),
        ("cash", ("cash",)),
        ("card", ("credit card", "debit card", "card")),
        ("bank", ("bank transfer", "net banking", "bank")),
        ("other", ("other",)),
    )
    for method, words in methods:
        if any(re.search(rf"\b{re.escape(word)}\b", normalized) for word in words):
            return method
    return None


def _first_missing(pending: dict[str, Any]) -> str | None:
    for field in ("amount", "category_id", "date", "payment_method"):
        if pending.get(field) is None:
            return field
    if not pending.get("description_answered"):
        return "description"
    return None


def _confirmation(pending: dict[str, Any]) -> dict[str, Any]:
    pending["awaiting_confirmation"] = True
    pending["missing"] = None
    return {
        "reply": (
            "Please confirm your transaction after reviewing these details:\n"
            f"Type: {pending['transaction_type'].title()}\n"
            f"Amount: {_format_money(Decimal(pending['amount']))}\n"
            f"Category: {pending['category_name']}\n"
            f"Description: {pending['description'] or 'None'}\n"
            f"Date: {pending['date']}\n"
            f"Payment method: {pending['payment_method']}\n\n"
            "Reply YES to save, say `edit amount to 500` (or another field) "
            "to make a change, or CANCEL to discard it."
        ),
        "pending": pending,
        "confirmation_required": True,
        "confirmation_type": "create",
        "data": {
            "transaction_preview": {
                "mode": "create",
                "transaction_type": pending["transaction_type"],
                "amount": pending["amount"],
                "category": pending["category_name"],
                "date": pending["date"],
                "payment_method": pending["payment_method"],
                "description": pending["description"] or pending["category_name"],
            }
        },
    }


def _continue_proposal(pending: dict[str, Any]) -> dict[str, Any]:
    if pending.get("missing") == "amount":
        return {
            "reply": "What amount should I record? Enter a positive amount, such as ₹500.",
            "pending": pending,
        }
    if pending.get("missing") == "category_id":
        categories = _available_categories(pending["transaction_type"])
        if not categories:
            return {
                "reply": (
                    "There are no available categories for that transaction type. "
                    "Run `python manage.py seed_default_categories` and try again."
                ),
                "pending": None,
            }
        return {
            "reply": (
                "Which existing category should I use? Choose one: "
                + ", ".join(category.name for category in categories)
            ),
            "pending": pending,
        }
    if pending.get("missing") == "date":
        return {
            "reply": (
                "What date was this transaction? You can say today, yesterday, "
                "or enter a date such as 2026-12-07."
            ),
            "pending": pending,
        }
    if pending.get("missing") == "payment_method":
        return {
            "reply": "Which payment method did you use: cash, UPI, card, bank transfer, or other?",
            "pending": pending,
        }
    if pending.get("missing") == "description":
        return {
            "reply": (
                "Would you like to add a description? Enter one, or type "
                "skip to leave it blank."
            ),
            "pending": pending,
        }
    return _confirmation(pending)


def _new_proposal(text: str, transaction_type: str) -> dict[str, Any]:
    amount = extract_amount(text)
    try:
        category_prediction = predict_category(text)
    except FileNotFoundError:
        category_prediction = {"label": "", "confidence": 0.0}
    category = None
    if category_prediction["confidence"] >= 0.99:
        category = Category.objects.filter(
            category_type=transaction_type,
            name__iexact=str(category_prediction["label"]),
        ).first()

    explicit_description = re.search(
        r"\b(?:description|note)\s*(?::|is)?\s*(.+)$",
        text,
        flags=re.I,
    )
    pending = {
        "transaction_type": transaction_type,
        "amount": str(amount) if amount is not None else None,
        "category_id": category.pk if category else None,
        "category_name": category.name if category else None,
        "description": (
            explicit_description.group(1).strip()[:255]
            if explicit_description else None
        ),
        "description_answered": bool(
            explicit_description and explicit_description.group(1).strip()
        ),
        "date": (
            explicit_date.isoformat()
            if (explicit_date := _extract_explicit_date(text)) else None
        ),
        "payment_method": _extract_explicit_payment_method(text),
        "missing": None,
        "awaiting_confirmation": False,
    }
    if amount is not None and amount > MAX_TRANSACTION_AMOUNT:
        pending["amount"] = None
    pending["missing"] = _first_missing(pending)
    return _continue_proposal(pending)


def add_income_response(text: str) -> dict[str, Any]:
    return _new_proposal(text, "income")


def add_expense_response(text: str) -> dict[str, Any]:
    return _new_proposal(text, "expense")


def _save_pending_transaction(pending: dict[str, Any]) -> dict[str, Any]:
    try:
        amount = Decimal(str(pending["amount"]))
        category_id = int(pending["category_id"])
        transaction_date = date.fromisoformat(str(pending["date"]))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return {
            "reply": "Those transaction details are incomplete. Please start the entry again.",
            "pending": None,
        }

    transaction_type = pending.get("transaction_type")
    if (
        transaction_type not in {"income", "expense"}
        or not amount.is_finite()
        or amount <= 0
        or amount > MAX_TRANSACTION_AMOUNT
        or amount.as_tuple().exponent < -2
    ):
        return {
            "reply": "The amount or transaction type is invalid. No transaction was saved.",
            "pending": None,
        }

    category = Category.objects.filter(
        pk=category_id,
        category_type=transaction_type,
    ).first()
    if category is None:
        return {
            "reply": "That category is no longer available. No transaction was saved.",
            "pending": None,
        }

    payment_method = pending.get("payment_method")
    if payment_method not in PAYMENT_METHODS:
        payment_method = "other"
    description = str(pending.get("description") or "").strip()
    if not description:
        description = category.name

    try:
        with transaction.atomic():
            existing = _transactions().filter(
                transaction_type=transaction_type,
                amount=amount,
                category=category,
                description=description,
                date=transaction_date,
                payment_method=payment_method,
            ).first()
            if existing:
                return {
                    "reply": (
                        "This matches an existing transaction "
                        f"({_format_money(existing.amount)} on "
                        f"{existing.date:%d %b %Y}); I did not add a duplicate."
                    ),
                    "pending": None,
                    "duplicate": True,
                    "transaction_id": existing.pk,
                }
            saved_transaction = Transaction.objects.create(
                user=_current_user(),
                transaction_type=transaction_type,
                amount=amount,
                category=category,
                description=description,
                date=transaction_date,
                payment_method=payment_method,
                notes="Added using Cashly after user confirmation.",
            )
    except ValidationError as error:
        return {
            "reply": (
                "BudgetBee rejected those transaction details, so nothing was "
                f"saved: {error.messages[0]}"
            ),
            "pending": None,
        }

    return {
        "reply": (
            f"Saved your {saved_transaction.transaction_type} of "
            f"{_format_money(saved_transaction.amount)} under {category.name}."
        ),
        "pending": None,
        "saved": True,
        "transaction_id": saved_transaction.pk,
    }


def _handle_pending(text: str, pending: dict[str, Any]) -> dict[str, Any]:
    if pending.get("workflow") == "receipt_selection":
        record_ids = pending.get("record_ids", [])
        normalized = text.casefold().strip()
        selected = None
        if normalized.isdigit():
            position = int(normalized)
            if 1 <= position <= len(record_ids):
                selected = _transactions().select_related("category").filter(
                    pk=record_ids[position - 1],
                    receipt__isnull=False,
                ).exclude(receipt="").first()
        elif re.search(r"\b(?:download|open|show|view)\b.*\b(?:it|that|the same|previous|latest)\b|\b(?:download|open|show|view)\s+(?:it|that)\b", normalized):
            selected = _transactions().select_related("category").filter(
                pk=record_ids[0],
                receipt__isnull=False,
            ).exclude(receipt="").first()
            if selected:
                if re.search(r"\bdownload\b", normalized):
                    return {
                        "reply": "Use the download control below to download the selected receipt.",
                        "data": {"receipts": [_receipt_dict(selected)]},
                        "pending": pending,
                    }
        if selected:
            return {
                "reply": f"I found the matching {selected.description or 'expense'} receipt.",
                "data": {"receipts": [_receipt_dict(selected)]},
                "pending": {"workflow": "receipt_selection", "record_ids": [selected.pk]},
            }
        return {
            "reply": "Please reply with the number of the receipt you want.",
            "pending": pending,
        }
    if pending.get("workflow"):
        return _handle_entity_pending(text, pending)

    normalized = text.casefold().strip()
    if normalized in NO_WORDS or re.search(r"\b(cancel|never mind|discard)\b", normalized):
        return {"reply": "Canceled. I did not save that transaction.", "pending": None}

    edit_match = re.fullmatch(
        r"(?:edit|change|update)\s+"
        r"(amount|category|source|date|payment method|method|description)"
        r"(?:\s+to)?(?:\s+(.+))?",
        text.strip(),
        flags=re.I,
    )
    if edit_match:
        field = {
            "category": "category_id",
            "source": "category_id",
            "method": "payment_method",
        }.get(edit_match.group(1).casefold(), edit_match.group(1).casefold())
        value = (edit_match.group(2) or "").strip()
        if not value:
            pending["awaiting_confirmation"] = False
            pending["missing"] = field
            return _continue_proposal(pending)
        error = _set_pending_field(pending, field, value)
        if error:
            return {
                "reply": error,
                "pending": pending,
                "confirmation_required": bool(pending.get("awaiting_confirmation")),
            }
        pending["missing"] = _first_missing(pending)
        if pending["missing"]:
            pending["awaiting_confirmation"] = False
            return _continue_proposal(pending)
        return _confirmation(pending)

    if normalized in {"edit", "change", "update", "edit details"}:
        return {
            "reply": (
                "Which detail would you like to change? For example, say "
                "`edit amount to 750`, `edit date to 2026-12-07`, or "
                "`edit payment method to cash`."
            ),
            "pending": pending,
            "confirmation_required": bool(pending.get("awaiting_confirmation")),
        }

    if pending.get("awaiting_confirmation"):
        if normalized in YES_WORDS or re.fullmatch(r"(?:yes|confirm|save)(?: please)?[.! ]*", normalized):
            return _save_pending_transaction(pending)
        return {
            "reply": "Reply YES to save the proposed transaction, or CANCEL to discard it.",
            "pending": pending,
            "confirmation_required": True,
        }

    error = _set_pending_field(pending, pending.get("missing"), text)
    if error:
        return {"reply": error, "pending": pending}
    pending["missing"] = _first_missing(pending)
    return _continue_proposal(pending)


def _set_pending_field(
    pending: dict[str, Any],
    field: str | None,
    value: str,
) -> str | None:
    if field == "amount":
        amount = extract_amount(value)
        if amount is None or amount > MAX_TRANSACTION_AMOUNT:
            return "Please enter a valid positive amount, such as ₹500. Nothing has been saved."
        pending["amount"] = str(amount)
    elif field == "category_id":
        category = _find_category(value, pending["transaction_type"])
        if category is None:
            categories = _available_categories(pending["transaction_type"])
            if not categories:
                return "No categories are available for this transaction type. Nothing has been saved."
            return "Please choose an existing category: " + ", ".join(
                item.name for item in categories
            )
        pending["category_id"] = category.pk
        pending["category_name"] = category.name
    elif field == "date":
        transaction_date = _extract_explicit_date(value)
        if transaction_date is None:
            return "Please enter a valid date, such as today, yesterday, or 2026-12-07."
        pending["date"] = transaction_date.isoformat()
    elif field == "payment_method":
        payment_method = _extract_explicit_payment_method(value)
        if payment_method is None:
            return "Choose cash, UPI, card, bank transfer, or other."
        pending["payment_method"] = payment_method
    elif field == "description":
        if value.casefold().strip(" .!?") in {"skip", "none", "no description"}:
            pending["description"] = ""
        elif len(value.strip()) > 255:
            return "Please keep the description to 255 characters or fewer."
        else:
            pending["description"] = value.strip()
        pending["description_answered"] = True
    return None


_WORKFLOW_FIELDS = {
    "budget_create": ("amount", "category", "month", "year"),
    "goal_create": ("title", "target_amount", "saved_amount", "target_date"),
    "recurring_create": (
        "transaction_type", "title", "amount", "category_id",
        "frequency", "next_date", "payment_method",
    ),
}

_WORKFLOW_PROMPTS = {
    "amount": "What monthly budget limit should I set?",
    "category": "Which expense category is this for? Choose an existing category, or say overall.",
    "month": "Which month should this budget cover? You can say a month name or number.",
    "year": "Which year should this budget cover?",
    "title": "What should I call this?",
    "target_amount": "What is the savings target amount?",
    "saved_amount": "How much have you already saved toward it? Enter 0 if none.",
    "target_date": "What is the target date? Enter a date or say skip.",
    "category_id": "Which existing expense category should I use?",
    "transaction_type": "Is this recurring income or a recurring expense?",
    "frequency": "How often does it recur: daily, weekly, monthly, or yearly?",
    "next_date": "What date is the next payment due?",
    "payment_method": "Which payment method is used: cash, UPI, card, bank transfer, or other?",
}


def _begin_workflow(workflow: str) -> dict[str, Any]:
    pending = {
        "workflow": workflow,
        "values": {},
        "missing": _WORKFLOW_FIELDS[workflow][0],
        "awaiting_confirmation": False,
    }
    return {
        "reply": _WORKFLOW_PROMPTS[pending["missing"]],
        "pending": pending,
    }


def _parse_workflow_value(
    workflow: str,
    field: str,
    text: str,
    transaction_type: str | None = None,
):
    value = text.strip()
    normalized = value.casefold()
    if field in {"amount", "target_amount", "saved_amount"}:
        amount = extract_amount(value)
        if amount is None or amount.as_tuple().exponent < -2:
            return None, "Enter a valid amount with no more than two decimal places."
        if field == "saved_amount" and amount < 0:
            return None, "Saved amount cannot be negative."
        return amount, None
    if field == "category":
        if normalized in {"overall", "all", "general"}:
            return None, None
        category = _find_category(value, "expense")
        if category is None:
            names = [item.name for item in _available_categories("expense")]
            return None, "Choose an existing expense category" + (
                ": " + ", ".join(names) if names else "."
            )
        return category.pk, None
    if field == "category_id":
        category = _find_category(value, transaction_type or "expense")
        if category is None:
            label = "income" if transaction_type == "income" else "expense"
            return None, f"Choose an existing {label} category."
        return category.pk, None
    if field == "transaction_type":
        if normalized in {"income", "salary", "earnings"}:
            return "income", None
        if normalized in {"expense", "spending", "bill", "payment"}:
            return "expense", None
        return None, "Choose income or expense."
    if field == "month":
        if normalized in {"this month", "current month"}:
            return timezone.localdate().month, None
        if value.isdigit() and 1 <= int(value) <= 12:
            return int(value), None
        for month_number in range(1, 13):
            if normalized in {
                calendar.month_name[month_number].casefold(),
                calendar.month_abbr[month_number].casefold(),
            }:
                return month_number, None
        return None, "Enter a month name or a number from 1 to 12."
    if field == "year":
        if value.isdigit() and 1900 <= int(value) <= 2100:
            return int(value), None
        return None, "Enter a year from 1900 to 2100."
    if field == "title":
        if not value or len(value) > 150:
            return None, "Enter a name between 1 and 150 characters."
        return value, None
    if field == "target_date":
        if normalized in {"skip", "none", "no date"}:
            return None, None
        parsed_date = _extract_explicit_date(value)
        if parsed_date is None:
            return None, "Enter a valid date, such as 2026-12-31, or say skip."
        return parsed_date.isoformat(), None
    if field == "next_date":
        parsed_date = _extract_explicit_date(value)
        if parsed_date is None:
            return None, "Enter a valid date, such as 2026-12-31."
        return parsed_date.isoformat(), None
    if field == "frequency":
        frequency = normalized.rstrip("s")
        if frequency in {"weekly", "monthly", "yearly"}:
            return frequency, None
        if normalized in {"annual", "annually", "every year"}:
            return "yearly", None
        if normalized in {"day", "daily", "every day"}:
            return "daily", None
        return None, "Choose daily, weekly, monthly, or yearly."
    if field == "payment_method":
        method = _extract_explicit_payment_method(value)
        if method is None:
            return None, "Choose cash, UPI, card, bank transfer, or other."
        return method, None
    return None, "That detail isn't valid."


def _workflow_summary(pending: dict[str, Any]) -> str:
    values = pending["values"]
    workflow = pending["workflow"]
    if workflow == "budget_create":
        category = (
            Category.objects.filter(pk=values["category"]).first()
            if values.get("category") else None
        )
        return (
            "Budget confirmation\n"
            f"Category: {category.name if category else 'Overall'}\n"
            f"Limit: {_format_money(values['amount'])}\n"
            f"Period: {calendar.month_name[values['month']]} {values['year']}"
        )
    if workflow == "goal_create":
        due_date = values.get("target_date")
        return (
            "Savings goal confirmation\n"
            f"Goal: {values['title']}\n"
            f"Target: {_format_money(values['target_amount'])}\n"
            f"Already saved: {_format_money(values['saved_amount'])}\n"
            f"Target date: {due_date or 'Not set'}"
        )
    category = Category.objects.filter(pk=values["category_id"]).first()
    return (
        "Recurring transaction confirmation\n"
        f"Name: {values['title']}\n"
        f"Type: {values['transaction_type'].title()}\n"
        f"Amount: {_format_money(values['amount'])}\n"
        f"Category: {category.name if category else 'Unavailable'}\n"
        f"Frequency: {values['frequency'].title()}\n"
        f"Next payment: {values['next_date']}\n"
        f"Payment method: {values['payment_method']}"
    )


def _workflow_confirmation(pending: dict[str, Any]) -> dict[str, Any]:
    pending["missing"] = None
    pending["awaiting_confirmation"] = True
    return {
        "reply": _workflow_summary(pending) + "\n\nReply YES to confirm, EDIT to change details, or CANCEL.",
        "pending": pending,
        "confirmation_required": True,
        "confirmation_type": "save",
    }


def _persist_workflow(pending: dict[str, Any]) -> dict[str, Any]:
    values = pending["values"]
    workflow = pending["workflow"]
    try:
        with transaction.atomic():
            if workflow == "budget_create":
                category_id = values.get("category")
                duplicate = _budgets().filter(
                    category_id=category_id,
                    month=values["month"],
                    year=values["year"],
                ).exists()
                if duplicate:
                    return {
                        "reply": (
                            "A budget already exists for that category and period. "
                            "Nothing was created."
                        ),
                        "pending": None,
                    }
                Budget.objects.create(
                    user=_current_user(),
                    category_id=category_id,
                    amount=values["amount"],
                    month=values["month"],
                    year=values["year"],
                )
                label = (
                    Category.objects.get(pk=category_id).name
                    if category_id else "overall"
                )
                return {
                    "reply": (
                        f"Budget saved for {label}: "
                        f"{_format_money(values['amount'])} for "
                        f"{calendar.month_name[values['month']]} {values['year']}."
                    ),
                    "pending": None,
                    "saved": True,
                }
            if workflow == "goal_create":
                if Decimal(values["saved_amount"]) > Decimal(values["target_amount"]):
                    return {
                        "reply": "The saved amount cannot exceed the target. Please edit the details.",
                        "pending": pending,
                    }
                goal = SavingsGoal.objects.create(
                    user=_current_user(),
                    title=values["title"],
                    target_amount=values["target_amount"],
                    saved_amount=values["saved_amount"],
                    target_date=(
                        date.fromisoformat(values["target_date"])
                        if values.get("target_date") else None
                    ),
                )
                return {
                    "reply": f"Savings goal “{goal.title}” saved with a target of {_format_money(goal.target_amount)}.",
                    "pending": None,
                    "saved": True,
                    "goal_id": goal.pk,
                }
            transaction_type = values["transaction_type"]
            category = Category.objects.get(
                pk=values["category_id"],
                category_type=transaction_type,
            )
            recurring = RecurringExpense.objects.create(
                user=_current_user(),
                transaction_type=values["transaction_type"],
                title=values["title"],
                amount=values["amount"],
                category=category,
                frequency=values["frequency"],
                next_date=date.fromisoformat(values["next_date"]),
                payment_method=values["payment_method"],
            )
            return {
                "reply": (
                    f"Recurring {recurring.transaction_type} saved: {recurring.title}, "
                    f"{_format_money(recurring.amount)} {recurring.frequency}, "
                    f"next due {recurring.next_date:%d %b %Y}."
                ),
                "pending": None,
                "saved": True,
                "recurring_expense_id": recurring.pk,
            }
    except ValidationError as error:
        return {
            "reply": f"BudgetBee rejected those details; nothing was saved: {error.messages[0]}",
            "pending": None,
        }
    except IntegrityError:
        return {
            "reply": "Those details conflict with an existing BudgetBee record. Nothing was saved.",
            "pending": None,
        }


def _record_summary(item: Transaction) -> str:
    return (
        f"{item.date:%d %b %Y} · {item.transaction_type.title()} · "
        f"{item.category.name} · {_format_money(item.amount)} · {item.description}"
    )


def _begin_record_workflow(
    workflow: str,
    message: str,
) -> dict[str, Any]:
    pending = {
        "workflow": workflow,
        "missing": "record_id",
        "awaiting_confirmation": False,
    }
    match = re.search(
        r"\b(?:transaction|expense|income|entry|record)\s*(?:id\s*)?#?\s*(\d+)\b",
        message,
        re.I,
    )
    if match:
        return _handle_entity_pending(match.group(1), pending)
    normalized = message.casefold()
    edit_target_amount = None
    edit_preset_field = None
    filter_message = message
    if workflow == "transaction_edit":
        to_amount_match = re.search(
            r"\bto\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\b",
            normalized,
        )
        if to_amount_match:
            edit_target_amount = to_amount_match.group(1).replace(",", "")
            edit_preset_field = "amount"
            filter_message = (
                message[: to_amount_match.start()] + " " + message[to_amount_match.end() :]
            ).strip()
        elif re.search(r"\bcategory\b", normalized):
            edit_preset_field = "category"
        elif re.search(r"\bpayment(?:\s+method)?\b", normalized):
            edit_preset_field = "payment_method"
        elif re.search(r"\bdescription\b", normalized):
            edit_preset_field = "description"
        elif re.search(r"\bdate\b", normalized):
            edit_preset_field = "date"

    filter_normalized = filter_message.casefold()
    records = _transactions().select_related("category")
    transaction_type = None
    if re.search(r"\bincome\b", filter_normalized) and not re.search(
        r"\bexpenses?\b", filter_normalized
    ):
        transaction_type = "income"
        records = records.filter(transaction_type=transaction_type)
    elif re.search(r"\bexpenses?\b", filter_normalized) and not re.search(
        r"\bincome\b", filter_normalized
    ):
        transaction_type = "expense"
        records = records.filter(transaction_type=transaction_type)

    has_filter = transaction_type is not None
    if transaction_type:
        category = _find_category(filter_message, transaction_type)
        if category:
            records = records.filter(category=category)
            has_filter = True
    start, end, _label = _period_label(filter_message, timezone.localdate())
    if start is not None or end is not None:
        records = _dated_queryset(records, start, end)
        has_filter = True
    if re.search(r"\b(?:amount|worth|costing)\b|₹|\b(?:inr|rs\.?)\b", filter_normalized):
        amount = extract_amount(filter_message)
        if amount is not None:
            records = records.filter(amount=amount)
            has_filter = True
    payment_method = _extract_explicit_payment_method(filter_message)
    if payment_method:
        records = records.filter(payment_method=payment_method)
        has_filter = True

    def _resolve_record(record_pk: int) -> dict[str, Any]:
        result = _handle_entity_pending(str(record_pk), pending)
        if (
            edit_preset_field
            and result.get("pending")
            and result["pending"].get("missing") == "field"
        ):
            result = _handle_entity_pending(edit_preset_field, result["pending"])
            if (
                edit_target_amount is not None
                and result.get("pending")
                and result["pending"].get("missing") == "value"
            ):
                result = _handle_entity_pending(edit_target_amount, result["pending"])
        return result

    records = list(records.order_by("-date", "-created_at", "-id")[:6])
    if records and re.search(r"\b(?:last|latest|most recent)\b", filter_normalized):
        return _resolve_record(records[0].pk)
    if has_filter and len(records) == 1:
        return _resolve_record(records[0].pk)
    if has_filter and len(records) > 1:
        pending["candidates"] = [item.pk for item in records]
        if edit_preset_field:
            pending["preset_field"] = edit_preset_field
        if edit_target_amount is not None:
            pending["preset_value"] = edit_target_amount
        return {
            "reply": (
                "I found several matching transactions. Reply with the ID "
                "of the one you mean:\n"
                + "\n".join(_record_summary(item) for item in records)
            ),
            "pending": pending,
            "data": {
                "transactions": [
                    {
                        "id": item.pk,
                        "date": item.date.isoformat(),
                        "type": item.transaction_type,
                        "category": item.category.name,
                        "amount": str(item.amount),
                        "description": item.description,
                        "payment_method": item.payment_method,
                    }
                    for item in records
                ]
            },
        }
    if has_filter and not records:
        return {
            "reply": "I couldn't find any matching transactions in your records.",
            "pending": None,
        }
    return {
        "reply": (
            "Which transaction ID should I use? You can find IDs in "
            "“Show my transaction history.”"
        ),
        "pending": pending,
    }


def _begin_entity_delete(entity: str, message: str) -> dict[str, Any]:
    pending = {
        "workflow": "entity_delete",
        "entity": entity,
        "missing": "record_id",
        "awaiting_confirmation": False,
    }
    entity_pattern = {
        "budget": r"budget",
        "goal": r"(?:savings?\s+)?goal",
        "recurring": r"(?:recurring\s+expense|subscription|recurring)",
    }[entity]
    match = re.search(
        rf"\b{entity_pattern}s?\s*(?:id\s*)?#?\s*(\d+)\b",
        message,
        re.I,
    )
    if match:
        return _handle_entity_pending(match.group(1), pending)
    labels = {
        "budget": "budget",
        "goal": "savings goal",
        "recurring": "recurring expense",
    }
    return {
        "reply": (
            f"Which {labels[entity]} ID should I delete? You can find it in "
            f"your {labels[entity]} list."
        ),
        "pending": pending,
    }


def _begin_entity_update(entity: str, message: str) -> dict[str, Any]:
    pending = {
        "workflow": "entity_update",
        "entity": entity,
        "missing": "record_id",
        "awaiting_confirmation": False,
    }
    entity_pattern = {
        "budget": r"budget",
        "goal": r"(?:savings?\s+)?goal",
        "recurring": r"(?:recurring\s+expense|subscription|recurring)",
    }[entity]
    match = re.search(
        rf"\b{entity_pattern}s?\s*(?:id\s*)?#?\s*(\d+)\b",
        message,
        re.I,
    )
    if match:
        return _handle_entity_pending(match.group(1), pending)
    labels = {
        "budget": "budget",
        "goal": "savings goal",
        "recurring": "recurring expense",
    }
    return {
        "reply": (
            f"Which {labels[entity]} ID should I update? You can find it in "
            f"your {labels[entity]} list."
        ),
        "pending": pending,
    }


def _begin_goal_contribution(message: str) -> dict[str, Any]:
    pending = {
        "workflow": "goal_contribution",
        "missing": "goal_id",
        "awaiting_confirmation": False,
    }
    match = re.search(r"\bgoal\s*(?:id\s*)?#?\s*(\d+)\b", message, re.I)
    if match:
        return _handle_entity_pending(match.group(1), pending)
    return {
        "reply": "Which savings goal ID should receive the contribution? Ask to show savings goals to see the IDs.",
        "pending": pending,
    }


def _transaction_preview_dict(item: Transaction, mode: str) -> dict[str, Any]:
    return {
        "id": item.pk,
        "mode": mode,
        "transaction_type": item.transaction_type,
        "amount": str(item.amount),
        "category": item.category.name if item.category_id else "",
        "date": item.date.isoformat(),
        "payment_method": item.payment_method,
        "description": item.description,
    }


def _entity_confirmation(
    pending: dict[str, Any],
    summary: str,
    confirmation_type: str,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    pending["awaiting_confirmation"] = True
    response: dict[str, Any] = {
        "reply": summary + "\n\nReply YES to confirm, EDIT to change details, or CANCEL.",
        "pending": pending,
        "confirmation_required": True,
        "confirmation_type": confirmation_type,
    }
    if data:
        response["data"] = data
    return response


def _handle_entity_pending(text: str, pending: dict[str, Any]) -> dict[str, Any]:
    normalized = text.casefold().strip(" .!?")
    if normalized in NO_WORDS or re.search(r"\b(?:cancel|never mind|discard)\b", normalized):
        return {"reply": "Canceled. No changes were made.", "pending": None}

    workflow = pending["workflow"]
    if workflow == "entity_update":
        entity = pending["entity"]
        item = None
        if pending.get("record_id"):
            item = _entity_records(entity).filter(
                pk=pending["record_id"]
            ).first()
            if item is None:
                return {"reply": "That item no longer exists. No changes were made.", "pending": None}
        else:
            try:
                record_id = int(text.strip().lstrip("#"))
            except ValueError:
                return {"reply": "Enter a valid ID from the relevant list.", "pending": pending}
            item = _entity_records(entity).filter(pk=record_id).first()
            if item is None:
                return {"reply": "I couldn't find that ID. Please try another.", "pending": pending}
            pending["record_id"] = item.pk
            pending["missing"] = "field"
            choices = {
                "budget": "amount, category, month, or year",
                "goal": "title, target amount, or target date",
                "recurring": "title, amount, category, frequency, next date, or payment method",
            }
            return {
                "reply": f"Which detail should I change: {choices[entity]}?",
                "pending": pending,
            }

        if pending.get("awaiting_confirmation"):
            if normalized not in YES_WORDS and not re.fullmatch(r"(?:yes|confirm|save)(?: please)?", normalized):
                return {
                    "reply": "Reply YES to confirm the update, EDIT to choose another detail, or CANCEL.",
                    "pending": pending,
                    "confirmation_required": True,
                    "confirmation_type": "edit",
                }
            field = pending["field"]
            value = pending["new_value"]
            try:
                with transaction.atomic():
                    if entity == "budget":
                        if field == "category":
                            item.category_id = value
                        else:
                            setattr(item, field, value)
                        duplicate = _budgets().filter(
                            category_id=item.category_id,
                            month=item.month,
                            year=item.year,
                        ).exclude(pk=item.pk).exists()
                        if duplicate:
                            return {
                                "reply": "A budget already exists for that category and period. No change was made.",
                                "pending": None,
                            }
                    elif entity == "goal":
                        if field == "target_date":
                            value = date.fromisoformat(value) if value else None
                        setattr(item, field, value)
                        if item.saved_amount > item.target_amount:
                            return {
                                "reply": "The new target is below the amount already saved. No change was made.",
                                "pending": None,
                            }
                    else:
                        if field == "next_date":
                            value = date.fromisoformat(value)
                        setattr(item, field, value)
                        if field == "next_date":
                            item.anchor_day = item.next_date.day
                    item.save()
            except (ValidationError, IntegrityError) as error:
                detail = (
                    error.messages[0]
                    if isinstance(error, ValidationError)
                    else "the update conflicts with an existing record"
                )
                return {
                    "reply": f"BudgetBee rejected the update; no changes were saved: {detail}",
                    "pending": None,
                }
            return {
                "reply": (
                    f"Updated {entity} successfully."
                    if entity == "transaction"
                    else f"Updated {entity} #{item.pk} successfully."
                ),
                "pending": None,
                "updated": True,
                "record_id": item.pk,
            }

        if pending.get("missing") == "field":
            field_aliases = {
                "target amount": "target_amount",
                "target date": "target_date",
                "next date": "next_date",
                "payment method": "payment_method",
            }
            field = field_aliases.get(normalized, normalized)
            choices = {
                "budget": {"amount", "category", "month", "year"},
                "goal": {"title", "target_amount", "target_date"},
                "recurring": {
                    "title", "amount", "category_id", "frequency",
                    "next_date", "payment_method",
                },
            }[entity]
            if entity == "recurring" and field == "category":
                field = "category_id"
            if field not in choices:
                return {
                    "reply": "That field isn't available. Choose one of the listed details.",
                    "pending": pending,
                }
            pending["field"] = field
            pending["missing"] = "value"
            prompts = {
                "amount": "What is the new amount?",
                "category": "Which expense category should I use? Say overall for an overall budget.",
                "category_id": "Which existing expense category should I use?",
                "month": "What month should the budget cover?",
                "year": "What year should the budget cover?",
                "title": "What should the new name be?",
                "target_amount": "What is the new target amount?",
                "target_date": "What is the new target date? Say skip to clear it.",
                "frequency": "Choose daily, weekly, monthly, or yearly.",
                "next_date": "What is the next payment date?",
                "payment_method": "Choose cash, UPI, card, bank transfer, or other.",
            }
            return {"reply": prompts[field], "pending": pending}

        field = pending["field"]
        parser_workflow = {
            "budget": "budget_create",
            "goal": "goal_create",
            "recurring": "recurring_create",
        }[entity]
        parser_field = "category" if entity == "budget" and field == "category" else field
        if field == "target_date" and normalized in {"skip", "none", "no date"}:
            value, error = None, None
        else:
            value, error = _parse_workflow_value(
                parser_workflow,
                parser_field,
                text,
                transaction_type=(
                    item.transaction_type
                    if entity == "recurring"
                    else None
                ),
            )
        if error:
            return {"reply": error, "pending": pending}
        pending["new_value"] = str(value) if isinstance(value, Decimal) else value
        pending["missing"] = None
        pending["awaiting_confirmation"] = True
        current_value = getattr(item, field)
        if field in {"category", "category_id"}:
            current_value = (
                item.category.name if getattr(item, "category_id", None) else "Overall"
            )
            category = Category.objects.filter(pk=value).first() if value else None
            display_value = category.name if category else "Overall"
        else:
            display_value = pending["new_value"] or "Not set"
        return _entity_confirmation(
            pending,
            (
                "Update transaction?\n"
                if entity == "transaction"
                else f"Update {entity} #{item.pk}?\n"
            ) + (
                f"Current {field.replace('_', ' ')}: {current_value}\n"
                f"New {field.replace('_', ' ')}: {display_value}"
            ),
            "edit",
        )

    if workflow == "goal_contribution":
        if not pending.get("goal_id"):
            try:
                goal_id = int(text.strip().lstrip("#"))
            except ValueError:
                return {"reply": "Enter a valid savings goal ID.", "pending": pending}
            goal = _savings_goals().filter(pk=goal_id).first()
            if goal is None:
                return {"reply": "I couldn't find that savings goal. Please try another ID.", "pending": pending}
            pending["goal_id"] = goal.pk
            pending["goal_title"] = goal.title
            pending["old_saved"] = str(goal.saved_amount)
            pending["target_amount"] = str(goal.target_amount)
            pending["missing"] = "amount"
            return {
                "reply": f"How much would you like to add to “{goal.title}”?",
                "pending": pending,
            }
        goal = _savings_goals().filter(pk=pending["goal_id"]).first()
        if goal is None:
            return {"reply": "That savings goal no longer exists. No change was made.", "pending": None}
        if not pending.get("awaiting_confirmation"):
            amount = extract_amount(text)
            if amount is None:
                return {"reply": "Enter a positive contribution amount, such as ₹500.", "pending": pending}
            new_saved = goal.saved_amount + amount
            if new_saved > goal.target_amount:
                remaining = goal.target_amount - goal.saved_amount
                return {
                    "reply": (
                        f"That exceeds the remaining target. You can add up to "
                        f"{_format_money(remaining)} to this goal."
                    ),
                    "pending": pending,
                }
            pending["new_saved"] = str(new_saved)
            return _entity_confirmation(
                pending,
                (
                    f"Savings progress update\nGoal: {goal.title}\n"
                    f"Add: {_format_money(amount)}\n"
                    f"New total: {_format_money(new_saved)} of "
                    f"{_format_money(goal.target_amount)} "
                    f"({new_saved / goal.target_amount * 100:.0f}%)"
                ),
                "save",
            )
        if normalized not in YES_WORDS and not re.fullmatch(r"(?:yes|confirm|save)(?: please)?", normalized):
            return {
                "reply": "Reply YES to update the savings progress, or CANCEL.",
                "pending": pending,
                "confirmation_required": True,
                "confirmation_type": "save",
            }
        new_saved = Decimal(pending["new_saved"])
        if new_saved > goal.target_amount or new_saved < goal.saved_amount:
            return {
                "reply": "The goal changed since the proposal. No update was made; please try again.",
                "pending": None,
            }
        goal.saved_amount = new_saved
        goal.save()
        return {
            "reply": (
                f"Updated “{goal.title}”: {_format_money(goal.saved_amount)} "
                f"of {_format_money(goal.target_amount)} saved "
                f"({goal.progress:.0f}%)."
            ),
            "pending": None,
            "updated": True,
            "goal_id": goal.pk,
        }

    if workflow == "entity_delete":
        entity = pending["entity"]
        if not pending.get("record_id"):
            try:
                record_id = int(text.strip().lstrip("#"))
            except ValueError:
                return {"reply": "Enter a valid ID from the relevant list.", "pending": pending}
            item = _entity_records(entity).filter(pk=record_id).first()
            if item is None:
                return {"reply": "I couldn't find that ID. Please try another.", "pending": pending}
            pending["record_id"] = item.pk
            if entity == "budget":
                category = item.category.name if item.category_id else "Overall"
                summary = (
                    f"Budget #{item.pk} · {category} · "
                    f"{_format_money(item.amount)} · "
                    f"{calendar.month_name[item.month]} {item.year}"
                )
            elif entity == "goal":
                summary = (
                    f"Goal #{item.pk} · {item.title} · "
                    f"{_format_money(item.saved_amount)} saved of "
                    f"{_format_money(item.target_amount)}"
                )
            else:
                summary = (
                    f"Recurring {item.transaction_type} #{item.pk} · {item.title} · "
                    f"{_format_money(item.amount)} · {item.frequency}"
                )
            pending["summary"] = summary
            return _entity_confirmation(
                pending,
                "Delete this item?\n" + summary,
                "delete",
            )
        if not pending.get("awaiting_confirmation"):
            return {"reply": "I couldn't continue that deletion. Please start again.", "pending": None}
        if normalized not in YES_WORDS and not re.fullmatch(r"(?:yes|confirm|delete)(?: please)?", normalized):
            return {
                "reply": "Reply YES to confirm the deletion, or CANCEL.",
                "pending": pending,
                "confirmation_required": True,
                "confirmation_type": "delete",
            }
        deleted_id = pending["record_id"]
        deleted, _ = _entity_records(entity).filter(pk=deleted_id).delete()
        if not deleted:
            return {"reply": "That item no longer exists. Nothing was deleted.", "pending": None}
        return {
            "reply": (
                f"Deleted {entity} from BudgetBee."
                if entity == "transaction"
                else f"Deleted {entity} #{deleted_id} from BudgetBee."
            ),
            "pending": None,
            "deleted": True,
        }

    if workflow in _WORKFLOW_FIELDS:
        if pending.get("awaiting_confirmation"):
            if normalized in {"edit", "change", "update", "edit details"}:
                pending["awaiting_confirmation"] = False
                pending["missing"] = _WORKFLOW_FIELDS[workflow][0]
                pending["values"] = {}
                return {
                    "reply": "Let's start the details again. " + _WORKFLOW_PROMPTS[pending["missing"]],
                    "pending": pending,
                }
            if normalized not in YES_WORDS and not re.fullmatch(r"(?:yes|confirm|save)(?: please)?", normalized):
                return {
                    "reply": "Reply YES to save the details, EDIT to restart them, or CANCEL.",
                    "pending": pending,
                    "confirmation_required": True,
                    "confirmation_type": "save",
                }
            return _persist_workflow(pending)

        field = pending["missing"]
        if field == "target_date" and normalized in {"skip", "none", "no date"}:
            parsed, error = None, None
        elif field == "saved_amount" and normalized in {"skip", "none", "0", "0.00", "₹0"}:
            parsed, error = Decimal("0.00"), None
        else:
            parsed, error = _parse_workflow_value(
                workflow,
                field,
                text,
                transaction_type=pending["values"].get("transaction_type"),
            )
        if error:
            return {"reply": error, "pending": pending}
        pending["values"][field] = str(parsed) if isinstance(parsed, Decimal) else parsed
        remaining = [
            item for item in _WORKFLOW_FIELDS[workflow]
            if item not in pending["values"]
        ]
        if remaining:
            pending["missing"] = remaining[0]
            prompt = _WORKFLOW_PROMPTS[remaining[0]]
            if remaining[0] == "category_id" and workflow == "recurring_create":
                kind = pending["values"]["transaction_type"]
                prompt = f"Which existing {kind} category should I use?"
            return {"reply": prompt, "pending": pending}
        if workflow == "goal_create" and Decimal(pending["values"]["saved_amount"]) > Decimal(pending["values"]["target_amount"]):
            del pending["values"]["saved_amount"]
            pending["missing"] = "saved_amount"
            return {
                "reply": "Saved amount cannot exceed the target. How much have you saved so far?",
                "pending": pending,
            }
        return _workflow_confirmation(pending)

    if workflow in {"transaction_delete", "transaction_edit"}:
        if not pending.get("record_id"):
            try:
                record_id = int(text.strip().lstrip("#"))
            except ValueError:
                return {"reply": "Enter a valid transaction ID from your history.", "pending": pending}
            item = _transactions().select_related("category").filter(pk=record_id).first()
            if item is None:
                return {"reply": "I couldn't find that transaction ID. Please try another ID.", "pending": pending}
            pending["record_id"] = item.pk
            pending["summary"] = _record_summary(item)
            if workflow == "transaction_delete":
                return _entity_confirmation(
                    pending,
                    "Delete this transaction?\n" + pending["summary"],
                    "delete",
                    data={"transaction_preview": _transaction_preview_dict(item, "delete")},
                )
            pending["missing"] = "field"
            preset_field = pending.pop("preset_field", None)
            preset_value = pending.pop("preset_value", None)
            if preset_field:
                res = _handle_entity_pending(preset_field, pending)
                if preset_value is not None and res.get("pending") and res["pending"].get("missing") == "value":
                    res = _handle_entity_pending(preset_value, res["pending"])
                return res
            return {
                "reply": (
                    "Which field should I change: amount, category, description, "
                    "date, or payment method?"
                ),
                "pending": pending,
            }

        item = _transactions().select_related("category").filter(
            pk=pending["record_id"]
        ).first()
        if item is None:
            return {"reply": "That transaction no longer exists. No changes were made.", "pending": None}
        if pending.get("awaiting_confirmation"):
            if normalized not in YES_WORDS and not re.fullmatch(r"(?:yes|confirm|save)(?: please)?", normalized):
                if normalized in {"edit", "change", "update", "edit details"} and workflow == "transaction_edit":
                    pending["awaiting_confirmation"] = False
                    pending["missing"] = "field"
                    pending.pop("new_value", None)
                    return {
                        "reply": "Which field should I change: amount, category, description, date, or payment method?",
                        "pending": pending,
                    }
                return {
                    "reply": "Reply YES to confirm, EDIT to change details, or CANCEL.",
                    "pending": pending,
                    "confirmation_required": True,
                    "confirmation_type": "delete" if workflow == "transaction_delete" else "edit",
                }
            if workflow == "transaction_delete":
                deleted_id = item.pk
                item.delete()
                return {
                    "reply": "Transaction deleted from BudgetBee.",
                    "pending": None,
                    "deleted": True,
                }
            field = pending["field"]
            value = pending["new_value"]
            if field == "amount":
                item.amount = value
            elif field == "category_id":
                item.category_id = value
            elif field == "date":
                item.date = date.fromisoformat(value)
            elif field == "payment_method":
                item.payment_method = value
            elif field == "description":
                item.description = value
            try:
                with transaction.atomic():
                    duplicate = _transactions().filter(
                        transaction_type=item.transaction_type,
                        amount=item.amount,
                        category_id=item.category_id,
                        date=item.date,
                        payment_method=item.payment_method,
                        description=item.description,
                    ).exclude(pk=item.pk).first()
                    if duplicate:
                        return {
                            "reply": (
                                "That would duplicate an existing transaction; "
                                "no change was made."
                            ),
                            "pending": None,
                        }
                    item.save()
            except ValidationError as error:
                return {
                    "reply": f"BudgetBee rejected the change; nothing was updated: {error.messages[0]}",
                    "pending": None,
                }
            return {
                "reply": "Transaction updated successfully:\n" + _record_summary(item),
                "pending": None,
                "updated": True,
                "transaction_id": item.pk,
            }

        if pending.get("missing") == "field":
            field = normalized
            field = {
                "type": "transaction_type",
                "source": "category",
                "method": "payment method",
            }.get(field, field)
            supported = {"amount", "category", "description", "date", "payment method"}
            if field not in supported:
                return {"reply": "Choose amount, category, description, date, or payment method.", "pending": pending}
            pending["field"] = "category_id" if field == "category" else (
                "payment_method" if field == "payment method" else field
            )
            pending["missing"] = "value"
            return {
                "reply": {
                    "amount": "What should the new amount be?",
                    "category_id": "Which existing category should I use?",
                    "description": "What should the new description be?",
                    "date": "What is the new date?",
                    "payment_method": "Choose cash, UPI, card, bank transfer, or other.",
                }[pending["field"]],
                "pending": pending,
            }

        field = pending["field"]
        value: Any
        if field == "amount":
            value, error = _parse_workflow_value("transaction_edit", "amount", text)
        elif field == "category_id":
            value, error = _parse_workflow_value(
                "transaction_edit",
                "category_id",
                text,
                transaction_type=item.transaction_type,
            )
        elif field == "date":
            parsed_date = _extract_explicit_date(text)
            value, error = (parsed_date.isoformat(), None) if parsed_date else (
                None, "Enter a valid date, such as today or 2026-12-31."
            )
        elif field == "payment_method":
            value, error = _parse_workflow_value("transaction_edit", "payment_method", text)
        else:
            value, error = (text.strip(), None) if len(text.strip()) <= 255 else (
                None, "Description must be 255 characters or fewer."
            )
        if error:
            return {"reply": error, "pending": pending}
        pending["new_value"] = str(value) if isinstance(value, Decimal) else value
        pending["missing"] = None
        if field == "amount":
            item.amount = value
        elif field == "category_id":
            category = Category.objects.filter(pk=value).first()
            pending["category_name"] = category.name if category else "Unavailable"
            item.category = category
        elif field == "date":
            item.date = date.fromisoformat(value)
        elif field == "payment_method":
            item.payment_method = value
        else:
            item.description = value
        pending["awaiting_confirmation"] = True
        pending["summary"] = _record_summary(item)
        return _entity_confirmation(
            pending,
            "Update transaction with these details?\n" + pending["summary"],
            "edit",
            data={"transaction_preview": _transaction_preview_dict(item, "edit")},
        )

    return {"reply": "I couldn't continue that request. Please start again.", "pending": None}


def _process_message(
    text: str,
    pending: dict[str, Any] | None = None,
    conversation_history: list[str] | None = None,
) -> dict[str, Any]:
    if pending:
        return _handle_pending(text, pending)

    contextual_intent = None
    context_text = ""
    if conversation_history and re.match(
        r"^(?:and\b|what about\b|how about\b|then\b|same for\b)",
        text.casefold().strip(),
    ) and re.search(
        r"\b(?:today|yesterday|this week|last week|previous week|past week|"
        r"this month|last month|previous month|this year|last year)\b",
        text.casefold(),
    ):
        for previous_message in reversed(conversation_history):
            previous_intent = predict_intent(previous_message)["label"]
            if previous_intent in {
                "income_summary",
                "category_summary",
                "daily_summary",
                "weekly_summary",
                "monthly_summary",
                "yearly_summary",
                "spending_summary",
                "spending_analysis",
            }:
                context_text = previous_message
                if previous_intent == "income_summary":
                    contextual_intent = "income_summary"
                elif previous_intent == "category_summary":
                    contextual_intent = "category_summary"
                elif previous_intent == "spending_analysis":
                    contextual_intent = "spending_analysis"
                else:
                    contextual_intent = "spending_summary"
                break

    intent_result = (
        {"label": contextual_intent, "confidence": 1.0}
        if contextual_intent
        else predict_intent(text)
    )
    intent = str(intent_result["label"])
    confidence = float(intent_result["confidence"])
    if confidence < 0.22:
        return {
            "reply": (
                "I’m not sure what you mean. You can ask about your balance, "
                "expenses, budgets, or tell me about an income or expense."
            )
        }

    if intent == "greeting":
        return greeting_response()
    if intent == "goodbye":
        return {"reply": "Goodbye! Your recorded transactions remain in BudgetBee."}
    if intent == "help":
        return {
            "reply": (
                "**Cashly can help with**\n"
                "- Add income or expenses, then review and confirm\n"
                "- Edit or delete transactions by the ID in transaction history\n"
                "- Check balances, daily/weekly/monthly/yearly reports, and category or payment analysis\n"
                "- Create and review budgets and savings goals; record goal contributions\n"
                "- Add, list, or delete recurring expenses\n"
                "- Review spending patterns and locally sourced financial tips"
            )
        }
    if intent == "balance":
        return balance_response()
    if intent == "payment_analysis":
        return payment_analysis_response()
    if intent == "recurring_expenses":
        return recurring_expenses_response()
    if intent == "delete_budget":
        return _begin_entity_delete("budget", text)
    if intent == "delete_savings_goal":
        return _begin_entity_delete("goal", text)
    if intent == "delete_recurring_expense":
        return _begin_entity_delete("recurring", text)
    if intent == "edit_budget":
        return _begin_entity_update("budget", text)
    if intent == "edit_savings_goal":
        return _begin_entity_update("goal", text)
    if intent == "edit_recurring_expense":
        return _begin_entity_update("recurring", text)
    if intent == "add_budget":
        return _begin_workflow("budget_create")
    if intent == "add_savings_goal":
        return _begin_workflow("goal_create")
    if intent == "goal_contribution":
        return _begin_goal_contribution(text)
    if intent == "add_recurring_expense":
        return _begin_workflow("recurring_create")
    if intent == "edit_transaction":
        return _begin_record_workflow("transaction_edit", text)
    if intent == "delete_transaction":
        return _begin_record_workflow("transaction_delete", text)
    if intent == "income_summary":
        return income_summary_response(text)
    if intent == "net_savings_summary":
        return net_savings_response(text)
    if intent == "budgets_summary":
        return budgets_response()
    if intent == "savings_summary":
        return savings_summary_response()
    if intent in {
        "daily_summary", "weekly_summary", "monthly_summary",
        "yearly_summary", "spending_summary",
    }:
        return expense_summary_response(intent, text)
    if intent == "category_summary":
        return category_summary_response(text, context_text)
    if intent == "transaction_history":
        return transaction_history_response(text)
    if intent == "saving_tips":
        return saving_suggestions_response(text, intent)
    if intent == "budget_advice":
        return budget_recommendations_response(text)
    if intent == "spending_analysis":
        return spending_analysis_response()
    if intent == "expense_forecast":
        return expense_forecast_response()
    if intent == "anomaly_check":
        return anomaly_detection_response()
    if intent == "finance_question":
        return finance_question_response(text)
    if intent == "receipt_help":
        return receipt_help_response()
    if intent == "receipt_request":
        return receipt_request_response(text)
    if intent == "add_income":
        return add_income_response(text)
    if intent == "add_expense":
        return add_expense_response(text)

    return {
        "reply": (
            "I couldn't confidently identify that request. Please rephrase it "
            "or ask for help to see what I can do."
        )
    }


def process_message(
    text: str,
    pending: dict[str, Any] | None = None,
    conversation_history: list[str] | None = None,
    user=None,
) -> dict[str, Any]:
    if user is None or not getattr(user, "is_authenticated", False):
        return {
            "reply": "Please sign in to access your personal finance records and Cashly actions."
        }
    token = _CURRENT_USER.set(user)
    try:
        return _process_message(
            text,
            pending,
            conversation_history=conversation_history,
        )
    finally:
        _CURRENT_USER.reset(token)
