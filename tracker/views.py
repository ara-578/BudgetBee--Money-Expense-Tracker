import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import mimetypes
import os
from django.db import models
from django.http import FileResponse, Http404
from django.conf import settings
from django.views.decorators.http import require_POST

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.contrib.auth.decorators import login_required
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.forms import PasswordChangeForm
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.core.paginator import Paginator

from .models import Transaction, Category, Budget,SavingsGoal, UserProfile
from .forms import (
    BudgetBeeRegistrationForm,
    TransactionForm,
    BudgetForm,
    SavingsGoalForm,
    UserProfileEditForm,
    ProfileDetailsForm,
    ProfilePreferencesForm,
    AccountDeleteForm,
)
from .templatetags.money import indian_format





import json

from decimal import Decimal
from django.db.models import Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import Transaction, Category, ChatMessage

from .services.ml_predictor import (
    predict_intent,
    predict_category
)

from .services.entity_extractor import (
    extract_amount,
    extract_date,
    extract_payment_method
)
from .services.finance_scope import (
    budgets_for,
    savings_goals_for,
    transactions_for,
)
from .services.exports import csv_response, pdf_response


class BudgetBeeLoginForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update({
            "autocomplete": "username",
            "autocapitalize": "none",
            "spellcheck": "false",
            "placeholder": "Enter your username",
        })
        self.fields["password"].widget.attrs.update({
            "autocomplete": "current-password",
            "placeholder": "Enter your password",
        })


class BudgetBeeLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = BudgetBeeLoginForm


def register(request):
    if request.user.is_authenticated:
        return redirect("tracker:home")

    if request.method == "POST":
        form = BudgetBeeRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            auth_login(request, user)
            return redirect("tracker:home")
    else:
        form = BudgetBeeRegistrationForm()

    return render(request, "registration/register.html", {"form": form})


@login_required
def profile(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    today = timezone.localdate()
    income = (
        transactions_for(request.user).filter(transaction_type="income")
        .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )
    expenses = (
        transactions_for(request.user).filter(transaction_type="expense")
        .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )
    currency_symbols = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}
    currency_symbol = currency_symbols.get(profile.currency, profile.currency)
    if profile.currency == "INR":
        income_display = f"{currency_symbol}{indian_format(income)}"
        expenses_display = f"{currency_symbol}{indian_format(expenses)}"
        balance_display = f"{currency_symbol}{indian_format(income - expenses)}"
    else:
        income_display = f"{currency_symbol}{income:,.2f}"
        expenses_display = f"{currency_symbol}{expenses:,.2f}"
        balance_display = f"{currency_symbol}{(income - expenses):,.2f}"
    context = {
        "profile": profile,
        "profile_income": income,
        "profile_expenses": expenses,
        "profile_balance": income - expenses,
        "profile_income_display": income_display,
        "profile_expenses_display": expenses_display,
        "profile_balance_display": balance_display,
        "active_budgets": budgets_for(request.user).filter(
            year=today.year,
            month=today.month,
        ).count(),
        "active_goals": savings_goals_for(request.user).filter(
            saved_amount__lt=models.F("target_amount")
        ).count(),
    }
    return render(request, "tracker/profile.html", context)


@login_required
def profile_edit(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    if request.method == "POST":
        user_form = UserProfileEditForm(request.POST, instance=request.user)
        profile_form = ProfileDetailsForm(
            request.POST,
            request.FILES,
            instance=profile,
        )
        if user_form.is_valid() and profile_form.is_valid():
            old_avatar = profile.avatar.name if profile.avatar else ""
            user_form.save()
            profile_form.save()
            new_avatar = profile.avatar.name if profile.avatar else ""
            if old_avatar and old_avatar != new_avatar:
                old_path = os.path.join(settings.MEDIA_ROOT, old_avatar)
                if os.path.isfile(old_path):
                    try:
                        os.remove(old_path)
                    except PermissionError:
                        profile.avatar.storage.delete(old_avatar)
            messages.success(request, "Your profile changes were saved.")
            return redirect("tracker:profile")
    else:
        user_form = UserProfileEditForm(instance=request.user)
        profile_form = ProfileDetailsForm(instance=profile)
    return render(request, "tracker/profile_edit.html", {
        "profile": profile,
        "user_form": user_form,
        "profile_form": profile_form,
    })


@login_required
@require_POST
def profile_avatar_remove(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    if profile.avatar:
        avatar_name = profile.avatar.name
        avatar_storage = profile.avatar.storage
        profile.avatar = None
        profile.save(update_fields=["avatar"])
        avatar_path = os.path.join(settings.MEDIA_ROOT, avatar_name)
        if os.path.isfile(avatar_path):
            try:
                os.remove(avatar_path)
            except PermissionError:
                avatar_storage.delete(avatar_name)
    messages.success(request, "Profile photo removed.")
    return redirect("tracker:profile_edit")


@login_required
def profile_avatar(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    if not profile.avatar:
        raise Http404
    try:
        avatar_file = profile.avatar.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type = mimetypes.guess_type(profile.avatar.name)[0] or "application/octet-stream"
    return FileResponse(avatar_file, content_type=content_type)


@login_required
def profile_security(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    password_form = PasswordChangeForm(request.user)
    for password_field in ("old_password", "new_password1", "new_password2"):
        password_form.fields[password_field].widget.attrs.update({
            "class": "form-control",
            "autocomplete": "current-password" if password_field == "old_password" else "new-password",
        })
    password_form.fields["old_password"].widget.attrs["placeholder"] = "Enter your current password"
    password_form.fields["new_password1"].widget.attrs["placeholder"] = "Create a strong new password"
    password_form.fields["new_password2"].widget.attrs["placeholder"] = "Re-enter your new password"
    if request.method == "POST":
        password_form = PasswordChangeForm(request.user, request.POST)
        for password_field in ("old_password", "new_password1", "new_password2"):
            password_form.fields[password_field].widget.attrs.update({
                "class": "form-control",
                "autocomplete": "current-password" if password_field == "old_password" else "new-password",
            })
        password_form.fields["old_password"].widget.attrs["placeholder"] = "Enter your current password"
        password_form.fields["new_password1"].widget.attrs["placeholder"] = "Create a strong new password"
        password_form.fields["new_password2"].widget.attrs["placeholder"] = "Re-enter your new password"
        if password_form.is_valid():
            user = password_form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Your password was changed successfully.")
            return redirect("tracker:profile_security")
    return render(request, "tracker/profile_security.html", {
        "profile": profile,
        "password_form": password_form,
    })


@login_required
@require_POST
def profile_theme(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    try:
        data = json.loads(request.body.decode("utf-8"))
        theme = data.get("theme")
    except (UnicodeDecodeError, json.JSONDecodeError):
        theme = request.POST.get("theme")
    if theme not in {"dark", "light"}:
        return JsonResponse({"error": "Invalid theme."}, status=400)
    profile.theme = theme
    profile.save(update_fields=["theme"])
    return JsonResponse({"theme": theme})


@login_required
def profile_preferences(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    if request.method == "POST":
        form = ProfilePreferencesForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, "Account preferences saved.")
            return redirect("tracker:profile_preferences")
    else:
        form = ProfilePreferencesForm(instance=profile)
    return render(request, "tracker/profile_preferences.html", {
        "profile": profile,
        "preferences_form": form,
    })


@login_required
def profile_delete(request):
    profile = UserProfile.objects.get_or_create(user=request.user)[0]
    form = AccountDeleteForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            password = form.cleaned_data["password"]
            if not request.user.check_password(password):
                form.add_error("password", "The password is incorrect.")
            else:
                user = request.user
                receipt_names = list(
                    transactions_for(user)
                    .exclude(receipt="")
                    .exclude(receipt__isnull=True)
                    .values_list("receipt", flat=True)
                )
                if profile.avatar:
                    avatar_path = os.path.join(settings.MEDIA_ROOT, profile.avatar.name)
                    if os.path.isfile(avatar_path):
                        os.remove(avatar_path)
                auth_logout(request)
                user.delete()
                for receipt_name in receipt_names:
                    receipt_path = os.path.join(settings.MEDIA_ROOT, receipt_name)
                    if os.path.isfile(receipt_path):
                        os.remove(receipt_path)
                return redirect("tracker:welcome")
    return render(request, "tracker/profile_delete.html", {
        "profile": profile,
        "delete_form": form,
    })



def welcome(request):
    today = timezone.localdate()
    month_totals = transactions_for(request.user).filter(
        date__year=today.year,
        date__month=today.month,
    ).aggregate(
        income=Sum("amount", filter=Q(transaction_type="income")),
        expenses=Sum("amount", filter=Q(transaction_type="expense")),
    )
    monthly_income = month_totals["income"] or Decimal("0.00")
    monthly_expenses = month_totals["expenses"] or Decimal("0.00")
    monthly_savings = monthly_income - monthly_expenses
    income_spent_percentage = (
        (monthly_expenses * Decimal("100") / monthly_income).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        if monthly_income
        else Decimal("0.00")
    )

    if today.month == 1:
        previous_month = date(today.year - 1, 12, 1)
    else:
        previous_month = date(today.year, today.month - 1, 1)
    previous_month_expenses = (
        transactions_for(request.user).filter(
            transaction_type="expense",
            date__year=previous_month.year,
            date__month=previous_month.month,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    expense_change_percentage = (
        ((monthly_expenses - previous_month_expenses)
         * Decimal("100") / previous_month_expenses).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        if previous_month_expenses
        else None
    )

    month_points = []
    for months_ago in range(5, -1, -1):
        month_index = today.year * 12 + today.month - 1 - months_ago
        year, zero_based_month = divmod(month_index, 12)
        month_points.append({
            "year": year,
            "month": zero_based_month + 1,
            "label": date(year, zero_based_month + 1, 1).strftime("%b"),
            "income": Decimal("0.00"),
            "expenses": Decimal("0.00"),
        })

    chart_start = date(month_points[0]["year"], month_points[0]["month"], 1)
    chart_totals = (
        transactions_for(request.user).filter(date__gte=chart_start, date__lte=today)
        .values("date__year", "date__month")
        .annotate(
            income=Sum("amount", filter=Q(transaction_type="income")),
            expenses=Sum("amount", filter=Q(transaction_type="expense")),
        )
    )
    totals_by_month = {
        (row["date__year"], row["date__month"]): row
        for row in chart_totals
    }

    for point in month_points:
        totals = totals_by_month.get((point["year"], point["month"]), {})
        point["income"] = totals.get("income") or Decimal("0.00")
        point["expenses"] = totals.get("expenses") or Decimal("0.00")

    chart_maximum = max(
        (max(point["income"], point["expenses"]) for point in month_points),
        default=Decimal("0.00"),
    )
    for point in month_points:
        point["income_height"] = (
            float(point["income"] / chart_maximum * 100)
            if chart_maximum
            else 0
        )
        point["expenses_height"] = (
            float(point["expenses"] / chart_maximum * 100)
            if chart_maximum
            else 0
        )

    monthly_budget = budgets_for(request.user).filter(
        category__isnull=True,
        year=today.year,
        month=today.month,
    ).first()
    budget_progress = (
        min(float(monthly_expenses / monthly_budget.amount * 100), 100)
        if monthly_budget
        else 0
    )

    return render(request, "tracker/welcome.html", {
        "current_month_label": today.strftime("%B %Y"),
        "monthly_income": monthly_income,
        "monthly_expenses": monthly_expenses,
        "monthly_savings": monthly_savings,
        "income_spent_percentage": income_spent_percentage,
        "previous_month_expenses": previous_month_expenses,
        "expense_change_percentage": expense_change_percentage,
        "monthly_chart": month_points,
        "chart_has_data": chart_maximum > 0,
        "monthly_budget": monthly_budget,
        "budget_progress": budget_progress,
        "budget_remaining": (
            monthly_budget.amount - monthly_expenses
            if monthly_budget
            else None
        ),
    })


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

@login_required
def home(request):

    today = timezone.localdate()
    month_points = []
    for months_ago in range(5, -1, -1):
        month_index = today.year * 12 + today.month - 1 - months_ago
        year, zero_based_month = divmod(month_index, 12)
        month_points.append({
            "year": year,
            "month": zero_based_month + 1,
            "label": date(year, zero_based_month + 1, 1).strftime("%b"),
            "income": Decimal("0.00"),
            "expenses": Decimal("0.00"),
        })

    chart_start = date(month_points[0]["year"], month_points[0]["month"], 1)
    chart_totals = (
        transactions_for(request.user).filter(date__gte=chart_start, date__lte=today)
        .values("date__year", "date__month")
        .annotate(
            income=Sum(
                "amount",
                filter=Q(transaction_type="income"),
            ),
            expenses=Sum(
                "amount",
                filter=Q(transaction_type="expense"),
            ),
        )
    )
    totals_by_month = {
        (row["date__year"], row["date__month"]): row
        for row in chart_totals
    }

    for point in month_points:
        totals = totals_by_month.get((point["year"], point["month"]), {})
        point["income"] = totals.get("income") or Decimal("0.00")
        point["expenses"] = totals.get("expenses") or Decimal("0.00")

    chart_maximum = max(
        (max(point["income"], point["expenses"]) for point in month_points),
        default=Decimal("0.00"),
    )
    for point in month_points:
        point["income_height"] = (
            float(point["income"] / chart_maximum * 100)
            if chart_maximum
            else 0
        )
        point["expenses_height"] = (
            float(point["expenses"] / chart_maximum * 100)
            if chart_maximum
            else 0
        )

    total_income = (
        transactions_for(request.user).filter(transaction_type="income")
        .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )

    total_expenses = (
        transactions_for(request.user).filter(transaction_type="expense")
        .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )

    monthly_income = (
        transactions_for(request.user).filter(
            transaction_type="income",
            date__year=today.year,
            date__month=today.month,
        )
        .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )

    monthly_expenses = (
        transactions_for(request.user).filter(
            transaction_type="expense",
            date__year=today.year,
            date__month=today.month,
        )
        .aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )

    balance = total_income - total_expenses
    monthly_savings = monthly_income - monthly_expenses
    income_spent_percentage = (
        (monthly_expenses * Decimal("100") / monthly_income).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        if monthly_income
        else Decimal("0.00")
    )

    if today.month == 1:
        previous_month = date(today.year - 1, 12, 1)
    else:
        previous_month = date(today.year, today.month - 1, 1)
    previous_month_expenses = (
        transactions_for(request.user).filter(
            transaction_type="expense",
            date__year=previous_month.year,
            date__month=previous_month.month,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    expense_change = monthly_expenses - previous_month_expenses
    expense_change_percentage = (
        (expense_change * Decimal("100") / previous_month_expenses).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        if previous_month_expenses
        else None
    )

    monthly_budget = budgets_for(request.user).filter(
        category__isnull=True,
        year=today.year,
        month=today.month,
    ).first()
    budget_usage = (
        min(float(monthly_expenses / monthly_budget.amount * 100), 100)
        if monthly_budget
        else None
    )

    expense_categories = list(
        transactions_for(request.user).filter(
            transaction_type="expense",
            date__year=today.year,
            date__month=today.month,
        ).values("category__name").annotate(
            total=Sum("amount")
        ).order_by("-total")[:5]
    )

    recent_transactions = (
        transactions_for(request.user).select_related("category")[:5]
    )

    context = {
        "total_income": total_income,
        "total_expenses": total_expenses,
        "balance": balance,
        "monthly_income": monthly_income,
        "monthly_expenses": monthly_expenses,
        "monthly_savings": monthly_savings,
        "income_spent_percentage": income_spent_percentage,
        "expense_change": expense_change,
        "expense_change_percentage": expense_change_percentage,
        "monthly_budget": monthly_budget,
        "budget_usage": budget_usage,
        "expense_categories": expense_categories,
        "recent_transactions": recent_transactions,
        "monthly_chart": month_points,
        "chart_has_data": chart_maximum > 0,
    }

    return render(request, "tracker/home.html", context)


# --------------------------------------------------
# ADD INCOME
# --------------------------------------------------

@login_required
def add_income(request):

    if request.method == "POST":

        form = TransactionForm(
            request.POST,
            request.FILES,
            transaction_type="income"
        )

        if form.is_valid():

            transaction = form.save(commit=False)
            transaction.transaction_type = "income"
            transaction.user = request.user
            transaction.save()

            messages.success(request, "Income added successfully!")

            return redirect("tracker:transactions")

    else:

        form = TransactionForm(transaction_type="income")

    return render(request, "tracker/transaction_form.html", {
        "form": form,
        "page_title": "Add Income",
        "transaction_type": "income",
    })


# --------------------------------------------------
# ADD EXPENSE
# --------------------------------------------------

@login_required
def add_expense(request):

    if request.method == "POST":

        form = TransactionForm(
            request.POST,
            request.FILES,
            transaction_type="expense"
        )

        if form.is_valid():

            transaction = form.save(commit=False)
            transaction.transaction_type = "expense"
            transaction.user = request.user
            transaction.save()

            messages.success(request, "Expense added successfully!")

            return redirect("tracker:transactions")

    else:

        form = TransactionForm(transaction_type="expense")

    return render(request, "tracker/transaction_form.html", {
        "form": form,
        "page_title": "Add Expense",
        "transaction_type": "expense",
    })


# --------------------------------------------------
# TRANSACTION HISTORY + SEARCH + FILTERS
# --------------------------------------------------

@login_required
def transactions(request):

    transaction_list = transactions_for(request.user).select_related("category")

    search_query = request.GET.get("q", "").strip()
    transaction_type = request.GET.get("type", "")
    category_id = request.GET.get("category", "")
    payment_method = request.GET.get("payment_method", "")
    start_date = request.GET.get("start_date", "")
    end_date = request.GET.get("end_date", "")
    month = request.GET.get("month", "")
    year = request.GET.get("year", "")

    if search_query:
        search_filters = (
            Q(description__icontains=search_query) |
            Q(notes__icontains=search_query) |
            Q(category__name__icontains=search_query)
        )
        try:
            search_amount = Decimal(search_query.replace(",", "").replace("₹", "").strip())
            if search_amount.is_finite() and search_amount > 0:
                search_filters |= Q(amount=search_amount)
        except InvalidOperation:
            pass
        transaction_list = transaction_list.filter(search_filters)

    if transaction_type in ["income", "expense"]:
        transaction_list = transaction_list.filter(
            transaction_type=transaction_type
        )
    elif transaction_type:
        messages.error(request, "Choose a valid transaction type.")
        transaction_type = ""

    if category_id:
        try:
            category_number = int(category_id)
            if not 0 < category_number <= 9223372036854775807:
                raise ValueError
            category_id = str(category_number)
            transaction_list = transaction_list.filter(category_id=category_id)
        except ValueError:
            messages.error(request, "Choose a valid category.")
            category_id = ""

    if payment_method:
        valid_payment_methods = {
            value for value, _label in Transaction.PAYMENT_METHODS
        }
        if payment_method in valid_payment_methods:
            transaction_list = transaction_list.filter(
                payment_method=payment_method
            )
        else:
            messages.error(request, "Choose a valid payment method.")
            payment_method = ""

    parsed_start_date = None
    parsed_end_date = None
    if start_date:
        try:
            parsed_start_date = date.fromisoformat(start_date)
            start_date = parsed_start_date.isoformat()
        except ValueError:
            messages.error(request, "Invalid start date.")
            start_date = ""

    if end_date:
        try:
            parsed_end_date = date.fromisoformat(end_date)
            end_date = parsed_end_date.isoformat()
        except ValueError:
            messages.error(request, "Invalid end date.")
            end_date = ""

    if (
        parsed_start_date
        and parsed_end_date
        and parsed_start_date > parsed_end_date
    ):
        messages.error(request, "The start date must be on or before the end date.")
        start_date = ""
        end_date = ""
        parsed_start_date = None
        parsed_end_date = None

    if parsed_start_date:
        transaction_list = transaction_list.filter(date__gte=parsed_start_date)
    if parsed_end_date:
        transaction_list = transaction_list.filter(date__lte=parsed_end_date)

    if month:
        try:
            month_number = int(month)
            if 1 <= month_number <= 12:
                transaction_list = transaction_list.filter(
                    date__month=month_number
                )
                month = str(month_number)
            else:
                messages.error(request, "Invalid month.")
                month = ""
        except ValueError:
            messages.error(request, "Invalid month.")
            month = ""

    if year:
        try:
            year_number = int(year)
            if 1900 <= year_number <= 2100:
                transaction_list = transaction_list.filter(
                    date__year=year_number
                )
                year = str(year_number)
            else:
                messages.error(request, "Invalid year.")
                year = ""
        except ValueError:
            messages.error(request, "Invalid year.")
            year = ""

    transaction_list = transaction_list.order_by("-date", "-created_at")

    paginator = Paginator(transaction_list, 10)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)
    query_params = request.GET.copy()
    query_params.pop("page", None)

    categories = Category.objects.order_by("name")

    context = {
        "page_obj": page_obj,
        "query_params": query_params,
        "categories": categories,
        "payment_methods": Transaction.PAYMENT_METHODS,
        "search_query": search_query,
        "selected_type": transaction_type,
        "selected_category": category_id,
        "selected_payment_method": payment_method,
        "start_date": start_date,
        "end_date": end_date,
        "selected_month": month,
        "selected_year": year,
    }

    return render(request, "tracker/transaction_list.html", context)


@login_required
def export_transactions(request):
    export_format = request.GET.get("format", "csv").lower()
    start = request.GET.get("start", "").strip()
    end = request.GET.get("end", "").strip()
    queryset = transactions_for(request.user).select_related("category")

    try:
        if start:
            queryset = queryset.filter(date__gte=date.fromisoformat(start))
        if end:
            queryset = queryset.filter(date__lte=date.fromisoformat(end))
    except ValueError:
        messages.warning(request, "Invalid date range. Exporting all transactions.")
        queryset = transactions_for(request.user).select_related("category")

    period_label = (
        f"Date range: {start or 'first'} to {end or 'latest'}"
        if start or end
        else "All recorded transactions"
    )
    filename = f"budgetbee-{start or 'all'}-{end or 'latest'}"
    if export_format == "pdf":
        return pdf_response(queryset, filename + ".pdf", period_label)
    return csv_response(queryset, filename + ".csv")


# --------------------------------------------------
# EDIT TRANSACTION
# --------------------------------------------------

@login_required
def edit_transaction(request, pk):

    transaction = get_object_or_404(transactions_for(request.user), pk=pk)

    if request.method == "POST":
        old_receipt_name = transaction.receipt.name if transaction.receipt else ""

        form = TransactionForm(
            request.POST,
            request.FILES,
            instance=transaction,
            transaction_type=transaction.transaction_type
        )

        if form.is_valid():
            form.save()
            new_receipt_name = transaction.receipt.name if transaction.receipt else ""
            if old_receipt_name and old_receipt_name != new_receipt_name:
                _delete_orphaned_receipt(old_receipt_name)

            messages.success(request, "Transaction updated successfully!")

            return redirect("tracker:transactions")

    else:

        form = TransactionForm(
            instance=transaction,
            transaction_type=transaction.transaction_type
        )

    context = {
        "form": form,
        "page_title": "Edit Transaction",
        "transaction_type": transaction.transaction_type,
        "transaction": transaction,
    }

    return render(request, "tracker/transaction_form.html", context)


# --------------------------------------------------
@login_required
def bills_receipts(request):
    receipt_transactions = (
        transactions_for(request.user)
        .filter(transaction_type="expense")
        .exclude(receipt="")
        .exclude(receipt__isnull=True)
        .select_related("category")
        .order_by("-date", "-created_at")
    )
    expense_transactions = (
        transactions_for(request.user)
        .filter(transaction_type="expense")
        .select_related("category")
        .order_by("-date", "-created_at")
    )

    search_query = request.GET.get("q", "").strip()
    month = request.GET.get("month", "")
    year = request.GET.get("year", "")
    category_id = request.GET.get("category", "")
    file_type = request.GET.get("file_type", "")
    amount = request.GET.get("amount", "")
    show_all = request.GET.get("show", "") == "all"
    show_without_receipts = request.GET.get("show", "") == "without_receipts"

    base_transactions = expense_transactions if show_without_receipts or show_all else receipt_transactions
    if show_without_receipts:
        base_transactions = base_transactions.filter(Q(receipt="") | Q(receipt__isnull=True))

    if search_query:
        base_transactions = base_transactions.filter(
            Q(description__icontains=search_query)
            | Q(receipt__icontains=search_query)
            | Q(category__name__icontains=search_query)
        )
    if month:
        try:
            base_transactions = base_transactions.filter(date__month=int(month))
        except (TypeError, ValueError):
            month = ""
    if year:
        try:
            base_transactions = base_transactions.filter(date__year=int(year))
        except (TypeError, ValueError):
            year = ""
    if category_id:
        try:
            base_transactions = base_transactions.filter(category_id=int(category_id))
        except (TypeError, ValueError):
            category_id = ""
    if amount:
        try:
            base_transactions = base_transactions.filter(amount=Decimal(amount.replace("₹", "").replace(",", "").strip()))
        except (InvalidOperation, AttributeError):
            amount = ""
    if file_type:
        suffix_filters = {
            "pdf": "pdf",
            "jpg": "jpg",
            "jpeg": "jpeg",
            "png": "png",
            "webp": "webp",
        }
        suffix = suffix_filters.get(file_type.lower())
        if suffix:
            base_transactions = base_transactions.filter(receipt__iendswith="." + suffix)
        else:
            file_type = ""

    page_obj = Paginator(base_transactions, 12).get_page(request.GET.get("page"))
    return render(request, "tracker/bills_receipts.html", {
        "page_obj": page_obj,
        "categories": Category.objects.filter(category_type="expense").order_by("name"),
        "search_query": search_query,
        "selected_month": month,
        "selected_year": year,
        "selected_category": category_id,
        "selected_file_type": file_type,
        "amount": amount,
        "show_all": show_all,
        "show_without_receipts": show_without_receipts,
        "receipt_count": receipt_transactions.count(),
        "expense_count": expense_transactions.count(),
    })


# DELETE TRANSACTION
# --------------------------------------------------

@login_required
def delete_transaction(request, pk):

    transaction = get_object_or_404(transactions_for(request.user), pk=pk)

    if request.method == "POST":
        receipt_name = transaction.receipt.name if transaction.receipt else ""
        transaction.delete()
        if receipt_name:
            _delete_orphaned_receipt(receipt_name)

        messages.success(request, "Transaction deleted successfully!")

        return redirect("tracker:transactions")

    return render(request, "tracker/transaction_confirm_delete.html", {
        "transaction": transaction,
    })


def _delete_orphaned_receipt(receipt_name):
    if not receipt_name:
        return
    if Transaction.objects.filter(receipt=receipt_name).exists():
        return
    receipt_path = os.path.join(settings.MEDIA_ROOT, receipt_name)
    if os.path.isfile(receipt_path):
        os.remove(receipt_path)


def _owned_receipt_transaction(request, pk):
    transaction = get_object_or_404(
        transactions_for(request.user).select_related("category"),
        pk=pk,
        transaction_type="expense",
        receipt__isnull=False,
    )
    if not transaction.receipt:
        raise Http404
    return transaction


@login_required
def receipt_view(request, pk):
    transaction = _owned_receipt_transaction(request, pk)
    try:
        receipt_file = transaction.receipt.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type = mimetypes.guess_type(transaction.receipt.name)[0]
    if not content_type:
        content_type = "application/octet-stream"
    return FileResponse(receipt_file, content_type=content_type, filename=os.path.basename(transaction.receipt.name))


@login_required
def receipt_download(request, pk):
    transaction = _owned_receipt_transaction(request, pk)
    try:
        receipt_file = transaction.receipt.open("rb")
    except (FileNotFoundError, OSError):
        raise Http404
    content_type = mimetypes.guess_type(transaction.receipt.name)[0] or "application/octet-stream"
    return FileResponse(
        receipt_file,
        as_attachment=True,
        filename=os.path.basename(transaction.receipt.name),
        content_type=content_type,
    )


@require_POST
@login_required
def receipt_delete(request, pk):
    transaction = _owned_receipt_transaction(request, pk)
    receipt_name = transaction.receipt.name
    transaction.receipt = None
    transaction.save(update_fields=["receipt"])
    _delete_orphaned_receipt(receipt_name)
    messages.success(request, "Receipt removed successfully.")
    return redirect("tracker:bills_receipts")


def _percentage(part, total):
    if not total:
        return Decimal("0.00")
    return (part * Decimal("100") / total).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def _month_to_month_expense_insight(selected_year, today, user):
    if selected_year != today.year or today.month == 1 or today.day < 7:
        return None

    current_month_start = today.replace(day=1)
    previous_month_end = current_month_start - timedelta(days=1)
    if today.day > previous_month_end.day:
        return None

    previous_month_start = previous_month_end.replace(day=1)
    current_period = transactions_for(user).filter(
        transaction_type="expense",
        date__gte=current_month_start,
        date__lte=today,
    ).aggregate(total=Sum("amount"), count=Count("pk"))
    previous_period = transactions_for(user).filter(
        transaction_type="expense",
        date__gte=previous_month_start,
        date__lte=previous_month_start.replace(day=today.day),
    ).aggregate(total=Sum("amount"), count=Count("pk"))

    if not current_period["count"] or not previous_period["count"]:
        return None

    current_total = current_period["total"] or Decimal("0.00")
    previous_total = previous_period["total"] or Decimal("0.00")
    difference = current_total - previous_total
    if difference > 0:
        relationship = "higher than"
    elif difference < 0:
        relationship = "lower than"
    else:
        relationship = "the same as"

    return {
        "kind": "neutral",
        "title": "Monthly spending observation",
        "has_comparison": True,
        "detail": (
            f"Recorded expenses in the first {today.day} days of "
            f"{calendar.month_name[today.month]} were {relationship} "
            f"the same period in "
            f"{calendar.month_name[previous_month_start.month]}."
        ),
        "amount": current_total,
        "comparison_amount": previous_total,
        "difference": abs(difference),
        "comparison_percentage": _percentage(
            abs(difference),
            previous_total,
        ),
        "trend": relationship,
    }


@login_required
def analytics(request):
    today = timezone.localdate()
    current_year = today.year
    years_with_data = {
        year
        for year in transactions_for(request.user).order_by()
        .values_list("date__year", flat=True)
        .distinct()
        if year is not None
    }
    available_years = sorted(
        years_with_data | {current_year},
        reverse=True,
    )

    selected_year = current_year
    requested_year = request.GET.get("year", "").strip()
    if requested_year:
        try:
            year_number = int(requested_year)
        except ValueError:
            year_number = None

        if year_number in available_years:
            selected_year = year_number
        else:
            messages.warning(
                request,
                "Choose a year with recorded transactions or the current year.",
            )

    year_start = date(selected_year, 1, 1)
    year_end = date(selected_year, 12, 31)
    yearly_transactions = transactions_for(request.user).filter(
        date__gte=year_start,
        date__lte=year_end,
    )
    yearly_totals = yearly_transactions.aggregate(
        income=Sum("amount", filter=Q(transaction_type="income")),
        expenses=Sum("amount", filter=Q(transaction_type="expense")),
        transaction_count=Count("pk"),
    )
    total_income = yearly_totals["income"] or Decimal("0.00")
    total_expenses = yearly_totals["expenses"] or Decimal("0.00")
    transaction_count = yearly_totals["transaction_count"]
    net_savings = total_income - total_expenses
    savings_rate = (
        (net_savings * Decimal("100") / total_income).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
        if total_income
        else None
    )

    monthly_totals = {
        row["date__month"]: row
        for row in yearly_transactions.values("date__month").annotate(
            income=Sum(
                "amount",
                filter=Q(transaction_type="income"),
            ),
            expenses=Sum(
                "amount",
                filter=Q(transaction_type="expense"),
            ),
        ).order_by("date__month")
    }

    monthly_summary = []
    for month_number in range(1, 13):
        totals = monthly_totals.get(month_number, {})
        month_income = totals.get("income") or Decimal("0.00")
        month_expenses = totals.get("expenses") or Decimal("0.00")
        monthly_summary.append({
            "number": month_number,
            "label": calendar.month_name[month_number],
            "income": month_income,
            "expenses": month_expenses,
            "net_savings": month_income - month_expenses,
            "absolute_net_savings": abs(month_income - month_expenses),
        })

    daily_totals = {
        row["date"]: row["total"] or Decimal("0.00")
        for row in yearly_transactions.filter(
            transaction_type="expense",
        ).values("date").annotate(
            total=Sum("amount"),
        ).order_by("date")
    }
    daily_labels = []
    daily_expenses = []
    day = year_start
    while day <= year_end:
        daily_labels.append(day.isoformat())
        daily_expenses.append(float(daily_totals.get(day, Decimal("0.00"))))
        day += timedelta(days=1)

    category_breakdown = []
    category_totals = yearly_transactions.filter(
        transaction_type="expense",
    ).values(
        "category__name",
    ).annotate(
        total=Sum("amount"),
        transaction_count=Count("pk"),
    ).order_by("-total", "category__name")

    for category in category_totals:
        category_total = category["total"] or Decimal("0.00")
        category_breakdown.append({
            "name": category["category__name"] or "Uncategorized",
            "total": category_total,
            "percentage": _percentage(category_total, total_expenses),
            "transaction_count": category["transaction_count"],
        })

    highest_category = (
        category_breakdown[0] if category_breakdown else None
    )
    average_monthly_income = (
        (total_income / Decimal("12")).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
    )
    average_monthly_expenses = (
        (total_expenses / Decimal("12")).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )
    )

    insights = []
    if not transaction_count:
        insights.append({
            "kind": "neutral",
            "title": "No transactions yet",
            "detail": (
                f"No transactions were recorded in {selected_year}. "
                "Add income and expenses to start building your financial picture."
            ),
        })
    else:
        if net_savings > 0:
            insights.append({
                "kind": "positive",
                "title": "Positive cash flow",
                "detail": "Recorded income exceeded expenses for the selected year.",
                "amount": net_savings,
                "has_amount": True,
            })
        elif net_savings < 0:
            insights.append({
                "kind": "warning",
                "title": "Expenses exceed income",
                "detail": (
                    "Review your recorded spending, starting with the "
                    "highest-spend category."
                ),
                "amount": abs(net_savings),
                "has_amount": True,
            })
        else:
            insights.append({
                "kind": "neutral",
                "title": "Income and expenses are balanced",
                "detail": "Recorded income and expenses are equal for the selected year.",
            })

        if savings_rate is None:
            insights.append({
                "kind": "neutral",
                "title": "Savings rate unavailable",
                "detail": "No income was recorded, so a savings rate cannot be calculated.",
            })
        elif savings_rate < 0:
            insights.append({
                "kind": "warning",
                "title": "Negative savings rate",
                "detail": "Recorded expenses were higher than recorded income.",
                "percentage": savings_rate,
                "has_percentage": True,
            })
        elif savings_rate < Decimal("10"):
            insights.append({
                "kind": "neutral",
                "title": "Savings rate",
                "detail": "Consider reviewing recurring expenses to find room to save.",
                "percentage": savings_rate,
                "has_percentage": True,
            })
        else:
            insights.append({
                "kind": "positive",
                "title": "Savings rate",
                "detail": "This share of recorded income remained after expenses.",
                "percentage": savings_rate,
                "has_percentage": True,
            })

        if highest_category:
            insights.append({
                "kind": "neutral",
                "title": "Highest spending category",
                "detail": highest_category["name"],
                "amount": highest_category["total"],
                "has_amount": True,
            })
            if highest_category["percentage"] >= Decimal("30"):
                insights.append({
                    "kind": "neutral",
                    "title": "Spending concentration",
                    "detail": (
                        f"{highest_category['name']} accounts for "
                        f"{highest_category['percentage']}% of recorded expenses."
                    ),
                    "percentage": highest_category["percentage"],
                    "has_percentage": True,
                })

        monthly_observation = _month_to_month_expense_insight(
            selected_year,
            today,
            request.user,
        )
        if monthly_observation:
            insights.append(monthly_observation)

    chart_data = {
        "monthly": {
            "labels": [month["label"] for month in monthly_summary],
            "income": [float(month["income"]) for month in monthly_summary],
            "expenses": [
                float(month["expenses"]) for month in monthly_summary
            ],
        },
        "daily": {
            "labels": daily_labels,
            "expenses": daily_expenses,
        },
        "categories": {
            "labels": [category["name"] for category in category_breakdown],
            "amounts": [
                float(category["total"]) for category in category_breakdown
            ],
            "percentages": [
                float(category["percentage"])
                for category in category_breakdown
            ],
        },
    }

    context = {
        "selected_year": selected_year,
        "available_years": available_years,
        "total_income": total_income,
        "total_expenses": total_expenses,
        "net_savings": net_savings,
        "absolute_net_savings": abs(net_savings),
        "savings_rate": savings_rate,
        "has_savings_rate": savings_rate is not None,
        "average_monthly_income": average_monthly_income,
        "average_monthly_expenses": average_monthly_expenses,
        "monthly_summary": monthly_summary,
        "category_breakdown": category_breakdown,
        "highest_category": highest_category,
        "transaction_count": transaction_count,
        "has_year_data": transaction_count > 0,
        "has_expense_data": total_expenses > 0,
        "insights": insights,
        "chart_data": chart_data,
    }
    return render(request, "tracker/analytics.html", context)



# --------------------------------------------------
# BUDGET MANAGEMENT
# --------------------------------------------------

@login_required
def budgets(request):
    today = timezone.localdate()

    try:
        selected_month = int(request.GET.get("month", today.month))
        selected_year = int(request.GET.get("year", today.year))

        if selected_month not in range(1, 13):
            raise ValueError

        if selected_year not in range(2020, 2101):
            raise ValueError

    except (ValueError, TypeError):
        selected_month = today.month
        selected_year = today.year
        messages.warning(request, "Invalid month or year. Showing current month.")

    budget_list = budgets_for(request.user).filter(
        month=selected_month,
        year=selected_year,
    ).select_related("category")

    first_day = date(selected_year, selected_month, 1)

    if selected_month == 12:
        next_month = date(selected_year + 1, 1, 1)
    else:
        next_month = date(selected_year, selected_month + 1, 1)

    month_expenses = transactions_for(request.user).filter(
        transaction_type="expense",
        date__gte=first_day,
        date__lt=next_month,
    )

    overall_budget = budget_list.filter(
        category__isnull=True
    ).first()

    overall_spent = (
        month_expenses.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    overall_progress = 0
    overall_remaining = None
    overall_status = "not-set"

    if overall_budget:
        overall_progress = float(
            overall_spent / overall_budget.amount * 100
        )
        overall_remaining = overall_budget.amount - overall_spent

        if overall_progress >= 100:
            overall_status = "exceeded"
        elif overall_progress >= 90:
            overall_status = "critical"
        elif overall_progress >= 80:
            overall_status = "warning"
        else:
            overall_status = "safe"

    category_budgets = budget_list.filter(
        category__isnull=False
    )

    budget_rows = []

    for budget in category_budgets:
        spent = (
            month_expenses.filter(
                category=budget.category
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )

        progress = float(spent / budget.amount * 100)
        remaining = budget.amount - spent

        if progress >= 100:
            status = "exceeded"
        elif progress >= 90:
            status = "critical"
        elif progress >= 80:
            status = "warning"
        else:
            status = "safe"

        budget_rows.append({
            "budget": budget,
            "spent": spent,
            "remaining": remaining,
            "progress": progress,
            "bar_width": min(progress, 100),
            "status": status,
        })

    category_budget_total = sum(
        (row["budget"].amount for row in budget_rows),
        Decimal("0.00"),
    )

    category_spent_total = sum(
        (row["spent"] for row in budget_rows),
        Decimal("0.00"),
    )

    context = {
        "selected_month": selected_month,
        "selected_year": selected_year,
        "month_name": calendar.month_name[selected_month],
        "overall_budget": overall_budget,
        "overall_spent": overall_spent,
        "overall_remaining": overall_remaining,
        "overall_progress": overall_progress,
        "overall_bar_width": min(overall_progress, 100),
        "overall_status": overall_status,
        "budget_rows": budget_rows,
        "category_budget_total": category_budget_total,
        "category_spent_total": category_spent_total,
        "months": Budget.MONTH_CHOICES,
        "years": range(today.year - 5, today.year + 3),
    }

    return render(request, "tracker/budgets.html", context)


@login_required
def budget_form(request, pk=None):
    budget = None

    if pk is not None:
        budget = get_object_or_404(budgets_for(request.user), pk=pk)

    if request.method == "POST":
        form = BudgetForm(
            request.POST,
            instance=budget,
            user=request.user,
        )

        if form.is_valid():
            saved_budget = form.save(commit=False)
            saved_budget.user = request.user
            saved_budget.save()
            messages.success(request, "Budget saved successfully!")
            return redirect("tracker:budgets")
    else:
        initial = {}

        if budget is None:
            today = timezone.localdate()
            initial = {
                "month": today.month,
                "year": today.year,
            }

        form = BudgetForm(
            instance=budget,
            initial=initial,
            user=request.user,
        )

    return render(
        request,
        "tracker/budget_form.html",
        {
            "form": form,
            "budget": budget,
            "page_title": "Edit Budget" if budget else "Create Budget",
        },
    )


@login_required
def delete_budget(request, pk):
    budget = get_object_or_404(budgets_for(request.user), pk=pk)

    if request.method == "POST":
        budget.delete()
        messages.success(request, "Budget deleted successfully!")
        return redirect("tracker:budgets")

    return render(
        request,
        "tracker/budget_confirm_delete.html",
        {"budget": budget},
    )

# ================================================
# SAVINGS GOALS
# ================================================

@login_required
def savings_goals(request):
    goals = savings_goals_for(request.user)

    total_target = sum(
        (goal.target_amount for goal in goals),
        Decimal("0.00"),
    )

    total_saved = sum(
        (goal.saved_amount for goal in goals),
        Decimal("0.00"),
    )

    completed_count = goals.filter(
        saved_amount__gte=models.F("target_amount")
    ).count()

    context = {
        "goals": goals,
        "total_target": total_target,
        "total_saved": total_saved,
        "total_remaining": max(total_target - total_saved, Decimal("0.00")),
        "completed_count": completed_count,
        "active_count": goals.count() - completed_count,
    }

    return render(
        request,
        "tracker/savings_goals.html",
        context,
    )


@login_required
def add_savings_goal(request):
    if request.method == "POST":
        form = SavingsGoalForm(request.POST)

        if form.is_valid():
            goal = form.save(commit=False)
            goal.user = request.user
            goal.save()
            messages.success(request, "Savings goal created successfully!")
            return redirect("tracker:savings_goals")
    else:
        form = SavingsGoalForm()

    return render(
        request,
        "tracker/savings_goal_form.html",
        {"form": form, "page_title": "Create Savings Goal"},
    )


@login_required
def edit_savings_goal(request, pk):
    goal = get_object_or_404(savings_goals_for(request.user), pk=pk)

    if request.method == "POST":
        form = SavingsGoalForm(request.POST, instance=goal)

        if form.is_valid():
            form.save()
            messages.success(request, "Savings goal updated successfully!")
            return redirect("tracker:savings_goals")
    else:
        form = SavingsGoalForm(instance=goal)

    return render(
        request,
        "tracker/savings_goal_form.html",
        {"form": form, "page_title": "Edit Savings Goal"},
    )


@login_required
def delete_savings_goal(request, pk):
    goal = get_object_or_404(savings_goals_for(request.user), pk=pk)

    if request.method == "POST":
        goal.delete()
        messages.success(request, "Savings goal deleted successfully!")
        return redirect("tracker:savings_goals")

    return render(
        request,
        "tracker/savings_goal_confirm_delete.html",
        {"goal": goal},
    )

# ================================================
# EXPENSE CONTROL SUGGESTIONS
# ================================================

@login_required
def expense_suggestions(request):
    today = timezone.localdate()

    current_start = today.replace(day=1)

    if today.month == 1:
        previous_start = date(today.year - 1, 12, 1)
    else:
        previous_start = date(today.year, today.month - 1, 1)

    previous_end = current_start - timedelta(days=1)

    current_expenses = transactions_for(request.user).filter(
        transaction_type="expense",
        date__gte=current_start,
        date__lte=today,
    )

    previous_expenses = transactions_for(request.user).filter(
        transaction_type="expense",
        date__gte=previous_start,
        date__lte=previous_end,
    )

    current_total = (
        current_expenses.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    previous_total = (
        previous_expenses.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    current_categories = {
        row["category_id"]: row
        for row in current_expenses.values(
            "category_id", "category__name"
        ).annotate(total=Sum("amount"))
    }

    previous_categories = {
        row["category_id"]: row["total"]
        for row in previous_expenses.values(
            "category_id"
        ).annotate(total=Sum("amount"))
    }

    category_insights = []

    for category_id, row in current_categories.items():
        current_amount = row["total"] or Decimal("0.00")
        previous_amount = previous_categories.get(
            category_id, Decimal("0.00")
        )

        if previous_amount > 0:
            difference = current_amount - previous_amount
            percentage = (
                difference * Decimal("100") / previous_amount
            ).quantize(Decimal("0.01"))

            if difference > 0:
                status = "increased"
                suggestion = (
                    "Review non-essential purchases in this category "
                    "and consider setting a lower spending limit."
                )
            elif difference < 0:
                status = "decreased"
                suggestion = (
                    "Good progress! Continue following the habits "
                    "that helped reduce spending."
                )
            else:
                status = "unchanged"
                suggestion = (
                    "Your spending is unchanged compared with last month. "
                    "Look for opportunities to save."
                )
        else:
            difference = current_amount
            percentage = None
            status = "new"
            suggestion = (
                "This category has spending this month but no recorded "
                "spending last month. Review whether it is necessary."
            )

        category_insights.append({
            "name": row["category__name"],
            "current": current_amount,
            "previous": previous_amount,
            "difference": difference,
            "percentage": percentage,
            "status": status,
            "suggestion": suggestion,
        })

    category_insights.sort(
        key=lambda item: item["current"],
        reverse=True,
    )

    if previous_total > 0:
        monthly_difference = current_total - previous_total
        monthly_percentage = (
            monthly_difference * Decimal("100") / previous_total
        ).quantize(Decimal("0.01"))

    else:
        monthly_difference = None
        monthly_percentage = None

    context = {
        "current_total": current_total,
        "previous_total": previous_total,
        "monthly_difference": monthly_difference,
        "monthly_percentage": monthly_percentage,
        "category_insights": category_insights,
        "month_name": calendar.month_name[today.month],
        "previous_month_name": calendar.month_name[previous_start.month],
    }

    return render(
        request,
        "tracker/expense_suggestions.html",
        context,
    )

# ==========================================
# CASHLY CHAT PAGE
# ==========================================

def cashly_chat(request):

    if not request.session.session_key:
        request.session.create()

    session_key = request.session.session_key

    history = ChatMessage.objects.filter(
        session_key=session_key
    ).order_by("created_at")[:60]

    return render(
        request,
        "tracker/smart_chat.html",
        {"chat_history": history}
    )


# ==========================================
# CASHLY RESPONSE HELPER
# ==========================================

def cashly_reply(session_key, message, **extra):

    ChatMessage.objects.create(
        session_key=session_key,
        role="assistant",
        content=message
    )

    return JsonResponse({
        "reply": message,
        **extra
    })


# ==========================================
# FINANCIAL QUERY ENGINE
# ==========================================

def financial_query(intent, user):

    today = timezone.localdate()

    month_transactions = transactions_for(user).filter(
        date__year=today.year,
        date__month=today.month
    )

    income = (
        month_transactions.filter(
            transaction_type="income"
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    expenses = (
        month_transactions.filter(
            transaction_type="expense"
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )

    balance = income - expenses

    if intent == "balance_query":

        return (
            f"Here is your recorded financial summary for "
            f"{today.strftime('%B %Y')}:\n"
            f"Income: ₹{income}\n"
            f"Expenses: ₹{expenses}\n"
            f"Net balance: ₹{balance}"
        )

    if intent == "spending_summary":

        return (
            f"Your expenses for {today.strftime('%B %Y')} "
            f"total ₹{expenses}.\n"
            f"Your recorded income is ₹{income}."
        )

    if intent == "category_query":

        highest = (
            month_transactions.filter(
                transaction_type="expense"
            )
            .values("category__name")
            .annotate(total=Sum("amount"))
            .order_by("-total")
            .first()
        )

        if not highest:
            return "There are no recorded expenses for this month."

        return (
            f"Your highest spending category this month is "
            f"{highest['category__name']}, with expenses of "
            f"₹{highest['total']}."
        )

    return None


# ==========================================
# CASHLY CHAT API
# ==========================================

@require_http_methods(["POST"])
@login_required
def cashly_api(request):

    if not request.session.session_key:
        request.session.create()

    session_key = request.session.session_key

    try:
        data = json.loads(request.body.decode("utf-8"))
        message = data.get("message", "").strip()

    except (ValueError, UnicodeDecodeError):
        return JsonResponse(
            {"error": "Invalid request."},
            status=400
        )

    if not message:
        return JsonResponse(
            {"error": "Please enter a message."},
            status=400
        )

    if len(message) > 1000:
        return JsonResponse(
            {"error": "Message is too long."},
            status=400
        )

    ChatMessage.objects.create(
        session_key=session_key,
        role="user",
        content=message
    )

    normalized = message.lower().strip()

    # --------------------------------------
    # HANDLE PENDING TRANSACTION
    # --------------------------------------

    pending = request.session.get("cashly_pending")

    if pending:

        if pending.get("awaiting_confirmation"):

            if normalized in ["yes", "save", "confirm", "yes please"]:

                category = Category.objects.filter(
                    id=pending["category_id"],
                    category_type=pending["transaction_type"]
                ).first()

                if not category:
                    request.session.pop("cashly_pending", None)

                    return cashly_reply(
                        session_key,
                        "I could not find the selected category. "
                        "Please start again."
                    )

                transaction = Transaction.objects.create(
                    user=request.user,
                    transaction_type=pending["transaction_type"],
                    amount=pending["amount"],
                    category=category,
                    description=pending["description"],
                    date=pending["date"],
                    payment_method=pending["payment_method"],
                    notes="Added using Cashly."
                )

                request.session.pop("cashly_pending", None)

                return cashly_reply(
                    session_key,
                    f"Successfully saved your {transaction.transaction_type} "
                    f"of ₹{transaction.amount} under {category.name}.",
                    saved=True
                )

            if normalized in ["no", "cancel", "no thanks"]:

                request.session.pop("cashly_pending", None)

                return cashly_reply(
                    session_key,
                    "No problem! I have not saved that transaction."
                )

        else:

            # Continue collecting missing information.
            if pending.get("missing") == "amount":

                amount = extract_amount(message)

                if amount:
                    pending["amount"] = str(amount)
                    pending["missing"] = None

                else:
                    return cashly_reply(
                        session_key,
                        "Please enter a valid amount, such as ₹500."
                    )

            elif pending.get("missing") == "category":

                category = Category.objects.filter(
                    category_type=pending["transaction_type"],
                    name__iexact=message
                ).first()

                if not category:
                    return cashly_reply(
                        session_key,
                        "Please enter one of these categories: "
                        + ", ".join(
                            Category.objects.filter(
                                category_type=pending["transaction_type"]
                            ).values_list("name", flat=True)
                        )
                    )

                pending["category_id"] = category.id
                pending["category_name"] = category.name
                pending["missing"] = None

            if not pending.get("missing"):

                request.session["cashly_pending"] = pending

                return prepare_confirmation(
                    session_key,
                    request,
                    pending
                )

    # --------------------------------------
    # ML INTENT PREDICTION
    # --------------------------------------

    intent_result = predict_intent(message)

    intent = intent_result["label"]
    confidence = intent_result["confidence"]

    # Don't trust low-confidence predictions.
    if confidence < 0.40:

        return cashly_reply(
            session_key,
            "I'm not completely sure what you mean. "
            "You can tell me an income, an expense, "
            "or ask about your monthly spending."
        )

    # --------------------------------------
    # FINANCIAL QUESTIONS
    # --------------------------------------

    if intent in [
        "balance_query",
        "spending_summary",
        "category_query"
    ]:

        answer = financial_query(intent)

        return cashly_reply(
            session_key,
            answer or "I couldn't find enough financial records."
        )

    if intent == "greeting":

        return cashly_reply(
            session_key,
            "Hello! I'm Cashly, your BudgetBee financial assistant. "
            "Tell me about your income or expenses."
        )

    if intent == "help":

        return cashly_reply(
            session_key,
            "I can record income, record expenses, "
            "show your monthly balance and analyze "
            "your highest spending category."
        )

    # --------------------------------------
    # ADD INCOME OR EXPENSE
    # --------------------------------------

    if intent not in ["add_income", "add_expense"]:

        return cashly_reply(
            session_key,
            "I can help you record income and expenses "
            "or answer questions about your spending."
        )

    transaction_type = (
        "income" if intent == "add_income" else "expense"
    )

    amount = extract_amount(message)

    category_result = predict_category(message)

    category_name = category_result["label"]
    category_confidence = category_result["confidence"]

    category = None

    if category_name and category_confidence >= 0.35:

        category = Category.objects.filter(
            name__iexact=category_name,
            category_type=transaction_type
        ).first()

    pending = {
        "transaction_type": transaction_type,
        "amount": str(amount) if amount else None,
        "category_id": category.id if category else None,
        "category_name": category.name if category else None,
        "description": message[:255],
        "date": extract_date(message).isoformat(),
        "payment_method": extract_payment_method(message),
        "missing": None,
        "awaiting_confirmation": False
    }

    if not amount:
        pending["missing"] = "amount"

        request.session["cashly_pending"] = pending

        return cashly_reply(
            session_key,
            "I understood the transaction type. "
            "Please tell me the amount."
        )

    if not category:
        pending["missing"] = "category"

        request.session["cashly_pending"] = pending

        available = ", ".join(
            Category.objects.filter(
                category_type=transaction_type
            ).values_list("name", flat=True)
        )

        return cashly_reply(
            session_key,
            "Which category should I use? "
            "Available categories: " + available
        )

    request.session["cashly_pending"] = pending

    return prepare_confirmation(
        session_key,
        request,
        pending
    )


# ==========================================
# TRANSACTION CONFIRMATION
# ==========================================

def prepare_confirmation(session_key, request, pending):

    pending["awaiting_confirmation"] = True
    pending["missing"] = None

    request.session["cashly_pending"] = pending
    request.session.modified = True

    return cashly_reply(
        session_key,
        "Please confirm your transaction:\n\n"
        f"Type: {pending['transaction_type'].title()}\n"
        f"Amount: ₹{pending['amount']}\n"
        f"Category: {pending['category_name']}\n"
        f"Date: {pending['date']}\n"
        f"Payment method: {pending['payment_method']}\n\n"
        "Reply YES to save or NO to cancel.",
        confirmation_required=True
    )
