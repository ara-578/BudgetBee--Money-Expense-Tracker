import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from io import BytesIO
from PIL import Image

from django.contrib.auth import get_user_model
from django.contrib.admin.sites import site
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction as db_transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from django.urls import reverse

from .models import Budget, Category, CashlyDocument, ChatMessage, RecurringExpense, SavingsGoal, Transaction, UserProfile
from .services.ml_predictor import predict_category, predict_intent
from .services.recurring import next_occurrence
from .cashly.rag_engine import retrieve
from .templatetags.money import indian_format


class FinanceTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="finance-test-user",
            password="test-password",
        )

    def setUp(self):
        self.client.force_login(self.user)


class CategoryAdminTests(FinanceTestCase):
    def test_category_metadata_and_admin_index_label(self):
        self.assertEqual(Category._meta.verbose_name, "Category")
        self.assertEqual(Category._meta.verbose_name_plural, "Categories")
        self.assertEqual(Category._meta.app_label, "tracker")
        self.assertIn(Category, site._registry)

        user = get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="test-password",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("admin:index"))

        self.assertContains(response, "Categories")
        self.assertNotContains(response, "Categorys")


class DatabaseFoundationTests(FinanceTestCase):
    def test_project_health_command_runs_without_changing_records(self):
        initial_count = Transaction.objects.count()
        output = []

        call_command(
            "project_health",
            json=False,
            stdout=type("Output", (), {"write": lambda self, text, **kwargs: output.append(str(text))})(),
        )

        rendered = "".join(output)
        self.assertIn("[PASS]", rendered)
        self.assertIn("SQLite connection", rendered)
        self.assertIn("Django models", rendered)
        self.assertEqual(Transaction.objects.count(), initial_count)

    def test_transaction_category_type_must_match(self):
        income_category = Category.objects.create(
            name="Salary",
            category_type="income",
        )
        transaction = Transaction(
            user=self.user,
            transaction_type="expense",
            amount="12.34",
            category=income_category,
            description="Test transaction",
        )

        with self.assertRaises(ValidationError):
            transaction.full_clean()
        with self.assertRaises(ValidationError):
            transaction.save()

        transaction.transaction_type = "income"
        transaction.full_clean()
        transaction.save()
        saved = Transaction.objects.get(pk=transaction.pk)
        self.assertEqual(str(saved.amount), "12.34")
        self.assertEqual(saved.category, income_category)

    def test_positive_amount_is_enforced_by_model_and_database(self):
        category = Category.objects.create(
            name="Amount Check",
            category_type="expense",
        )

        with self.assertRaises(ValidationError):
            Transaction.objects.create(
                user=self.user,
                transaction_type="expense",
                amount="0.00",
                category=category,
                description="Invalid amount",
            )

        transaction = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="1.00",
            category=category,
            description="Database constraint check",
        )
        with db_transaction.atomic():
            with self.assertRaises(IntegrityError):
                Transaction.objects.filter(pk=transaction.pk).update(
                    amount="0.00",
                )

    def test_transactions_persist_and_protect_their_categories(self):
        income_category = Category.objects.create(
            name="Shared",
            category_type="income",
        )
        expense_category = Category.objects.create(
            name="Shared",
            category_type="expense",
        )
        transaction = Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount="1234.56",
            category=income_category,
            description="Persistence check",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="12.34",
            category=expense_category,
            description="Expense check",
        )

        saved = Transaction.objects.get(pk=transaction.pk)
        self.assertEqual(str(saved.amount), "1234.56")
        self.assertEqual(saved.category, income_category)
        self.assertEqual(
            Transaction.objects.filter(transaction_type="income").count(),
            1,
        )

        saved.description = "Edited persistence check"
        saved.save(update_fields=["description"])
        self.assertEqual(
            Transaction.objects.get(pk=saved.pk).description,
            "Edited persistence check",
        )

        with self.assertRaises(ProtectedError):
            income_category.delete()

        saved.delete()
        Transaction.objects.filter(category=expense_category).delete()
        income_category.delete()
        expense_category.delete()

    def test_receipt_upload_uses_receipts_subdirectory(self):
        category = Category.objects.create(
            name="Receipt Test",
            category_type="expense",
        )
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                transaction = Transaction(
                    user=self.user,
                    transaction_type="expense",
                    amount="1.00",
                    category=category,
                    description="Receipt test",
                )
                transaction.receipt.save(
                    "receipt.txt",
                    ContentFile(b"temporary receipt"),
                    save=False,
                )
                transaction.save()

                self.assertEqual(
                    transaction.receipt.name,
                    "receipts/receipt.txt",
                )
                self.assertTrue(
                    (Path(media_root) / transaction.receipt.name).is_file()
                )

    def test_default_category_command_is_repeatable(self):
        call_command("seed_default_categories", verbosity=0)
        initial_count = Category.objects.count()

        salary = Category.objects.get(
            name="Salary",
            category_type="income",
        )
        salary.icon = "custom-icon"
        salary.save(update_fields=["icon"])

        call_command("seed_default_categories", verbosity=0)

        self.assertEqual(Category.objects.count(), initial_count)
        salary.refresh_from_db()
        self.assertEqual(salary.icon, "custom-icon")
        self.assertEqual(
            Category.objects.filter(category_type="income").count(),
            6,
        )
        self.assertEqual(
            Category.objects.filter(category_type="expense").count(),
            13,
        )


class RecurringProcessingTests(FinanceTestCase):
    def test_monthly_occurrences_preserve_the_anchor_day(self):
        january_end = date(2026, 1, 31)
        february = next_occurrence(january_end, "monthly", anchor_day=31)
        march = next_occurrence(february, "monthly", anchor_day=31)

        self.assertEqual(february, date(2026, 2, 28))
        self.assertEqual(march, date(2026, 3, 31))
        self.assertEqual(
            next_occurrence(date(2024, 2, 29), "yearly", anchor_day=29),
            date(2025, 2, 28),
        )

    def test_due_recurring_transaction_is_created_once(self):
        today = timezone.localdate()
        category = Category.objects.create(
            name="Recurring utilities",
            category_type="expense",
        )
        recurring = RecurringExpense.objects.create(
            user=self.user,
            transaction_type="expense",
            title="Electricity",
            amount=Decimal("1250.00"),
            category=category,
            frequency="daily",
            next_date=today,
            payment_method="upi",
        )

        call_command("process_recurring_transactions", verbosity=0)
        call_command("process_recurring_transactions", verbosity=0)

        generated = Transaction.objects.filter(recurring_source=recurring)
        self.assertEqual(generated.count(), 1)
        self.assertEqual(generated.get().user, self.user)
        self.assertEqual(generated.get().amount, Decimal("1250.00"))
        recurring.refresh_from_db()
        self.assertEqual(recurring.next_date, today + timedelta(days=1))


class BudgetAlertTests(FinanceTestCase):
    def test_budget_status_changes_at_eighty_ninety_and_one_hundred_percent(self):
        today = timezone.localdate()
        category = Category.objects.create(
            name="Budget alert category",
            category_type="expense",
        )
        Budget.objects.create(
            user=self.user,
            month=today.month,
            year=today.year,
            amount=Decimal("100.00"),
        )
        expense = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("79.00"),
            category=category,
            description="Budget alert test",
            date=today,
        )

        for amount, expected_status in (
            ("79.00", "safe"),
            ("80.00", "warning"),
            ("90.00", "critical"),
            ("100.00", "exceeded"),
        ):
            with self.subTest(amount=amount):
                Transaction.objects.filter(pk=expense.pk).update(amount=amount)
                response = self.client.get(reverse("tracker:budgets"))
                self.assertEqual(response.context["overall_status"], expected_status)


class ProfileManagementTests(FinanceTestCase):
    def test_profile_overview_edit_password_preferences_and_persistence(self):
        profile = UserProfile.objects.get_or_create(user=self.user)[0]

        response = self.client.get(reverse("tracker:profile"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "tracker/profile.html")
        self.assertContains(response, "Active")
        self.assertContains(response, "Current balance")

        response = self.client.post(
            reverse("tracker:profile_edit"),
            {
                "first_name": "Asha",
                "last_name": "Bee",
                "username": "asha-bee",
                "email": "asha@example.com",
                "phone": "+91 98765 43210",
                "date_of_birth": "1995-06-15",
                "gender": "female",
                "location": "Chennai",
                "bio": "Thoughtful personal finance.",
            },
        )
        self.assertRedirects(response, reverse("tracker:profile"))
        self.user.refresh_from_db()
        profile.refresh_from_db()
        self.assertEqual(self.user.first_name, "Asha")
        self.assertEqual(self.user.username, "asha-bee")
        self.assertEqual(self.user.email, "asha@example.com")
        self.assertEqual(profile.location, "Chennai")

        response = self.client.post(
            reverse("tracker:profile_security"),
            {
                "old_password": "test-password",
                "new_password1": "StrongerPassword!92",
                "new_password2": "StrongerPassword!92",
            },
        )
        self.assertRedirects(response, reverse("tracker:profile_security"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("StrongerPassword!92"))

        response = self.client.post(
            reverse("tracker:profile_preferences"),
            {
                "theme": "light",
                "currency": "USD",
                "date_format": "Y-m-d",
                "compact_dashboard": "on",
                "show_financial_summary": "on",
                "budget_alerts": "on",
                "spending_alerts": "",
                "savings_reminders": "on",
                "recurring_reminders": "on",
                "monthly_summaries": "on",
            },
        )
        self.assertRedirects(response, reverse("tracker:profile_preferences"))
        profile.refresh_from_db()
        self.assertEqual(profile.theme, "light")
        self.assertEqual(profile.currency, "USD")
        self.assertFalse(profile.spending_alerts)

        self.client.post(reverse("logout"))
        self.client.post(
            reverse("login"),
            {"username": "asha-bee", "password": "StrongerPassword!92"},
        )
        persisted = self.client.get(reverse("tracker:profile_preferences"))
        self.assertContains(persisted, 'name="theme"', html=False)
        profile.refresh_from_db()
        self.assertEqual(profile.currency, "USD")

    def test_profile_photo_upload_replace_remove_and_user_isolation(self):
        output = BytesIO()
        Image.new("RGB", (32, 32), (22, 76, 53)).save(output, format="PNG")
        png = output.getvalue()
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse("tracker:profile_edit"),
                    {
                        "first_name": self.user.first_name,
                        "last_name": self.user.last_name,
                        "username": self.user.username,
                        "email": self.user.email,
                        "phone": "",
                        "date_of_birth": "",
                        "gender": "",
                        "location": "",
                        "bio": "",
                        "avatar": SimpleUploadedFile(
                            "profile.png",
                            png,
                            content_type="image/png",
                        ),
                    },
                )
                self.assertRedirects(response, reverse("tracker:profile"))
                profile = UserProfile.objects.get(user=self.user)
                self.assertTrue(profile.avatar.name.startswith("avatars/"))

                avatar = self.client.get(reverse("tracker:profile_avatar"))
                self.assertEqual(avatar.status_code, 200)
                avatar.close()

                other = get_user_model().objects.create_user(
                    username="other-profile-user",
                    password="test-password",
                )
                self.client.force_login(other)
                no_avatar = self.client.get(reverse("tracker:profile_avatar"))
                self.assertEqual(no_avatar.status_code, 404)

                self.client.force_login(self.user)
                remove = self.client.post(reverse("tracker:profile_avatar_remove"))
                self.assertRedirects(remove, reverse("tracker:profile_edit"))
                profile.refresh_from_db()
                self.assertFalse(profile.avatar)


class PublicPagesTests(FinanceTestCase):
    def test_root_displays_budgetbee_welcome_page(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "tracker/welcome.html")
        self.assertContains(response, "Know Your Money.")
        self.assertContains(response, "Own Your Future.")
        self.assertNotContains(response, "SAMPLE")
        self.assertNotContains(response, "₹84,200")
        self.assertContains(response, "©")
        self.assertContains(response, reverse("tracker:home"))
        self.assertContains(response, "budgetbee-workspace.jpg")
        self.assertContains(response, "budgetbee-coin-hero.jpg")
        self.assertContains(response, "data-coin-stage")
        self.assertContains(response, "data-premium-3d")
        self.assertContains(response, "A gold BudgetBee coin")
        self.assertNotContains(response, "data-cashly-mini-stage")
        self.assertNotContains(response, "cashly-mini-robot")
        self.assertNotContains(response, "data-cashly-roaming")
        self.assertNotContains(response, "cashly-roaming.css")
        self.assertNotContains(response, "cashly-roaming.js")
        self.assertContains(response, "budgetbee-hero.jpg")
        rendered_html = response.content.decode()
        self.assertLess(
            rendered_html.index('class="landing-hero premium-hero"'),
            rendered_html.index('class="monthly-glance"'),
        )
        self.assertNotContains(response, "hero-finance-card")
        self.assertContains(response, "Get Started")
        self.assertContains(response, "Explore Features")
        self.assertContains(response, "THIS MONTH AT A GLANCE")
        self.assertNotContains(response, "hero-coin-artwork")
        self.assertNotContains(response, "data-coin-canvas")
        self.assertNotContains(response, "hero-coin.js")
        self.assertContains(response, "data-theme-toggle")
        self.assertContains(response, "images/budgetbee.svg")
        self.assertContains(response, "MONEY, MADE CLEAR")
        self.assertContains(response, 'data-theme="dark"')
        self.assertContains(response, "intelligent expense tracking,")
        self.assertContains(response, "personalized spending insights.")
        self.assertContains(response, "a stronger financial future with BudgetBee.")
        self.assertContains(response, "Features")
        self.assertContains(response, "How it works")
        self.assertContains(response, "Income")
        self.assertContains(response, "Expenses")
        self.assertContains(response, "Transactions")
        self.assertContains(response, "steady, confident routine")
        self.assertContains(response, reverse("tracker:budgets"))
        self.assertContains(response, reverse("tracker:savings_goals"))
        self.assertContains(response, reverse("tracker:expense_suggestions"))
        self.assertEqual(response.context["monthly_income"], Decimal("0.00"))
        self.assertEqual(response.context["monthly_expenses"], Decimal("0.00"))
        self.assertFalse(response.context["chart_has_data"])
        self.assertContains(response, "/static/css/style.css")
        self.assertNotContains(response, "```")

    def test_welcome_preview_uses_saved_transactions_and_month_budget(self):
        today = timezone.localdate()
        income_category = Category.objects.create(
            name="Welcome salary",
            category_type="income",
        )
        expense_category = Category.objects.create(
            name="Welcome home",
            category_type="expense",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount=Decimal("12500.00"),
            category=income_category,
            description="Monthly salary",
            date=today,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("3200.00"),
            category=expense_category,
            description="Rent",
            date=today,
        )
        budget = Budget.objects.create(
            user=self.user,
            month=today.month,
            year=today.year,
            amount=Decimal("10000.00"),
        )

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["monthly_income"], Decimal("12500.00"))
        self.assertEqual(response.context["monthly_expenses"], Decimal("3200.00"))
        self.assertEqual(response.context["monthly_budget"], budget)
        self.assertEqual(response.context["budget_progress"], 32)
        self.assertEqual(response.context["budget_remaining"], Decimal("6800.00"))
        self.assertTrue(response.context["chart_has_data"])
        self.assertContains(response, "₹12,500.00")
        self.assertContains(response, "₹3,200.00")

    def test_dashboard_restores_styled_layout_and_real_empty_state(self):
        response = self.client.get("/dashboard/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "tracker/home.html")
        self.assertContains(response, "Available Balance")
        self.assertContains(response, "Welcome back, finance-test-user")
        self.assertNotContains(response, "dashboard-cashly-link")
        self.assertNotContains(response, "cashly-robot.png?v=20261215-cashly")
        self.assertContains(response, "Here's your financial overview for")
        self.assertContains(response, "Total Income")
        self.assertContains(response, "Total Expenses")
        self.assertContains(response, "Income This Month")
        self.assertContains(response, "Expenses This Month")
        self.assertContains(response, "You haven't recorded any transactions yet.")
        self.assertContains(response, "Your chart will appear here")
        self.assertContains(response, "data-theme-toggle")
        self.assertContains(response, "app-footer")
        self.assertContains(response, "images/budgetbee.svg")
        self.assertContains(response, "MONEY, MADE CLEAR")
        self.assertContains(response, 'data-theme="dark"')
        self.assertFalse(response.context["chart_has_data"])
        self.assertEqual(len(response.context["monthly_chart"]), 6)
        self.assertContains(response, "/static/css/style.css")
        self.assertNotContains(response, "```")


class LoginPageTests(FinanceTestCase):
    def test_login_page_uses_budgetbee_card_and_preserves_auth_fields(self):
        self.client.logout()

        response = self.client.get(reverse("login"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/login.html")
        self.assertContains(response, "Welcome Back")
        self.assertContains(response, "YOUR PRIVATE FINANCIAL SPACE")
        self.assertContains(response, "MONEY, MADE CLEAR")
        self.assertContains(response, 'name="username"', html=False)
        self.assertContains(response, 'name="password"', html=False)
        self.assertContains(response, 'type="password"', html=False)
        self.assertContains(response, 'type="hidden"', html=False)
        self.assertContains(response, 'class="auth-card"', html=False)
        self.assertContains(response, "css/auth.css")
        self.assertContains(response, "Create an account")
        self.assertContains(response, reverse("tracker:register"))

    def test_invalid_login_displays_error_without_authentication(self):
        self.client.logout()

        response = self.client.post(
            reverse("login"),
            {
                "username": "invalid-user",
                "password": "invalid-password",
                "next": "/dashboard/",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertTrue(response.context["form"].errors)
        self.assertContains(response, "auth-error")
        self.assertContains(response, "Please enter a correct")

    def test_valid_login_redirects_to_next_dashboard(self):
        self.client.logout()

        response = self.client.post(
            reverse("login"),
            {
                "username": "finance-test-user",
                "password": "test-password",
                "next": "/dashboard/",
            },
        )

        self.assertRedirects(response, "/dashboard/")
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_registration_creates_account_and_signs_user_in(self):
        self.client.logout()

        response = self.client.post(
            reverse("tracker:register"),
            {
                "username": "new-budgetbee-user",
                "password1": "StrongTestPassword!92",
                "password2": "StrongTestPassword!92",
            },
        )

        self.assertRedirects(response, reverse("tracker:home"))
        self.assertTrue(
            get_user_model().objects.filter(
                username="new-budgetbee-user"
            ).exists()
        )
        self.assertTrue(response.wsgi_request.user.is_authenticated)


class TransactionManagementTests(FinanceTestCase):
    def setUp(self):
        super().setUp()
        self.income_category = Category.objects.create(
            name="Test Salary",
            category_type="income",
        )
        self.expense_category = Category.objects.create(
            name="Test Groceries",
            category_type="expense",
        )

    def transaction_data(self, category, **overrides):
        data = {
            "amount": "1250.75",
            "category": str(category.pk),
            "description": "Test transaction",
            "date": timezone.localdate().isoformat(),
            "payment_method": "upi",
            "notes": "Test note",
        }
        data.update(overrides)
        return data

    def test_add_income_saves_and_only_offers_income_categories(self):
        response = self.client.get(reverse("tracker:add_income"))
        form = response.context["form"]

        self.assertEqual(
            list(form.fields["category"].queryset),
            [self.income_category],
        )
        self.assertNotIn("receipt", form.fields)

        response = self.client.post(
            reverse("tracker:add_income"),
            self.transaction_data(self.income_category),
        )

        self.assertRedirects(response, reverse("tracker:transactions"))
        saved = Transaction.objects.get()
        self.assertEqual(saved.transaction_type, "income")
        self.assertEqual(saved.amount, Decimal("1250.75"))
        self.assertEqual(saved.category, self.income_category)

        dashboard = self.client.get(reverse("tracker:home"))
        self.assertEqual(dashboard.context["total_income"], Decimal("1250.75"))
        self.assertEqual(dashboard.context["balance"], Decimal("1250.75"))
        self.assertEqual(
            dashboard.context["monthly_income"],
            Decimal("1250.75"),
        )
        self.assertContains(dashboard, "₹1,250.75")

    def test_indian_currency_grouping(self):
        self.assertEqual(
            indian_format(Decimal("1234567.89")),
            "12,34,567.89",
        )
        self.assertEqual(
            indian_format(Decimal("-1234.5")),
            "-1,234.50",
        )

    def test_dashboard_chart_uses_recorded_monthly_totals(self):
        today = timezone.localdate()
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount="1000.00",
            category=self.income_category,
            description="Chart income",
            date=today,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="250.00",
            category=self.expense_category,
            description="Chart expense",
            date=today,
        )

        response = self.client.get(reverse("tracker:home"))
        point = next(
            month for month in response.context["monthly_chart"]
            if month["year"] == today.year and month["month"] == today.month
        )

        self.assertTrue(response.context["chart_has_data"])
        self.assertEqual(point["income"], Decimal("1000.00"))
        self.assertEqual(point["expenses"], Decimal("250.00"))
        self.assertEqual(point["income_height"], 100)
        self.assertEqual(point["expenses_height"], 25)

    def test_income_rejects_expense_category_and_nonpositive_amount(self):
        for invalid_amount in ("0", "-1.00"):
            response = self.client.post(
                reverse("tracker:add_income"),
                self.transaction_data(
                    self.income_category,
                    amount=invalid_amount,
                ),
            )
            self.assertEqual(response.status_code, 200)

        self.assertEqual(Transaction.objects.count(), 0)

        invalid_category = self.client.post(
            reverse("tracker:add_income"),
            self.transaction_data(self.expense_category),
        )
        self.assertEqual(invalid_category.status_code, 200)
        self.assertEqual(Transaction.objects.count(), 0)

    def test_add_expense_saves_receipt_in_media_storage(self):
        form_response = self.client.get(reverse("tracker:add_expense"))
        form = form_response.context["form"]
        self.assertIn("receipt", form.fields)
        self.assertEqual(
            list(form.fields["category"].queryset),
            [self.expense_category],
        )

        receipt_data = b"\x89PNG\r\n\x1a\n" + b"test-image-data"
        receipt = SimpleUploadedFile(
            "grocery-bill.png",
            receipt_data,
            content_type="image/png",
        )

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse("tracker:add_expense"),
                    self.transaction_data(
                        self.expense_category,
                        description="Weekly groceries",
                    ) | {"receipt": receipt},
                )

                self.assertRedirects(response, reverse("tracker:transactions"))
                saved = Transaction.objects.get()
                self.assertEqual(saved.transaction_type, "expense")
                self.assertEqual(saved.category, self.expense_category)
                self.assertTrue(saved.receipt.name.startswith("receipts/"))
                self.assertTrue(
                    (Path(media_root) / saved.receipt.name).is_file()
                )
                history = self.client.get(reverse("tracker:transactions"))
                self.assertContains(
                    history,
                    reverse("tracker:receipt_view", args=[saved.pk]),
                )
                self.assertContains(history, "Weekly groceries")

    def test_webp_electricity_bill_is_visible_and_filterable(self):
        electricity_bill = SimpleUploadedFile(
            "Elebill.webp",
            b"RIFF\x00\x00\x00\x00WEBPVP8 ",
            content_type="image/webp",
        )

        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                saved = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount="4783.00",
                    category=self.expense_category,
                    description="Electricity Bill",
                    date=timezone.localdate(),
                    receipt=electricity_bill,
                )

                response = self.client.get(reverse("tracker:bills_receipts"))
                self.assertContains(response, reverse("tracker:receipt_view", args=[saved.pk]))
                self.assertContains(response, '<img src="')
                self.assertContains(response, "Electricity Bill")

                filtered = self.client.get(
                    reverse("tracker:bills_receipts"),
                    {"file_type": "webp"},
                )
                self.assertEqual(filtered.context["page_obj"].object_list[0], saved)

    def test_expense_rejects_income_category(self):
        response = self.client.post(
            reverse("tracker:add_expense"),
            self.transaction_data(self.income_category),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Transaction.objects.count(), 0)

    def test_expense_receipt_rejects_mismatched_file_signature(self):
        receipt = SimpleUploadedFile(
            "not-an-image.png",
            b"not a PNG",
            content_type="image/png",
        )
        response = self.client.post(
            reverse("tracker:add_expense"),
            self.transaction_data(self.expense_category) | {"receipt": receipt},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "does not match its file type")
        self.assertEqual(Transaction.objects.count(), 0)

    def test_edit_without_new_receipt_retains_existing_file(self):
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                transaction = Transaction(
                    user=self.user,
                    transaction_type="expense",
                    amount="12.50",
                    category=self.expense_category,
                    description="Existing bill",
                    date=date(2026, 1, 15),
                )
                transaction.receipt.save(
                    "existing.png",
                    ContentFile(b"\x89PNG\r\n\x1a\n" + b"saved-image"),
                    save=False,
                )
                transaction.save()
                receipt_name = transaction.receipt.name

                response = self.client.post(
                    reverse("tracker:edit_transaction", args=[transaction.pk]),
                    self.transaction_data(
                        self.expense_category,
                        description="Updated bill",
                    ),
                )

                self.assertRedirects(response, reverse("tracker:transactions"))
                transaction.refresh_from_db()
                self.assertEqual(transaction.description, "Updated bill")
                self.assertEqual(transaction.receipt.name, receipt_name)
                self.assertTrue((Path(media_root) / receipt_name).is_file())

    def test_transaction_history_has_seven_columns_and_visible_actions(self):
        long_description = "A" * 220
        transaction = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="9999999999.99",
            category=self.expense_category,
            description=long_description,
            date=date(2026, 12, 12),
            payment_method="bank",
            notes="A" * 500,
        )

        response = self.client.get(reverse("tracker:transactions"))

        self.assertContains(response, "Payment Method")
        self.assertContains(response, "Actions")
        self.assertContains(response, "column-actions")
        self.assertContains(response, reverse("tracker:edit_transaction", args=[transaction.pk]))
        self.assertContains(response, reverse("tracker:delete_transaction", args=[transaction.pk]))
        self.assertContains(response, "transaction-mobile-card")
        self.assertContains(response, "View details")
        self.assertNotContains(response, "<th>Receipt</th>", html=False)

    def test_history_search_filters_and_pagination(self):
        matching = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="20.00",
            category=self.expense_category,
            description="Market purchase",
            date=date(2026, 1, 15),
            payment_method="upi",
            notes="needle in notes",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount="20.00",
            category=self.income_category,
            description="Different record",
            date=date(2026, 1, 15),
            payment_method="upi",
            notes="needle in notes",
        )
        filtered = self.client.get(
            reverse("tracker:transactions"),
            {
                "q": "needle",
                "type": "expense",
                "category": str(self.expense_category.pk),
                "payment_method": "upi",
                "start_date": "2026-01-01",
                "end_date": "2026-01-31",
                "month": "1",
                "year": "2026",
            },
        )
        self.assertEqual(filtered.context["page_obj"].paginator.count, 1)
        self.assertContains(filtered, matching.description)
        self.assertNotContains(filtered, "Different record")

        amount_filtered = self.client.get(
            reverse("tracker:transactions"),
            {"q": "₹20.00", "type": "expense"},
        )
        self.assertEqual(amount_filtered.context["page_obj"].paginator.count, 1)
        self.assertContains(amount_filtered, matching.description)

        for index in range(11):
            Transaction.objects.create(
                user=self.user,
                transaction_type="income",
                amount="1.00",
                category=self.income_category,
                description=f"Page record {index}",
                date=date(2026, 1, 15),
            )
        first_page = self.client.get(
            reverse("tracker:transactions"),
            {"type": "income", "month": "1", "year": "2026"},
        )
        self.assertTrue(first_page.context["page_obj"].has_next())
        self.assertContains(first_page, "page=2")
        self.assertContains(first_page, "type=income")
        self.assertContains(first_page, "month=1")

    def test_dashboard_totals_update_after_add_edit_and_delete(self):
        self.client.post(
            reverse("tracker:add_income"),
            self.transaction_data(
                self.income_category,
                amount="1000.00",
                description="Income for totals",
            ),
        )
        self.client.post(
            reverse("tracker:add_expense"),
            self.transaction_data(
                self.expense_category,
                amount="250.00",
                description="Expense for totals",
            ),
        )
        dashboard = self.client.get(reverse("tracker:home"))
        self.assertEqual(dashboard.context["total_income"], Decimal("1000.00"))
        self.assertEqual(dashboard.context["total_expenses"], Decimal("250.00"))
        self.assertEqual(dashboard.context["balance"], Decimal("750.00"))

        expense = Transaction.objects.get(transaction_type="expense")
        self.client.post(
            reverse("tracker:edit_transaction", args=[expense.pk]),
            self.transaction_data(
                self.expense_category,
                amount="400.00",
                description="Updated expense for totals",
            ),
        )
        dashboard = self.client.get(reverse("tracker:home"))
        self.assertEqual(dashboard.context["balance"], Decimal("600.00"))

        self.client.post(
            reverse("tracker:delete_transaction", args=[expense.pk]),
        )
        dashboard = self.client.get(reverse("tracker:home"))
        self.assertEqual(dashboard.context["total_expenses"], Decimal("0.00"))
        self.assertEqual(dashboard.context["balance"], Decimal("1000.00"))

    def test_delete_requires_post_and_removes_only_selected_transaction(self):
        target = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="10.00",
            category=self.expense_category,
            description="Selected for deletion",
        )
        retained = Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount="15.00",
            category=self.income_category,
            description="Keep this transaction",
        )
        delete_url = reverse("tracker:delete_transaction", args=[target.pk])

        confirmation = self.client.get(delete_url)
        self.assertEqual(confirmation.status_code, 200)
        self.assertTrue(Transaction.objects.filter(pk=target.pk).exists())

        response = self.client.post(delete_url)
        self.assertRedirects(response, reverse("tracker:transactions"))
        self.assertFalse(Transaction.objects.filter(pk=target.pk).exists())
        self.assertTrue(Transaction.objects.filter(pk=retained.pk).exists())

    def test_csv_and_pdf_exports_are_user_scoped(self):
        owned = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="42.50",
            category=self.expense_category,
            description="Owned export row",
        )
        other = get_user_model().objects.create_user(
            username="export-other",
            password="test-password",
        )
        Transaction.objects.create(
            user=other,
            transaction_type="expense",
            amount="999.00",
            category=self.expense_category,
            description="Private export row",
        )

        csv_response = self.client.get(
            reverse("tracker:export_transactions"),
            {"format": "csv"},
        )
        self.assertEqual(csv_response.status_code, 200)
        csv_text = csv_response.content.decode("utf-8")
        self.assertIn(owned.description, csv_text)
        self.assertNotIn("Private export row", csv_text)

        pdf_response = self.client.get(
            reverse("tracker:export_transactions"),
            {"format": "pdf"},
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response["Content-Type"], "application/pdf")
        self.assertTrue(pdf_response.content.startswith(b"%PDF"))


class AnalyticsTests(FinanceTestCase):
    def setUp(self):
        super().setUp()
        self.year = timezone.localdate().year
        self.income_category = Category.objects.create(
            name="Analytics salary",
            category_type="income",
        )
        self.rent_category = Category.objects.create(
            name="Analytics rent",
            category_type="expense",
        )
        self.food_category = Category.objects.create(
            name="Analytics food",
            category_type="expense",
        )

    def add_transaction(self, transaction_type, amount, category, day):
        return Transaction.objects.create(
            user=self.user,
            transaction_type=transaction_type,
            amount=amount,
            category=category,
            description="Analytics test record",
            date=day,
        )

    def test_empty_analytics_uses_safe_zero_state(self):
        response = self.client.get(reverse("tracker:analytics"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "tracker/analytics.html")
        self.assertEqual(response.context["selected_year"], self.year)
        self.assertEqual(response.context["total_income"], Decimal("0.00"))
        self.assertEqual(response.context["total_expenses"], Decimal("0.00"))
        self.assertEqual(response.context["net_savings"], Decimal("0.00"))
        self.assertIsNone(response.context["savings_rate"])
        self.assertIsNone(response.context["highest_category"])
        self.assertEqual(len(response.context["monthly_summary"]), 12)
        self.assertEqual(len(response.context["chart_data"]["daily"]["labels"]), 365 + int(
            date(self.year, 12, 31).timetuple().tm_yday == 366
        ))
        self.assertContains(response, f"No transactions for {self.year}")
        self.assertContains(response, "No recorded income to calculate")

    def test_yearly_totals_categories_months_and_daily_data_use_transactions(self):
        self.add_transaction(
            "income",
            "100000.00",
            self.income_category,
            date(self.year, 1, 15),
        )
        self.add_transaction(
            "income",
            "50000.00",
            self.income_category,
            date(self.year, 2, 15),
        )
        self.add_transaction(
            "expense",
            "30000.00",
            self.rent_category,
            date(self.year, 1, 15),
        )
        self.add_transaction(
            "expense",
            "10000.00",
            self.food_category,
            date(self.year, 1, 15),
        )
        self.add_transaction(
            "expense",
            "30000.00",
            self.rent_category,
            date(self.year, 2, 10),
        )
        self.add_transaction(
            "income",
            "1000.00",
            self.income_category,
            date(self.year - 1, 12, 31),
        )

        response = self.client.get(
            reverse("tracker:analytics"),
            {"year": str(self.year)},
        )
        context = response.context
        january = context["monthly_summary"][0]
        category_data = context["category_breakdown"]
        daily = context["chart_data"]["daily"]
        monthly_chart = context["chart_data"]["monthly"]

        self.assertEqual(context["total_income"], Decimal("150000.00"))
        self.assertEqual(context["total_expenses"], Decimal("70000.00"))
        self.assertEqual(context["net_savings"], Decimal("80000.00"))
        self.assertEqual(context["savings_rate"], Decimal("53.33"))
        self.assertEqual(
            context["average_monthly_income"],
            Decimal("12500.00"),
        )
        self.assertEqual(
            context["average_monthly_expenses"],
            Decimal("5833.33"),
        )
        self.assertEqual(january["income"], Decimal("100000.00"))
        self.assertEqual(january["expenses"], Decimal("40000.00"))
        self.assertEqual(january["net_savings"], Decimal("60000.00"))
        self.assertEqual(category_data[0]["name"], "Analytics rent")
        self.assertEqual(category_data[0]["total"], Decimal("60000.00"))
        self.assertEqual(category_data[0]["transaction_count"], 2)
        self.assertEqual(category_data[0]["percentage"], Decimal("85.71"))
        self.assertEqual(
            sum(category["total"] for category in category_data),
            context["total_expenses"],
        )
        self.assertEqual(daily["labels"][0], date(self.year, 1, 1).isoformat())
        self.assertEqual(daily["expenses"][0], 0)
        self.assertEqual(daily["expenses"][14], 40000)
        self.assertEqual(monthly_chart["income"][0], 100000)
        self.assertEqual(monthly_chart["expenses"][0], 40000)
        self.assertIn("Analytics rent", context["chart_data"]["categories"]["labels"])
        self.assertEqual(context["available_years"][:2], [self.year, self.year - 1])
        self.assertContains(response, "Monthly Income vs Expenses")
        self.assertContains(response, reverse("tracker:analytics"))
        self.assertContains(response, "₹1,50,000.00")

        previous_year_response = self.client.get(
            reverse("tracker:analytics"),
            {"year": str(self.year - 1)},
        )
        self.assertEqual(
            previous_year_response.context["selected_year"],
            self.year - 1,
        )
        self.assertEqual(
            previous_year_response.context["total_income"],
            Decimal("1000.00"),
        )

    def test_invalid_year_falls_back_without_breaking_analytics(self):
        response = self.client.get(
            reverse("tracker:analytics"),
            {"year": "not-a-year"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["selected_year"], self.year)
        self.assertContains(response, "Choose a year with recorded transactions")

    def test_zero_income_with_expenses_has_negative_savings_and_no_rate(self):
        self.add_transaction(
            "expense",
            "250.00",
            self.food_category,
            date(self.year, 3, 5),
        )

        response = self.client.get(reverse("tracker:analytics"))
        context = response.context

        self.assertEqual(context["total_income"], Decimal("0.00"))
        self.assertEqual(context["total_expenses"], Decimal("250.00"))
        self.assertEqual(context["net_savings"], Decimal("-250.00"))
        self.assertEqual(
            context["absolute_net_savings"],
            Decimal("250.00"),
        )
        self.assertIsNone(context["savings_rate"])
        self.assertContains(response, "Expenses exceed income")
        self.assertContains(response, "Savings rate unavailable")

    def test_monthly_insight_compares_matching_recorded_date_ranges(self):
        self.add_transaction(
            "expense",
            "500.00",
            self.food_category,
            date(self.year, 6, 5),
        )
        self.add_transaction(
            "expense",
            "400.00",
            self.food_category,
            date(self.year, 5, 5),
        )

        with patch(
            "tracker.views.timezone.localdate",
            return_value=date(self.year, 6, 10),
        ):
            response = self.client.get(
                reverse("tracker:analytics"),
                {"year": str(self.year)},
            )

        insight = next(
            item for item in response.context["insights"]
            if item["title"] == "Monthly spending observation"
        )
        self.assertEqual(insight["amount"], Decimal("500.00"))
        self.assertEqual(insight["comparison_amount"], Decimal("400.00"))
        self.assertEqual(insight["difference"], Decimal("100.00"))
        self.assertEqual(
            insight["comparison_percentage"],
            Decimal("25.00"),
        )


class CashlyDocumentTests(FinanceTestCase):
    def test_csv_attachment_is_private_and_available_to_cashly(self):
        csv_file = SimpleUploadedFile(
            "bill.csv",
            b"date,description,amount\n2026-12-12,Test Bill,1250.50\n",
            content_type="text/csv",
        )
        response = self.client.post(
            reverse("tracker:cashly_api"),
            data={"message": "Summarize this uploaded CSV.", "attachments": csv_file},
        )
        self.assertEqual(response.status_code, 200)
        document = CashlyDocument.objects.get(user=self.user)
        self.assertEqual(document.original_name, "bill.csv")
        self.assertIn("1250.5", document.extracted_text)
        self.assertIn("bill.csv", response.json()["reply"])
        self.assertIsNotNone(document.chat_message_id)
        history = self.client.get(reverse("tracker:cashly_history"))
        self.assertTrue(
            any(
                item["attachments"]
                for item in history.json()["messages"]
                if item["role"] == "user"
            )
        )

    def test_webp_attachment_is_accepted_and_processed(self):
        image_buffer = BytesIO()
        Image.new("RGB", (32, 32), (22, 76, 53)).save(
            image_buffer,
            format="WEBP",
        )
        webp_file = SimpleUploadedFile(
            "receipt.webp",
            image_buffer.getvalue(),
            content_type="image/webp",
        )
        response = self.client.post(
            reverse("tracker:cashly_api"),
            data={"message": "Summarize this uploaded image.", "attachments": webp_file},
        )
        self.assertEqual(response.status_code, 200)
        document = CashlyDocument.objects.get(user=self.user)
        self.assertEqual(document.original_name, "receipt.webp")
        self.assertEqual(document.mime_type, "image/webp")
        self.assertIn("receipt.webp", response.json()["reply"])

    def test_text_document_attachment_is_accepted(self):
        text_file = SimpleUploadedFile(
            "bill-notes.txt",
            b"Electricity bill total 1450 rupees",
            content_type="text/plain",
        )
        response = self.client.post(
            reverse("tracker:cashly_api"),
            data={"message": "Read this bill note.", "attachments": text_file},
        )
        self.assertEqual(response.status_code, 200)
        document = CashlyDocument.objects.get(user=self.user)
        self.assertIn("1450", document.extracted_text)
        self.assertIn("bill-notes.txt", response.json()["reply"])

    def test_rejects_invalid_attachment_extension(self):
        unsafe_file = SimpleUploadedFile(
            "notes.exe",
            b"MZ-invalid",
            content_type="application/octet-stream",
        )
        response = self.client.post(
            reverse("tracker:cashly_api"),
            data={"message": "Read this.", "attachments": unsafe_file},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(CashlyDocument.objects.filter(user=self.user).exists())

    def test_uploaded_document_view_and_download_are_user_private(self):
        text_file = SimpleUploadedFile(
            "private-bill.txt",
            b"Electricity 1450 rupees",
            content_type="text/plain",
        )
        upload = self.client.post(
            reverse("tracker:cashly_api"),
            data={"message": "Add this bill.", "attachments": text_file},
        )
        self.assertEqual(upload.status_code, 200)
        document = CashlyDocument.objects.get(user=self.user)

        view = self.client.get(
            reverse("tracker:cashly_document_view", args=[document.pk])
        )
        download = self.client.get(
            reverse("tracker:cashly_document_download", args=[document.pk])
        )
        self.assertEqual(view.status_code, 200)
        self.assertEqual(download.status_code, 200)

        other = get_user_model().objects.create_user(
            username="private-bill-other",
            password="test-password",
        )
        other_client = Client()
        other_client.force_login(other)
        denied_view = other_client.get(
            reverse("tracker:cashly_document_view", args=[document.pk])
        )
        denied_download = other_client.get(
            reverse("tracker:cashly_document_download", args=[document.pk])
        )
        self.assertEqual(denied_view.status_code, 404)
        self.assertEqual(denied_download.status_code, 404)

    def test_documents_are_isolated_by_user(self):
        first = CashlyDocument.objects.create(
            user=self.user,
            session_key="private-session",
            original_name="private.pdf",
            mime_type="application/pdf",
            size_bytes=12,
            extracted_text="private invoice",
        )
        other = get_user_model().objects.create_user(
            username="other-document-user",
            password="test-password",
        )
        second = CashlyDocument.objects.create(
            user=other,
            session_key="other-session",
            original_name="other.pdf",
            mime_type="application/pdf",
            size_bytes=12,
            extracted_text="other invoice",
        )
        self.assertTrue(CashlyDocument.objects.filter(user=self.user).filter(pk=first.pk).exists())
        self.assertFalse(CashlyDocument.objects.filter(user=self.user).filter(pk=second.pk).exists())


class CashlyAssistantTests(FinanceTestCase):
    def post_chat(self, client, message):
        return client.post(
            reverse("tracker:cashly_api"),
            data=json.dumps({"message": message}),
            content_type="application/json",
        )

    def complete_transaction_details(self, client, message):
        response = self.post_chat(client, message)
        for _ in range(6):
            payload = response.json()
            if payload.get("confirmation_required"):
                return response
            prompt = payload["reply"].casefold()
            if "what amount should i record" in prompt:
                answer = "500"
            elif "which existing category" in prompt:
                answer = "Food & Dining"
            elif "what date was this transaction" in prompt:
                answer = "today"
            elif "which payment method did you use" in prompt:
                answer = "cash"
            elif "would you like to add a description" in prompt:
                answer = "skip"
            else:
                self.fail(f"Unexpected transaction prompt: {payload['reply']}")
            response = self.post_chat(client, answer)
        self.fail("Cashly did not reach transaction confirmation.")

    def test_natural_grocery_purchase_is_confirmed_and_saved(self):
        groceries = Category.objects.create(name="Groceries", category_type="expense")
        self.client.get(reverse("tracker:cashly_chat"))

        with patch(
            "tracker.cashly.response_engine.predict_category",
            return_value={"label": "Groceries", "confidence": 1.0},
        ):
            response = self.post_chat(
                self.client,
                "I purchased groceries for ₹1,500 from ABC Grocery Shop using UPI.",
            )
            self.assertIn("what date was this transaction", response.json()["reply"].casefold())
            response = self.post_chat(self.client, "today")

        self.assertTrue(response.json()["confirmation_required"])
        preview = response.json()["data"]["transaction_preview"]
        self.assertEqual(preview["description"], "ABC Grocery Shop")
        self.assertEqual(preview["payment_method"], "upi")
        self.assertEqual(preview["category"], "Groceries")
        self.assertEqual(preview["amount"], "1500")

        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["saved"])
        saved = Transaction.objects.get(user=self.user)
        self.assertEqual(saved.category, groceries)
        self.assertEqual(saved.description, "ABC Grocery Shop")
        self.assertEqual(saved.payment_method, "upi")

    def test_receipt_retrieval_and_date_questions_use_real_records(self):
        utilities = Category.objects.create(
            name="Bills & Utilities",
            category_type="expense",
        )
        groceries = Category.objects.create(
            name="Groceries",
            category_type="expense",
        )
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                electricity = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("1500.00"),
                    category=utilities,
                    description="Electricity Bill",
                    date=date(2026, 12, 12),
                    payment_method="upi",
                    bill_date=date(2026, 12, 10),
                    due_date=date(2026, 12, 20),
                    receipt=SimpleUploadedFile(
                        "electricity_bill.pdf",
                        b"%PDF-1.4\ntest",
                        content_type="application/pdf",
                    ),
                )
                grocery = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("300.00"),
                    category=groceries,
                    description="ABC Supermarket",
                    date=date(2026, 12, 11),
                    payment_method="card",
                    receipt=SimpleUploadedFile(
                        "grocery_receipt.jpg",
                        b"\xff\xd8\xfftest",
                        content_type="image/jpeg",
                    ),
                )
                other = get_user_model().objects.create_user(
                    username="receipt-date-other",
                    password="test-password",
                )
                Transaction.objects.create(
                    user=other,
                    transaction_type="expense",
                    amount=Decimal("9999.00"),
                    category=utilities,
                    description="Private Electricity Bill",
                    date=date(2026, 12, 12),
                    receipt=SimpleUploadedFile(
                        "private.pdf",
                        b"%PDF-1.4\ntest",
                        content_type="application/pdf",
                    ),
                )
                self.client.get(reverse("tracker:cashly_chat"))

                pending = self.post_chat(self.client, "Add an expense of 900.")
                self.assertFalse(pending.json().get("saved", False))
                receipts = self.post_chat(self.client, "Show my receipts.")
                self.assertEqual(
                    {item["transaction_id"] for item in receipts.json()["data"]["receipts"]},
                    {electricity.pk, grocery.pk},
                )
                self.assertFalse(receipts.json().get("confirmation_required", False))

                upload = self.post_chat(
                    self.client,
                    "When did I upload my electricity bill?",
                )
                self.assertIn("uploaded on", upload.json()["reply"].casefold())
                self.assertEqual(
                    upload.json()["data"]["receipts"][0]["transaction_id"],
                    electricity.pk,
                )

                added = self.post_chat(
                    self.client,
                    "When did I add my electricty bill in this?",
                )
                self.assertIn("uploaded on", added.json()["reply"].casefold())
                self.assertEqual(
                    added.json()["data"]["receipts"][0]["transaction_id"],
                    electricity.pk,
                )

                show = self.post_chat(self.client, "Show my electricity bill.")
                self.assertEqual(
                    show.json()["data"]["receipts"][0]["filename"],
                    "electricity_bill.pdf",
                )
                self.assertEqual(
                    show.json()["data"]["receipts"][0]["bill_date"],
                    "2026-12-10",
                )
                self.assertEqual(
                    show.json()["data"]["receipts"][0]["due_date"],
                    "2026-12-20",
                )

                bill_date = self.post_chat(
                    self.client,
                    "What is the bill date of my electricity bill?",
                )
                self.assertIn("10 december 2026", bill_date.json()["reply"].casefold())

                due_date = self.post_chat(
                    self.client,
                    "What is the due date of my electricity bill?",
                )
                self.assertIn("20 december 2026", due_date.json()["reply"].casefold())

                amount = self.post_chat(
                    self.client,
                    "What is the amount of my electricity bill?",
                )
                self.assertIn("1,500", amount.json()["reply"])

                paid = self.post_chat(
                    self.client,
                    "When did I pay my electricity bill?",
                )
                self.assertIn("12 december 2026", paid.json()["reply"].casefold())

                last_payment = self.post_chat(
                    self.client,
                    "What was my last electricity payment?",
                )
                self.assertEqual(
                    last_payment.json()["data"]["transactions"][0]["id"],
                    electricity.pk,
                )

                grocery_date = self.post_chat(
                    self.client,
                    "When did I purchase groceries from the supermarket?",
                )
                self.assertEqual(
                    grocery_date.json()["data"]["transactions"][0]["id"],
                    grocery.pk,
                )
                self.assertIn("11 december 2026", grocery_date.json()["reply"].casefold())

                last_grocery = self.post_chat(
                    self.client,
                    "Show my last grocery purchase.",
                )
                self.assertEqual(
                    last_grocery.json()["data"]["transactions"][0]["id"],
                    grocery.pk,
                )

                supermarket = self.post_chat(
                    self.client,
                    "What did I spend at the supermarket?",
                )
                self.assertEqual(
                    supermarket.json()["data"]["transactions"][0]["id"],
                    grocery.pk,
                )

                uploaded_month = self.post_chat(
                    self.client,
                    "Show all receipts uploaded this month.",
                )
                self.assertEqual(
                    {item["transaction_id"] for item in uploaded_month.json()["data"]["receipts"]},
                    {electricity.pk, grocery.pk},
                )

                exact_amount = self.post_chat(
                    self.client,
                    "Find my receipt for ₹1,500.",
                )
                self.assertEqual(
                    exact_amount.json()["data"]["receipts"][0]["transaction_id"],
                    electricity.pk,
                )

                missing = self.post_chat(
                    self.client,
                    "Find my receipt for ₹9,999.",
                )
                self.assertIn(
                    "couldn't find a matching transaction or receipt",
                    missing.json()["reply"].casefold(),
                )

                self.client.get(reverse("tracker:cashly_chat"))
                refreshed = self.post_chat(self.client, "Show my electricity bill.")
                self.assertEqual(
                    refreshed.json()["data"]["receipts"][0]["transaction_id"],
                    electricity.pk,
                )
                preview = self.client.get(
                    reverse("tracker:receipt_view", args=[electricity.pk])
                )
                self.assertEqual(preview.status_code, 200)
                preview.close()

    def test_multiple_electricity_receipts_require_selection(self):
        utilities = Category.objects.create(
            name="Bills & Utilities",
            category_type="expense",
        )
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                first = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("1500.00"),
                    category=utilities,
                    description="Electricity Bill",
                    date=date(2026, 12, 12),
                    receipt=SimpleUploadedFile(
                        "electricity-one.pdf",
                        b"%PDF-1.4\ntest",
                        content_type="application/pdf",
                    ),
                )
                second = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("1600.00"),
                    category=utilities,
                    description="Electricity Bill",
                    date=date(2026, 12, 13),
                    receipt=SimpleUploadedFile(
                        "electricity-two.pdf",
                        b"%PDF-1.4\ntest",
                        content_type="application/pdf",
                    ),
                )
                self.client.get(reverse("tracker:cashly_chat"))
                response = self.post_chat(self.client, "Show my electricity bill.")
                ids = {
                    item["transaction_id"]
                    for item in response.json()["data"]["receipts"]
                }
                self.assertEqual(ids, {first.pk, second.pk})
                self.assertIn("several matching receipts", response.json()["reply"].casefold())

    def test_view_receipts_returns_exact_empty_state_message(self):
        self.client.get(reverse("tracker:cashly_chat"))
        response = self.post_chat(self.client, "Show my receipts.")
        self.assertEqual(
            response.json()["reply"],
            "You haven't uploaded any receipts yet. "
            "Upload a bill or receipt to view it here.",
        )
        self.assertEqual(response.json()["data"]["receipts"], [])

    def test_purchase_missing_details_asks_one_question_at_a_time(self):
        Category.objects.create(name="Groceries", category_type="expense")
        self.client.get(reverse("tracker:cashly_chat"))

        with patch(
            "tracker.cashly.response_engine.predict_category",
            return_value={"label": "Groceries", "confidence": 1.0},
        ):
            response = self.post_chat(
                self.client,
                "I bought vegetables for ₹300 and paid using UPI.",
            )
        self.assertIn("what date", response.json()["reply"].casefold())
        self.assertFalse(response.json().get("confirmation_required", False))

        response = self.post_chat(self.client, "today")
        self.assertIn("description", response.json()["reply"].casefold())
        response = self.post_chat(self.client, "skip")
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(Transaction.objects.count(), 0)

    def test_database_retrieval_matches_real_transactions_and_is_user_scoped(self):
        groceries = Category.objects.create(name="Groceries", category_type="expense")
        shopping = Category.objects.create(name="Shopping", category_type="expense")
        today = timezone.localdate()
        current_month = today.replace(day=1)
        previous_month = (
            date(current_month.year - 1, 12, 1)
            if current_month.month == 1
            else date(current_month.year, current_month.month - 1, 1)
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("1500.00"),
            category=groceries,
            description="ABC Grocery Shop",
            date=current_month,
            payment_method="upi",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("300.00"),
            category=groceries,
            description="ABC Grocery Shop",
            date=previous_month,
            payment_method="cash",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("2000.00"),
            category=shopping,
            description="Supermarket",
            date=current_month,
            payment_method="card",
        )
        other = get_user_model().objects.create_user(
            username="cashly-private-other",
            password="test-password",
        )
        Transaction.objects.create(
            user=other,
            transaction_type="expense",
            amount=Decimal("7777.00"),
            category=groceries,
            description="Private Shop",
            date=today,
            payment_method="upi",
        )
        self.client.get(reverse("tracker:cashly_chat"))

        with patch(
            "tracker.cashly.response_engine.predict_category",
            return_value={"label": "Groceries", "confidence": 1.0},
        ):
            latest = self.post_chat(self.client, "Show my last grocery purchase.")
            shop = self.post_chat(
                self.client,
                "Show all transactions made at ABC Grocery Shop.",
            )
            total = self.post_chat(
                self.client,
                "How much did I spend on groceries this month?",
            )
            count = self.post_chat(
                self.client,
                "How many grocery purchases did I make this month?",
            )
            compare = self.post_chat(
                self.client,
                "Compare my grocery expenses for the last two months.",
            )

        upi = self.post_chat(self.client, "Show my transactions paid through UPI.")
        exact = self.post_chat(self.client, "Show details of my ₹1,500 purchase.")
        missing = self.post_chat(self.client, "Show details of my ₹9,999 purchase.")
        private = self.post_chat(self.client, "Show details of my ₹7,777 purchase.")

        self.assertEqual(latest.json()["data"]["transactions"][0]["description"], "ABC Grocery Shop")
        self.assertEqual(len(shop.json()["data"]["transactions"]), 2)
        self.assertEqual(total.json()["data"]["expenses"], "1500")
        self.assertEqual(count.json()["data"]["count"], 1)
        self.assertIn("comparison", compare.json()["data"])
        self.assertEqual(upi.json()["data"]["transactions"][0]["payment_method"], "upi")
        self.assertEqual(exact.json()["data"]["transactions"][0]["amount"], "1500.00")
        self.assertEqual(missing.json()["data"]["transactions"], [])
        self.assertEqual(private.json()["data"]["transactions"], [])

    def test_qa_card_css_has_no_movement(self):
        css_path = Path(__file__).resolve().parents[1] / "static" / "css" / "cashly.css"
        css = css_path.read_text(encoding="utf-8")
        card_block = css.split(".cashly-qa-card {", 1)[1].split("}", 1)[0]
        hover_block = css.split(".cashly-qa-card:hover {", 1)[1].split("}", 1)[0]
        self.assertIn("transform: none !important", card_block)
        self.assertIn("animation: none !important", card_block)
        self.assertNotIn("translateY", card_block)
        self.assertNotIn("translateY", hover_block)

    def test_new_question_interrupts_pending_expense_without_saving(self):
        food = Category.objects.create(name="Food & Dining", category_type="expense")
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("800.00"),
            category=food,
            description="Existing grocery purchase",
        )
        self.client.get(reverse("tracker:cashly_chat"))

        pending = self.post_chat(self.client, "Add an expense of 900.")
        self.assertFalse(pending.json().get("saved", False))
        history = self.post_chat(self.client, "Now show my transaction history.")

        self.assertIn("Existing grocery purchase", history.json()["reply"])
        self.assertFalse(history.json().get("confirmation_required", False))
        self.assertEqual(Transaction.objects.count(), 1)

    def test_uploaded_electricity_text_bill_can_be_confirmed_and_attached(self):
        utilities = Category.objects.create(
            name="Bills & Utilities",
            category_type="expense",
        )
        text_file = SimpleUploadedFile(
            "electricity-bill.txt",
            b"Electricity bill total 1450 rupees date 2026-12-12",
            content_type="text/plain",
        )
        response = self.client.post(
            reverse("tracker:cashly_api"),
            data={
                "message": "Add this electricity bill to my expenses.",
                "attachments": text_file,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("payment method", response.json()["reply"].casefold())
        uploads = response.json()["data"]["uploads"]
        self.assertEqual(len(uploads), 1)
        self.assertEqual(uploads[0]["name"], "electricity-bill.txt")
        self.assertIn("/cashly/documents/", uploads[0]["view_url"])

        response = self.post_chat(self.client, "UPI")
        self.assertTrue(response.json()["confirmation_required"])
        response = self.post_chat(self.client, "yes")

        self.assertTrue(response.json()["saved"])
        saved = Transaction.objects.get(user=self.user)
        self.assertEqual(saved.category, utilities)
        self.assertEqual(saved.amount, Decimal("1450.00"))
        self.assertTrue(saved.receipt)

    def test_chat_page_renders_robot_navigation_and_assets(self):
        response = self.client.get(reverse("tracker:cashly_chat"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            "/static/images/cashly-robot.png?v=20261207-cashly-avatars",
        )
        self.assertContains(response, 'class="cashly-avatar"')
        self.assertContains(response, 'class="cashly-message-avatar"')
        self.assertContains(response, "cashly-nav-icon")
        self.assertContains(response, "cashly.css")
        self.assertContains(response, "cashly.js")
        self.assertContains(response, "cashly-coin-field")
        self.assertContains(response, 'id="cashlyToggle"')
        self.assertContains(response, 'id="cashlyChatBody"')
        self.assertContains(response, "Monthly Summary")
        self.assertContains(response, "View My Receipts")
        self.assertContains(response, "Upload a Bill")
        self.assertContains(response, "Add an expense with a receipt")
        self.assertNotContains(response, 'aria-hidden="true">C</span>')
        self.assertNotContains(response, "Chat functionality is not connected yet")

    def test_floating_cashly_launcher_is_present_on_public_and_app_pages(self):
        for page in (
            reverse("tracker:welcome"),
            reverse("tracker:home"),
            reverse("tracker:cashly_chat"),
        ):
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'id="cashlyWidgetLauncher"')
                self.assertContains(response, 'title="Chat with Cashly"')
                self.assertContains(response, "cashly-widget.css")
                self.assertContains(response, "cashly-widget.js")

    def test_saved_assistant_replies_render_robot_avatar(self):
        self.client.get(reverse("tracker:cashly_chat"))
        ChatMessage.objects.create(
            session_key=self.client.session.session_key,
            user=self.user,
            role="assistant",
            content="Cashly reply",
        )

        response = self.client.get(reverse("tracker:cashly_chat"))

        self.assertContains(response, "Cashly reply")
        self.assertContains(response, 'class="cashly-message-avatar"')
        self.assertContains(
            response,
            "/static/images/cashly-robot.png?v=20261207-cashly-avatars",
        )
        self.assertNotContains(response, 'aria-hidden="true">C</span>')

    def test_chat_api_returns_and_persists_assistant_reply(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        client.get(reverse("tracker:cashly_chat"))
        csrf_token = client.cookies["csrftoken"].value

        response = client.post(
            reverse("tracker:cashly_api"),
            data=json.dumps({"message": "How much did I spend this month?"}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Your expenses for", response.json()["reply"])
        self.assertEqual(
            ChatMessage.objects.filter(role="user").count(),
            1,
        )
        self.assertEqual(
            ChatMessage.objects.filter(role="assistant").count(),
            1,
        )

    def test_suggested_transaction_messages_are_classified(self):
        expense_message = "I spent ₹450 on food today"
        income_message = "I received ₹15000 salary today"

        self.assertEqual(
            predict_intent(expense_message)["label"],
            "add_expense",
        )
        self.assertEqual(
            predict_category(expense_message)["label"],
            "Food & Dining",
        )
        self.assertEqual(
            predict_intent(income_message)["label"],
            "add_income",
        )
        self.assertEqual(
            predict_category(income_message)["label"],
            "Salary",
        )

    def test_expense_suggestion_saves_only_after_confirmation(self):
        Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        client = Client()
        client.force_login(self.user)
        client.get(reverse("tracker:cashly_chat"))

        response = self.complete_transaction_details(
            client,
            "I spent ₹450 on food today",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Please confirm your transaction", response.json()["reply"])
        self.assertIn("Food & Dining", response.json()["reply"])
        self.assertEqual(Transaction.objects.count(), 0)

        confirmation = self.post_chat(client, "yes")

        self.assertEqual(confirmation.status_code, 200)
        self.assertTrue(confirmation.json()["saved"])
        self.assertEqual(Transaction.objects.count(), 1)

    def test_cashly_prompt_flows_use_database_and_confirmation(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        salary = Category.objects.create(name="Salary", category_type="income")
        self.client.get(reverse("tracker:cashly_chat"))

        greeting = self.post_chat(self.client, "Hi Cashly.")
        self.assertIn("Hello!", greeting.json()["reply"])

        proposal = self.complete_transaction_details(
            self.client,
            "I spent 500 on food.",
        )
        self.assertTrue(proposal.json()["confirmation_required"])
        self.assertEqual(Transaction.objects.count(), 0)
        canceled = self.post_chat(self.client, "Cancel the transaction.")
        self.assertIn("Canceled", canceled.json()["reply"])
        self.assertEqual(Transaction.objects.count(), 0)

        proposal = self.complete_transaction_details(
            self.client,
            "I spent 500 on food.",
        )
        saved_expense = self.post_chat(self.client, "yes")
        self.assertTrue(saved_expense.json()["saved"])
        expense = Transaction.objects.get()
        self.assertEqual(expense.category, food)
        self.assertEqual(expense.amount, Decimal("500"))

        income_proposal = self.complete_transaction_details(
            self.client,
            "Add 25000 as salary.",
        )
        self.assertTrue(income_proposal.json()["confirmation_required"])
        saved_income = self.post_chat(self.client, "yes")
        self.assertTrue(saved_income.json()["saved"])
        income = Transaction.objects.get(transaction_type="income")
        self.assertEqual(income.category, salary)

        balance = self.post_chat(self.client, "Show my balance.")
        self.assertIn("₹24,500.00", balance.json()["reply"])
        monthly = self.post_chat(self.client, "Show my expenses this month.")
        self.assertIn("₹500.00", monthly.json()["reply"])
        category = self.post_chat(self.client, "How much did I spend on food?")
        self.assertIn("Food & Dining", category.json()["reply"])
        self.assertIn("₹500.00", category.json()["reply"])
        history = self.client.get(reverse("tracker:cashly_history"))
        self.assertEqual(history.status_code, 200)
        self.assertTrue(
            any(item["role"] == "user" for item in history.json()["messages"])
        )

        saving = self.post_chat(self.client, "Give me saving tips.")
        self.assertNotIn("Sources:", saving.json()["reply"])
        self.assertIn("Save smarter", saving.json()["reply"])
        self.assertIn("Food & Dining", saving.json()["reply"])
        budget = self.post_chat(self.client, "How can I manage my monthly budget?")
        self.assertNotIn("Sources:", budget.json()["reply"])
        unusual = self.post_chat(self.client, "Detect unusual expenses.")
        self.assertIn("at least 8", unusual.json()["reply"])

        clear = self.post_chat(self.client, "Clear my chat.")
        self.assertTrue(clear.json()["cleared"])
        self.assertEqual(Transaction.objects.count(), 2)
        self.assertFalse(ChatMessage.objects.filter(is_deleted=False).exists())

    def test_income_and_expense_collection_validates_each_field_and_supports_edits(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        self.client.get(reverse("tracker:cashly_chat"))

        response = self.post_chat(self.client, "Add expense.")
        self.assertIn("What amount should I record", response.json()["reply"])
        self.assertEqual(Transaction.objects.count(), 0)

        steps = [
            ("750", "Which existing category"),
            ("Food & Dining", "What date was this transaction"),
            ("2026-12-07", "Which payment method did you use"),
            ("UPI", "Would you like to add a description"),
            ("Lunch with team", "Please confirm your transaction"),
        ]
        for answer, expected_prompt in steps:
            response = self.post_chat(self.client, answer)
            self.assertIn(expected_prompt, response.json()["reply"])
            self.assertEqual(Transaction.objects.count(), 0)

        edited = self.post_chat(self.client, "edit amount to ₹800")
        self.assertTrue(edited.json()["confirmation_required"])
        self.assertIn("₹800.00", edited.json()["reply"])
        edited = self.post_chat(
            self.client,
            "edit description to Lunch With Team",
        )
        self.assertIn("Lunch With Team", edited.json()["reply"])
        self.assertEqual(Transaction.objects.count(), 0)

        saved = self.post_chat(self.client, "yes")
        self.assertTrue(saved.json()["saved"])
        transaction = Transaction.objects.get()
        self.assertEqual(transaction.amount, Decimal("800.00"))
        self.assertEqual(transaction.category, food)
        self.assertEqual(transaction.date, date(2026, 12, 7))
        self.assertEqual(transaction.payment_method, "upi")
        self.assertEqual(transaction.description, "Lunch With Team")

    def test_income_budget_and_savings_answers_use_saved_records(self):
        today = timezone.localdate()
        salary = Category.objects.create(name="Salary", category_type="income")
        food = Category.objects.create(name="Food & Dining", category_type="expense")
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount="2400.00",
            category=salary,
            description="Pay",
            date=today,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="350.00",
            category=food,
            description="Lunch",
            date=today,
        )
        Budget.objects.create(
            user=self.user,
            category=food,
            month=today.month,
            year=today.year,
            amount="1000.00",
        )
        SavingsGoal.objects.create(
            user=self.user,
            title="Rainy day",
            target_amount="5000.00",
            saved_amount="1200.00",
        )
        self.client.get(reverse("tracker:cashly_chat"))

        income = self.post_chat(self.client, "Show my income this month.")
        budgets = self.post_chat(self.client, "Show my budget status.")
        savings = self.post_chat(self.client, "Show my savings goals.")

        self.assertIn("₹2,400.00", income.json()["reply"])
        self.assertIn("Food & Dining", budgets.json()["reply"])
        self.assertIn("₹350.00", budgets.json()["reply"])
        self.assertIn("Rainy day", savings.json()["reply"])
        self.assertIn("₹1,200.00", savings.json()["reply"])

    def test_local_rag_returns_source_documents(self):
        result = retrieve("How do I build an emergency fund?")

        self.assertTrue(result["context"])
        self.assertIn("emergency_fund.txt", result["sources"])
        self.assertIn(
            result["embedding_type"],
            {"chromadb_local_dense", "sentence_transformer_chromadb"},
        )

    def test_local_rag_rejects_irrelevant_queries_and_avoids_duplicate_chunks(self):
        from tracker.cashly.rag_engine import build_index

        first_count = build_index()
        second_count = build_index()
        self.assertEqual(first_count, second_count)

        irrelevant = retrieve("quantum astrophysics black hole singularity")
        self.assertEqual(irrelevant["matches"], [])
        self.assertEqual(irrelevant["sources"], [])
        self.assertEqual(irrelevant["context"], "")

    def test_authenticated_chat_history_is_scoped_to_user(self):
        user_model = get_user_model()
        first_user = user_model.objects.create_user(
            username="cashly-first",
            password="test-password",
        )
        second_user = user_model.objects.create_user(
            username="cashly-second",
            password="test-password",
        )
        client = Client()
        client.force_login(first_user)
        client.get(reverse("tracker:cashly_chat"))
        response = self.post_chat(client, "Hello Cashly.")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(ChatMessage.objects.filter(user=first_user).exists())

        client.force_login(second_user)
        history = client.get(reverse("tracker:cashly_history"))
        self.assertEqual(history.json()["messages"], [])
        self.assertFalse(ChatMessage.objects.filter(user=second_user).exists())

    def test_delete_one_chat_message_preserves_other_messages_and_transactions(self):
        self.client.get(reverse("tracker:cashly_chat"))
        first = self.post_chat(self.client, "Hello Cashly.")
        self.assertEqual(first.status_code, 200)
        user_message = ChatMessage.objects.get(role="user")
        assistant_message = ChatMessage.objects.get(role="assistant")

        category = Category.objects.create(
            name="Delete chat test",
            category_type="expense",
        )
        transaction = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="125.00",
            category=category,
            description="Unrelated transaction",
            date=timezone.localdate(),
        )

        response = self.client.post(
            reverse("tracker:cashly_delete_message", args=[user_message.pk]),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["deleted"])
        user_message.refresh_from_db()
        self.assertTrue(user_message.is_deleted)
        self.assertTrue(ChatMessage.objects.filter(pk=assistant_message.pk).exists())
        self.assertTrue(Transaction.objects.filter(pk=transaction.pk).exists())

        history = self.client.get(reverse("tracker:cashly_history"))
        history_ids = [item["id"] for item in history.json()["messages"]]
        self.assertNotIn(user_message.pk, history_ids)
        self.assertIn(assistant_message.pk, history_ids)

    def test_deleting_pending_transaction_message_resets_workflow_without_saving(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        self.client.get(reverse("tracker:cashly_chat"))
        user_message = ChatMessage.objects.create(
            session_key=self.client.session.session_key,
            user=self.user,
            role="user",
            content="I spent 900 on food.",
        )
        session = self.client.session
        session["cashly_pending"] = {
            "transaction_type": "expense",
            "amount": "900",
            "category_id": food.pk,
            "category_name": food.name,
            "missing": "date",
            "awaiting_confirmation": False,
        }
        session["cashly_pending_owner"] = self.user.pk
        session.save()

        deleted = self.client.post(
            reverse("tracker:cashly_delete_message", args=[user_message.pk]),
            data="{}",
            content_type="application/json",
        )

        self.assertEqual(deleted.status_code, 200)
        self.assertTrue(deleted.json()["pending_reset"])
        self.assertEqual(
            self.client.session.get("cashly_pending"),
            None,
        )
        self.assertFalse(Transaction.objects.filter(category=food).exists())

    def test_deleting_unrelated_message_preserves_active_workflow(self):
        food = Category.objects.create(
            name="Preserved workflow food",
            category_type="expense",
        )
        self.client.get(reverse("tracker:cashly_chat"))
        unrelated = ChatMessage.objects.create(
            session_key=self.client.session.session_key,
            user=self.user,
            role="user",
            content="An unrelated old message.",
        )
        session = self.client.session
        session["cashly_pending"] = {
            "transaction_type": "expense",
            "amount": "900",
            "category_id": food.pk,
            "category_name": food.name,
            "missing": "date",
            "awaiting_confirmation": False,
            "owner_message_id": unrelated.pk + 1000,
        }
        session["cashly_pending_owner"] = self.user.pk
        session.save()

        deleted = self.client.post(
            reverse("tracker:cashly_delete_message", args=[unrelated.pk]),
            data="{}",
            content_type="application/json",
        )

        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(deleted.json()["pending_reset"])
        self.assertEqual(
            self.client.session.get("cashly_pending")["owner_message_id"],
            unrelated.pk + 1000,
        )

    def test_user_cannot_delete_another_users_chat_message(self):
        user_model = get_user_model()
        other_user = user_model.objects.create_user(
            username="cashly-delete-other",
            password="test-password",
        )
        other_client = Client()
        other_client.force_login(other_user)
        other_client.get(reverse("tracker:cashly_chat"))
        other_reply = self.post_chat(other_client, "Private Cashly message.")
        self.assertEqual(other_reply.status_code, 200)
        private_message = ChatMessage.objects.filter(user=other_user, role="user").get()

        self.client.force_login(self.user)
        response = self.client.post(
            reverse("tracker:cashly_delete_message", args=[private_message.pk]),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)
        private_message.refresh_from_db()
        self.assertFalse(private_message.is_deleted)

    def test_finance_records_and_chat_actions_are_scoped_to_signed_in_user(self):
        other_user = get_user_model().objects.create_user(
            username="finance-other-user",
            password="test-password",
        )
        food = Category.objects.create(
            name="Private food",
            category_type="expense",
        )
        private_record = Transaction.objects.create(
            user=other_user,
            transaction_type="expense",
            amount="900.00",
            category=food,
            description="Other account record",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount="1200.00",
            category=Category.objects.create(
                name="Private salary",
                category_type="income",
            ),
            description="Current account record",
        )

        self.client.get(reverse("tracker:cashly_chat"))
        balance = self.post_chat(self.client, "Show my balance.")
        self.assertIn("₹1,200.00", balance.json()["reply"])
        self.assertNotIn("₹900.00", balance.json()["reply"])

        delete_response = self.post_chat(
            self.client,
            f"Delete transaction #{private_record.pk}",
        )
        self.assertIn("couldn't find", delete_response.json()["reply"])
        self.assertTrue(
            Transaction.objects.filter(pk=private_record.pk, user=other_user).exists()
        )
        self.assertEqual(
            self.client.get(
                reverse("tracker:edit_transaction", args=[private_record.pk])
            ).status_code,
            404,
        )

    def test_cashly_requires_authentication_for_financial_endpoints(self):
        anonymous = Client()
        response = self.post_chat(anonymous, "Show my balance.")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            anonymous.get(reverse("tracker:cashly_history")).status_code,
            302,
        )
        self.assertEqual(
            anonymous.get(reverse("tracker:home")).status_code,
            302,
        )

    def test_cashly_filters_transaction_history_and_finds_last_expense(self):
        today = timezone.localdate()
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        older = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="100.00",
            category=food,
            description="Older cash meal",
            payment_method="cash",
            date=today - timedelta(days=1),
        )
        latest = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="250.00",
            category=food,
            description="Latest UPI meal",
            payment_method="upi",
            date=today,
        )
        self.client.get(reverse("tracker:cashly_chat"))

        filtered = self.post_chat(
            self.client,
            "Show my UPI expenses from this month.",
        )
        records = filtered.json()["data"]["transactions"]
        self.assertEqual([item["id"] for item in records], [latest.pk])

        delete = self.post_chat(self.client, "Delete my last expense.")
        self.assertTrue(delete.json()["confirmation_required"])
        self.assertIn("Delete this transaction?", delete.json()["reply"])
        self.assertIn(latest.description, delete.json()["reply"])
        self.assertTrue(Transaction.objects.filter(pk=latest.pk).exists())
        deleted = self.post_chat(self.client, "yes")
        self.assertTrue(deleted.json()["deleted"])
        self.assertTrue(Transaction.objects.filter(pk=older.pk).exists())

        edit = self.post_chat(self.client, "Edit my last expense.")
        self.assertIn("Which field", edit.json()["reply"])
        self.post_chat(self.client, "description")
        confirmation = self.post_chat(self.client, "Revised cash meal")
        self.assertTrue(confirmation.json()["confirmation_required"])
        updated = self.post_chat(self.client, "yes")
        self.assertTrue(updated.json()["updated"])
        older.refresh_from_db()
        self.assertEqual(older.description, "Revised cash meal")

    def test_cashly_calculates_period_savings_from_recorded_cash_flow(self):
        salary = Category.objects.create(
            name="Recorded income",
            category_type="income",
        )
        expenses = Category.objects.create(
            name="Recorded expense",
            category_type="expense",
        )
        today = timezone.localdate()
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount=Decimal("3000.00"),
            category=salary,
            description="Recorded salary",
            date=today,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("1250.00"),
            category=expenses,
            description="Recorded spending",
            date=today,
        )

        reply = self.post_chat(
            self.client,
            "How much did I save this year?",
        ).json()

        self.assertIn("₹1,750.00", reply["reply"])
        self.assertEqual(Decimal(reply["data"]["net_savings"]), Decimal("1750.00"))

    def test_spending_analysis_exposes_database_category_shares_for_chart(self):
        today = timezone.localdate()
        food = Category.objects.create(
            name="Chart food",
            category_type="expense",
        )
        shopping = Category.objects.create(
            name="Chart shopping",
            category_type="expense",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("1000.00"),
            category=food,
            description="Food expense",
            date=today,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("500.00"),
            category=shopping,
            description="Shopping expense",
            date=today,
        )

        response = self.post_chat(self.client, "Analyze my spending.").json()
        chart_rows = response["data"]["category_breakdown"]

        self.assertEqual(
            [row["name"] for row in chart_rows],
            ["Chart food", "Chart shopping"],
        )
        self.assertEqual(
            Decimal(chart_rows[0]["percentage"]),
            Decimal("1000") * Decimal("100") / Decimal("1500"),
        )

    def test_daily_and_yearly_summaries_only_use_matching_database_dates(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        today = timezone.localdate()
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("125.00"),
            category=food,
            description="Today meal",
            date=today,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("75.00"),
            category=food,
            description="Older meal",
            date=date(today.year - 1, 1, 1),
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("90.00"),
            category=food,
            description="Last month's meal",
            date=today.replace(day=1) - timedelta(days=1),
        )
        self.client.get(reverse("tracker:cashly_chat"))

        daily = self.post_chat(self.client, "How much did I spend today?")
        yearly = self.post_chat(self.client, "Show my expenses this year.")
        previous_month = self.post_chat(
            self.client,
            "How much did I spend last month?",
        )
        self.assertIn("₹125.00", daily.json()["reply"])
        self.assertIn("₹215.00", yearly.json()["reply"])
        self.assertIn("₹90.00", previous_month.json()["reply"])

    def test_cashly_understands_weekly_summary_followups_from_chat_history(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        today = timezone.localdate()
        last_week = today - timedelta(days=today.weekday() + 7)
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("60.00"),
            category=food,
            description="Last week meal",
            date=last_week,
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("100.00"),
            category=food,
            description="Today meal",
            date=today,
        )
        self.client.get(reverse("tracker:cashly_chat"))

        self.post_chat(self.client, "How much did I spend this month?")
        followup = self.post_chat(self.client, "And what about last week?")

        self.assertIn("₹60.00", followup.json()["reply"])
        self.assertNotIn("₹100.00", followup.json()["reply"])

    def test_cashly_compares_spending_with_budget_and_personalizes_saving_tips(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        today = timezone.localdate()
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("800.00"),
            category=food,
            description="Restaurant meals",
            date=today,
        )
        Budget.objects.create(
            user=self.user,
            category=food,
            month=today.month,
            year=today.year,
            amount=Decimal("500.00"),
        )
        self.client.get(reverse("tracker:cashly_chat"))

        concern = self.post_chat(self.client, "Am I spending too much?")
        category_concern = self.post_chat(
            self.client,
            "Am I spending too much on Food & Dining?",
        )
        suggestion = self.post_chat(self.client, "How can I save more?")

        self.assertIn("₹300.00 over its ₹500.00 budget", concern.json()["reply"])
        self.assertIn(
            "₹300.00 over your ₹500.00 category budget",
            category_concern.json()["reply"],
        )
        self.assertIn("Food & Dining", suggestion.json()["reply"])
        self.assertIn("₹800.00", suggestion.json()["reply"])
        self.assertIn("₹720.00", suggestion.json()["reply"])
        self.assertIn("₹300.00 over", suggestion.json()["reply"])
        self.assertNotIn("Sources:", suggestion.json()["reply"])

    def test_cashly_intent_rules_cover_all_requested_message_examples(self):
        examples = {
            "Hi Cashly.": "greeting",
            "Show my balance.": "balance",
            "I spent 500 on food.": "add_expense",
            "Add 25000 as salary.": "add_income",
            "Show my expenses this month.": "monthly_summary",
            "How much did I spend on shopping?": "category_summary",
            "Where am I spending the most?": "category_summary",
            "Show my income this month.": "income_summary",
            "Show my savings goals.": "savings_summary",
            "Show my budget status.": "budgets_summary",
            "Show my latest income transactions.": "transaction_history",
            "Show today's transactions.": "transaction_history",
            "Compare this month with last month.": "spending_analysis",
            "How much did I save this year?": "net_savings_summary",
            "How much did I spend last month?": "monthly_summary",
            "Show my recent transactions.": "transaction_history",
            "Give me saving tips.": "saving_tips",
            "How can I reduce my expenses?": "saving_tips",
            "How can I save on expenditure?": "saving_tips",
            "Show my future budget.": "saving_tips",
            "Create my next month spending plan.": "saving_tips",
            "How can I manage my monthly budget?": "budget_advice",
            "Detect unusual expenses.": "anomaly_check",
        }
        for message, expected_intent in examples.items():
            with self.subTest(message=message):
                self.assertEqual(predict_intent(message)["label"], expected_intent)

    def test_budget_goal_and_recurring_expense_are_saved_only_after_confirmation(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        self.client.get(reverse("tracker:cashly_chat"))

        response = self.post_chat(self.client, "Set a budget.")
        for answer in ("2500", food.name, str(timezone.localdate().month), str(timezone.localdate().year)):
            response = self.post_chat(self.client, answer)
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(Budget.objects.count(), 0)
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["saved"])
        self.assertEqual(Budget.objects.get().amount, Decimal("2500.00"))

        response = self.post_chat(self.client, "Set a savings goal.")
        for answer in ("Emergency fund", "10000", "2500", "skip"):
            response = self.post_chat(self.client, answer)
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(SavingsGoal.objects.count(), 0)
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["saved"])
        self.assertEqual(SavingsGoal.objects.get().saved_amount, Decimal("2500.00"))

        response = self.post_chat(self.client, "Add a recurring expense.")
        for answer in ("expense", "Internet", "999", food.name, "monthly", "2026-12-20", "UPI"):
            response = self.post_chat(self.client, answer)
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(RecurringExpense.objects.count(), 0)
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["saved"])
        self.assertEqual(RecurringExpense.objects.get().frequency, "monthly")
        recurring = RecurringExpense.objects.get()
        response = self.post_chat(
            self.client,
            f"Delete recurring expense #{recurring.pk}",
        )
        self.assertTrue(response.json()["confirmation_required"])
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["deleted"])
        self.assertFalse(RecurringExpense.objects.exists())

    def test_cashly_receipt_request_returns_only_owned_matching_receipt(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                owned = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("3000.00"),
                    category=food,
                    description="Grocery Shopping",
                    date=date(2026, 12, 11),
                    receipt=SimpleUploadedFile(
                        "grocery.jpg",
                        b"\xff\xd8\xfftest",
                        content_type="image/jpeg",
                    ),
                )
                other_user = get_user_model().objects.create_user(
                    username="other-receipt-user",
                    password="test-password",
                )
                other_category = Category.objects.create(
                    name="Travel",
                    category_type="expense",
                )
                other = Transaction.objects.create(
                    user=other_user,
                    transaction_type="expense",
                    amount=Decimal("3000.00"),
                    category=other_category,
                    description="Other grocery bill",
                    date=date(2026, 12, 11),
                    receipt=SimpleUploadedFile(
                        "other.jpg",
                        b"\xff\xd8\xfftest",
                        content_type="image/jpeg",
                    ),
                )

                response = self.post_chat(
                    self.client,
                    "Show my grocery bill.",
                )
                response_data = response.json()
                receipts = response_data["data"]["receipts"]
                self.assertEqual(len(receipts), 1)
                self.assertEqual(receipts[0]["transaction_id"], owned.pk)
                self.assertNotEqual(receipts[0]["transaction_id"], other.pk)
                self.assertIn("/receipts/", response_data["data"]["receipts"][0]["view_url"])

                denied = self.client.get(
                    reverse("tracker:receipt_view", args=[other.pk])
                )
                self.assertEqual(denied.status_code, 404)

    def test_cashly_receipt_matching_supports_multiple_date_amount_and_missing_cases(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        utilities = Category.objects.create(
            name="Bills & Utilities",
            category_type="expense",
        )
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                first = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("3000.00"),
                    category=food,
                    description="Grocery Shopping",
                    date=date(2026, 12, 5),
                    receipt=SimpleUploadedFile(
                        "grocery-december.jpg",
                        b"\xff\xd8\xfftest",
                        content_type="image/jpeg",
                    ),
                )
                second = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("3000.00"),
                    category=food,
                    description="Grocery Market",
                    date=date(2026, 12, 18),
                    receipt=SimpleUploadedFile(
                        "grocery-market.jpg",
                        b"\xff\xd8\xfftest",
                        content_type="image/jpeg",
                    ),
                )
                electricity = Transaction.objects.create(
                    user=self.user,
                    transaction_type="expense",
                    amount=Decimal("1450.00"),
                    category=utilities,
                    description="Electricity Bill",
                    date=date(2026, 12, 20),
                )

                december = self.post_chat(
                    self.client,
                    "Show my December 2026 grocery bills.",
                )
                december_receipts = december.json()["data"]["receipts"]
                self.assertEqual(
                    {item["transaction_id"] for item in december_receipts},
                    {first.pk, second.pk},
                )

                amount = self.post_chat(
                    self.client,
                    "Show my ₹3000 bill.",
                )
                amount_data = amount.json()
                self.assertEqual(len(amount_data["data"]["receipts"]), 2)

                follow_up = self.post_chat(
                    self.client,
                    "Download it.",
                )
                self.assertIn("download", follow_up.json()["reply"].casefold())
                self.assertTrue(follow_up.json()["data"]["receipts"])

                missing = self.post_chat(
                    self.client,
                    "Show my electricity bill.",
                )
                missing_reply = missing.json()["reply"]
                self.assertIn("no bill or receipt", missing_reply.casefold())
                self.assertEqual(missing.json()["data"]["receipts"], [])

    def test_transaction_edit_delete_and_duplicate_prevention_require_confirmation(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        original = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="500.00",
            category=food,
            description="Food & Dining",
            date=timezone.localdate(),
            payment_method="cash",
        )
        self.client.get(reverse("tracker:cashly_chat"))
        history = self.post_chat(self.client, "Show my transaction history.")
        history_reply = history.json()["reply"]
        self.assertIn(f"#{original.pk}", history_reply)
        self.assertIn(original.category.name, history_reply)
        self.assertIn(original.description, history_reply)

        response = self.post_chat(self.client, f"Edit transaction #{original.pk}")
        response = self.post_chat(self.client, "amount")
        response = self.post_chat(self.client, "650")
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(Transaction.objects.get().amount, Decimal("500.00"))
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["updated"])
        self.assertEqual(Transaction.objects.get().amount, Decimal("650.00"))

        response = self.complete_transaction_details(
            self.client,
            "I spent ₹650 on food today",
        )
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["duplicate"])
        self.assertEqual(Transaction.objects.count(), 1)

        response = self.post_chat(self.client, f"Delete transaction #{original.pk}")
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(Transaction.objects.count(), 1)
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["deleted"])
        self.assertEqual(Transaction.objects.count(), 0)

    def test_payment_method_analysis_uses_expense_records(self):
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="400.00",
            category=food,
            description="Cash lunch",
            payment_method="cash",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount="600.00",
            category=food,
            description="UPI lunch",
            payment_method="upi",
        )
        response = self.post_chat(self.client, "Show spending by payment method.")
        self.assertIn("UPI: ₹600.00", response.json()["reply"])
        self.assertIn("Cash: ₹400.00", response.json()["reply"])

    def test_savings_contribution_and_budget_deletion_are_confirmed(self):
        goal = SavingsGoal.objects.create(
            user=self.user,
            title="Emergency fund",
            target_amount="2000.00",
            saved_amount="500.00",
        )
        today = timezone.localdate()
        budget = Budget.objects.create(
            user=self.user,
            amount="1200.00",
            month=today.month,
            year=today.year,
        )
        self.client.get(reverse("tracker:cashly_chat"))

        response = self.post_chat(self.client, f"Edit budget #{budget.pk}")
        response = self.post_chat(self.client, "amount")
        response = self.post_chat(self.client, "1500")
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(Budget.objects.get(pk=budget.pk).amount, Decimal("1200.00"))
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["updated"])
        self.assertEqual(Budget.objects.get(pk=budget.pk).amount, Decimal("1500.00"))

        response = self.post_chat(
            self.client,
            f"Add money to savings goal #{goal.pk}",
        )
        response = self.post_chat(self.client, "250")
        self.assertTrue(response.json()["confirmation_required"])
        self.assertEqual(SavingsGoal.objects.get(pk=goal.pk).saved_amount, Decimal("500.00"))
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["updated"])
        self.assertEqual(SavingsGoal.objects.get(pk=goal.pk).saved_amount, Decimal("750.00"))

        response = self.post_chat(self.client, f"Delete budget #{budget.pk}")
        self.assertTrue(response.json()["confirmation_required"])
        self.assertTrue(Budget.objects.filter(pk=budget.pk).exists())
        response = self.post_chat(self.client, "yes")
        self.assertTrue(response.json()["deleted"])
        self.assertFalse(Budget.objects.filter(pk=budget.pk).exists())

    def test_natural_view_filters_smart_edit_forecast_and_empty_db(self):
        food = Category.objects.create(name="Food & Dining", category_type="expense")
        travel = Category.objects.create(name="Travel", category_type="expense")
        salary = Category.objects.create(name="Salary", category_type="income")
        freelance = Category.objects.create(name="Freelance", category_type="income")
        today = timezone.localdate()

        # Empty DB handling
        empty_balance = self.post_chat(self.client, "What is my current balance?").json()
        self.assertIn("₹0.00", empty_balance["reply"])
        empty_forecast = self.post_chat(self.client, "Forecast my next month's expenses.").json()
        self.assertFalse(empty_forecast["data"]["eligible"])

        # Seed known records across 2 months
        last_month = today.replace(day=1) - timedelta(days=1)
        t1 = Transaction.objects.create(
            user=self.user, transaction_type="expense", amount=Decimal("450.00"),
            category=food, description="Food expense", date=today, payment_method="upi",
        )
        t2 = Transaction.objects.create(
            user=self.user, transaction_type="expense", amount=Decimal("1500.00"),
            category=travel, description="Train ticket", date=last_month, payment_method="card",
        )
        inc = Transaction.objects.create(
            user=self.user, transaction_type="income", amount=Decimal("25000.00"),
            category=salary, description="Monthly salary", date=today, payment_method="bank",
        )

        # View filters
        above_1000 = self.post_chat(self.client, "Show transactions above ₹1,000.").json()
        self.assertEqual([item["id"] for item in above_1000["data"]["transactions"]], [inc.pk, t2.pk])

        food_only = self.post_chat(self.client, "Show my food expenses.").json()
        self.assertEqual([item["id"] for item in food_only["data"]["transactions"]], [t1.pk])

        all_exp = self.post_chat(self.client, "Show all my expenses.").json()
        self.assertEqual(len(all_exp["data"]["transactions"]), 2)

        # Smart edit: "Change my food expense to ₹600."
        edit_resp = self.post_chat(self.client, "Change my food expense to ₹600.").json()
        self.assertTrue(edit_resp["confirmation_required"])
        self.assertIn("transaction_preview", edit_resp["data"])
        self.assertEqual(Decimal(edit_resp["data"]["transaction_preview"]["amount"]), Decimal("600.00"))
        self.post_chat(self.client, "yes")
        t1.refresh_from_db()
        self.assertEqual(t1.amount, Decimal("600.00"))

        # Smart edit: "Change the category of my last income."
        cat_edit = self.post_chat(self.client, "Change the category of my last income.").json()
        self.assertIn("category", cat_edit["reply"].casefold())
        confirm_cat = self.post_chat(self.client, "Freelance").json()
        self.assertTrue(confirm_cat["confirmation_required"])
        self.post_chat(self.client, "yes")
        inc.refresh_from_db()
        self.assertEqual(inc.category, freelance)

        # Expense forecast with 2 months of data: (600 + 1500) / 2 = 1050.00
        forecast = self.post_chat(self.client, "Forecast my next month's expenses.").json()
        self.assertTrue(forecast["data"]["eligible"])
        self.assertEqual(Decimal(forecast["data"]["estimated_amount"]), Decimal("1050.00"))

        # Invalid negative amount rejected
        neg = self.post_chat(self.client, "Add an expense.")
        self.assertIn("What amount", neg.json()["reply"])
        bad_amt = self.post_chat(self.client, "-500")
        self.assertIn("positive amount", bad_amt.json()["reply"].casefold())
        self.post_chat(self.client, "cancel")

    def test_cashly_transaction_lookup_returns_all_database_fields_and_context(self):
        groceries = Category.objects.create(
            name="Groceries",
            category_type="expense",
        )
        uploaded_at = timezone.now() - timedelta(days=8)
        first = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("1250.00"),
            category=groceries,
            description="FreshMart Supermarket",
            date=timezone.localdate() - timedelta(days=30),
            payment_method="upi",
            notes="Weekly household groceries",
            receipt="receipts/supermarket-june.pdf",
        )
        second = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("750.00"),
            category=groceries,
            description="City Grocery Shop",
            date=timezone.localdate() - timedelta(days=20),
            payment_method="cash",
            notes="Produce",
            receipt="receipts/grocery-shop.pdf",
        )
        Transaction.objects.filter(pk=first.pk).update(
            receipt_uploaded_at=uploaded_at,
        )
        other_user = get_user_model().objects.create_user(
            username="transaction-lookup-private",
            password="test-password",
        )
        Transaction.objects.create(
            user=other_user,
            transaction_type="expense",
            amount=Decimal("9999.00"),
            category=groceries,
            description="Private Supermarket",
            payment_method="upi",
            receipt=SimpleUploadedFile(
                "private-supermarket.pdf",
                b"%PDF-1.4\nprivate",
                content_type="application/pdf",
            ),
        )
        self.client.get(reverse("tracker:cashly_chat"))

        details = self.post_chat(
            self.client,
            "Show all details of my supermarket purchase.",
        ).json()
        transactions = details["data"]["transactions"]
        self.assertEqual({row["id"] for row in transactions}, {first.pk, second.pk})
        first_details = next(row for row in transactions if row["id"] == first.pk)
        self.assertEqual(first_details["transaction_date"], first.date.isoformat())
        self.assertEqual(first_details["amount"], "1250.00")
        self.assertEqual(first_details["category"], "Groceries")
        self.assertEqual(first_details["description"], "FreshMart Supermarket")
        self.assertEqual(first_details["payment_method"], "upi")
        self.assertEqual(first_details["notes"], "Weekly household groceries")
        self.assertEqual(first_details["receipt_filename"], "supermarket-june.pdf")
        self.assertTrue(first_details["receipt_view_url"])
        self.assertIn("Not separately recorded", details["reply"])

        payment_followup = self.post_chat(
            self.client,
            "Which payment method did I use?",
        ).json()
        self.assertEqual(
            {row["id"] for row in payment_followup["data"]["transactions"]},
            {first.pk, second.pk},
        )
        upi = self.post_chat(
            self.client,
            "Did I pay for groceries using UPI?",
        ).json()
        self.assertEqual(
            [row["id"] for row in upi["data"]["transactions"]],
            [first.pk],
        )

        upload_date = self.post_chat(
            self.client,
            "When did I upload my supermarket bill?",
        ).json()
        self.assertEqual(
            {row["transaction_id"] for row in upload_date["data"]["receipts"]},
            {first.pk, second.pk},
        )
        first_receipt = next(
            row for row in upload_date["data"]["receipts"]
            if row["transaction_id"] == first.pk
        )
        self.assertEqual(first_receipt["uploaded_at"][:10], uploaded_at.date().isoformat())
        self.assertNotEqual(first_receipt["uploaded_at"][:10], first.date.isoformat())

    def test_cashly_monthly_savings_plan_uses_actual_completed_month(self):
        salary = Category.objects.create(
            name="Monthly salary",
            category_type="income",
        )
        food = Category.objects.create(
            name="Food & Dining",
            category_type="expense",
        )
        shopping = Category.objects.create(
            name="Shopping",
            category_type="expense",
        )
        rent = Category.objects.create(
            name="Rent",
            category_type="expense",
        )
        subscriptions = Category.objects.create(
            name="Subscriptions",
            category_type="expense",
        )
        recurring = RecurringExpense.objects.create(
            user=self.user,
            title="Monthly streaming",
            amount=Decimal("1000.00"),
            category=subscriptions,
            payment_method="card",
            frequency="monthly",
            next_date=date(2026, 3, 1),
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount=Decimal("10000.00"),
            category=salary,
            description="Salary",
            date=date(2026, 2, 1),
        )
        for amount, category, description, recurring_source in (
            ("1000.00", food, "Dinner", None),
            ("2000.00", shopping, "Clothing", None),
            ("3000.00", rent, "Monthly rent", None),
            ("1000.00", subscriptions, "Streaming", recurring),
        ):
            Transaction.objects.create(
                user=self.user,
                transaction_type="expense",
                amount=Decimal(amount),
                category=category,
                description=description,
                date=date(2026, 2, 10),
                recurring_source=recurring_source,
            )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("5000.00"),
            category=rent,
            description="Previous month rent",
            date=date(2026, 1, 10),
        )
        self.client.get(reverse("tracker:cashly_chat"))

        with patch(
            "tracker.cashly.response_engine.timezone.localdate",
            return_value=date(2026, 3, 15),
        ):
            analysis = self.post_chat(
                self.client,
                "Analyze my previous month's expenditure.",
            ).json()
            savings_plan = self.post_chat(
                self.client,
                "How can I save more money next month?",
            ).json()
            future_budget = self.post_chat(
                self.client,
                "Show my future budget.",
            ).json()
            personalized_budget = self.post_chat(
                self.client,
                "How can I manage my monthly budget?",
            ).json()
            category_advice = self.post_chat(
                self.client,
                "Which category should I reduce spending on?",
            ).json()
            plan_request = self.post_chat(
                self.client,
                "Create a realistic monthly savings plan.",
            ).json()

        data = analysis["data"]
        self.assertEqual(data["period"], "February 2026")
        self.assertEqual(data["total_income"], "10000")
        self.assertEqual(data["total_expenses"], "7000")
        self.assertEqual(data["savings"], "3000")
        self.assertEqual(Decimal(data["savings_rate"]), Decimal("30"))
        self.assertEqual(data["average_daily_expense"], "250.00")
        self.assertEqual(data["highest_spending_category"], "Rent")
        self.assertEqual(data["previous_month_expenses"], "5000")
        self.assertEqual(Decimal(data["month_to_month_change_percent"]), Decimal("40"))
        self.assertEqual(data["estimated_monthly_savings_opportunity"], "400.00")
        self.assertEqual(data["estimated_next_month_savings"], "3400.00")
        self.assertEqual(data["recurring_expenses"][0]["recurring_source__title"], "Monthly streaming")
        self.assertIn("if your circumstances allow", analysis["reply"])
        self.assertIn("Optional review opportunities", savings_plan["reply"])
        self.assertEqual(future_budget["data"]["total_expenses"], "7000")
        self.assertIn("Next-month plan", future_budget["reply"])
        self.assertEqual(personalized_budget["data"]["total_expenses"], "7000")
        self.assertIn("Next-month plan", personalized_budget["reply"])
        self.assertIn("Shopping", category_advice["reply"])
        self.assertIn("Next-month plan", plan_request["reply"])

    def test_income_and_expense_history_is_returned_without_amount_validation(self):
        income_category = Category.objects.create(
            name="History income",
            category_type="income",
        )
        expense_category = Category.objects.create(
            name="History expense",
            category_type="expense",
        )
        income = Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount=Decimal("5000.00"),
            category=income_category,
            description="Salary received",
        )
        expense = Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("250.00"),
            category=expense_category,
            description="Utility payment",
        )
        self.client.get(reverse("tracker:cashly_chat"))

        response = self.post_chat(
            self.client,
            "Show all my income and expenses.",
        ).json()

        self.assertEqual(
            {item["id"] for item in response["data"]["transactions"]},
            {income.pk, expense.pk},
        )
        self.assertNotIn("amount should", response["reply"].casefold())
        self.assertNotIn("validation", response["reply"].casefold())

    def test_transaction_form_card_has_no_hover_or_pointer_motion(self):
        project_root = Path(__file__).resolve().parents[1]
        css = (project_root / "static" / "css" / "style.css").read_text(
            encoding="utf-8"
        )
        redesign_css = (
            project_root / "static" / "css" / "redesign.css"
        ).read_text(encoding="utf-8")
        javascript = (project_root / "static" / "js" / "app-ui.js").read_text(
            encoding="utf-8"
        )
        template = (
            project_root / "templates" / "tracker" / "transaction_form.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn(".form-card:hover", css)
        self.assertNotIn(".form-card", javascript)
        self.assertIn("transaction-form-card", template)
        self.assertIn(".transaction-form-card:hover", redesign_css)
        self.assertIn("transform: none !important", redesign_css)
        for page_url in (
            reverse("tracker:add_income"),
            reverse("tracker:add_expense"),
        ):
            response = self.client.get(page_url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(
                response,
                'class="form-card transaction-form-card"',
            )
            self.assertContains(response, "redesign.css?v=2")


class CashlyFinalResponsePipelineTests(FinanceTestCase):
    def setUp(self):
        super().setUp()
        import tracker.cashly.response_engine as response_engine

        def mock_provider(messages, **kwargs):
            prompt = "\n".join(message.get("content", "") for message in messages)
            if "Latest user question:\n" in prompt:
                question = prompt.split("Latest user question:\n", 1)[1].split("\n\n", 1)[0].strip()
            else:
                question = prompt
            if "How are you?" in prompt:
                content = "I'm doing well, thanks!"
            elif "savings tips" in question.casefold():
                content = (
                    "**Savings tips**\n"
                    "- Set aside a fixed amount after income.\n"
                    "- Plan grocery purchases in advance.\n"
                    "- Reduce unnecessary shopping.\n"
                    "- Review unused subscriptions.\n"
                    "- Set weekly spending limits.\n"
                    "- Track savings progress monthly."
                )
            elif "spending behaviour" in question.casefold():
                content = (
                    "**Personal Spending Behaviour Analysis**\n"
                    "- Recorded income: ₹10,000.00.\n"
                    "- Recorded expenditure: ₹4,400.00."
                )
            elif "current balance" in question.casefold():
                content = (
                    "Income: ₹10,000.00\n"
                    "Expenses: ₹4,400.00\n"
                    "Recorded net balance: ₹5,600.00"
                )
            elif "grocer" in question.casefold() and "how much" in question.casefold():
                content = "Your recorded grocery spending is ₹2,000.00."
            elif "monthly expenditure" in question.casefold():
                content = "Your recorded monthly expenditure is ₹4,400.00."
            elif "purchase groceries" in question.casefold():
                content = (
                    f"You purchased groceries on **{self.today.strftime('%d %b %Y')}**.\n"
                    "- Matching grocery transactions from the verified database."
                )
            elif "payment method" in question.casefold():
                content = "Most-used payment method: UPI\nTransactions: 2\nTotal: ₹2,000.00"
            elif "electricity" in question.casefold():
                content = "Electricity bill: this is an uploaded receipt associated with the verified transaction."
            else:
                content = "Verified Cashly AI response based on the supplied context."
            return {
                "content": content,
                "provider": "OpenRouter",
                "model": "test/model",
                "request_id": "test-request",
                "duration_ms": 1,
                "status": 200,
                "usage": None,
                "response_path": "openrouter_central",
                "ai_generated": True,
            }

        self._provider_patcher = patch(
            "tracker.cashly.response_engine.generate_chat_result",
            side_effect=mock_provider,
        )
        self._provider_patcher.start()
        self.addCleanup(self._provider_patcher.stop)
        self.groceries, _ = Category.objects.get_or_create(
            name="Groceries", category_type="expense"
        )
        self.shopping, _ = Category.objects.get_or_create(
            name="Shopping", category_type="expense"
        )
        self.utilities, _ = Category.objects.get_or_create(
            name="Bills & Utilities", category_type="expense"
        )
        self.salary, _ = Category.objects.get_or_create(
            name="Salary", category_type="income"
        )
        self.today = timezone.localdate()
        Transaction.objects.create(
            user=self.user,
            transaction_type="income",
            amount=Decimal("10000.00"),
            category=self.salary,
            description="Monthly salary",
            date=self.today,
            payment_method="bank",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("1200.00"),
            category=self.groceries,
            description="ABC Supermarket",
            date=self.today,
            payment_method="upi",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("800.00"),
            category=self.groceries,
            description="Local Grocery",
            date=self.today,
            payment_method="upi",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("1500.00"),
            category=self.shopping,
            description="Shopping purchase",
            date=self.today,
            payment_method="cash",
        )
        Transaction.objects.create(
            user=self.user,
            transaction_type="expense",
            amount=Decimal("900.00"),
            category=self.utilities,
            description="Electricity bill",
            date=self.today,
            payment_method="card",
            receipt="receipts/electricity.pdf",
            bill_date=self.today,
        )

    def post_chat(self, message):
        return self.client.post(
            reverse("tracker:cashly_api"),
            data=json.dumps({"message": message}),
            content_type="application/json",
        )

    def test_hi_interrupts_receipt_selection_and_uses_provider(self):
        session = self.client.session
        session["cashly_pending"] = {
            "workflow": "receipt_selection",
            "record_ids": [],
            "context": "electricity",
        }
        session["cashly_pending_owner"] = self.user.pk
        session.save()

        response = self.post_chat("Hi")
        payload = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload.get("ai_generated"))
        self.assertEqual(payload.get("provider"), "OpenRouter")
        self.assertNotIn("number of the receipt", payload.get("reply", "").casefold())

    def test_normal_chat_reply(self):
        reply = self.post_chat("How are you?").json()["reply"].casefold()
        self.assertIn("doing well", reply)

    def test_high_expenditure_category_reply(self):
        reply = self.post_chat("For which I spend high expenditure").json()["reply"]
        self.assertIn("Shopping", reply)
        self.assertIn("₹1,500", reply)

    def test_final_savings_tips_and_negative_relevance(self):
        reply = self.post_chat("Give me savings tips.").json()["reply"].casefold()
        for forbidden in ("retirement", "tax planning", "password"):
            self.assertNotIn(forbidden, reply)
        self.assertGreaterEqual(reply.count("\n- "), 4)

    def test_final_grocery_and_monthly_totals_match_database(self):
        grocery = self.post_chat("How much did I spend on groceries?").json()["reply"]
        self.assertIn("₹2,000.00", grocery)

        monthly = self.post_chat("Show my monthly expenditure").json()["reply"]
        self.assertIn("₹4,400.00", monthly)

    def test_final_most_used_payment_method_is_exact(self):
        reply = self.post_chat("Which payment method do I use most?").json()["reply"]
        self.assertIn("Most-used payment method", reply)
        self.assertIn("UPI", reply)
        self.assertIn("Transactions: 2", reply)
        self.assertIn("₹2,000.00", reply)

    def test_final_spending_culture_and_balance_use_records(self):
        culture = self.post_chat(
            "Based on my payments, analyse my spending behaviour"
        ).json()["reply"]
        self.assertIn("Personal Spending Behaviour Analysis", culture)
        self.assertIn("₹4,400.00", culture)

        balance = self.post_chat("What is my current balance?").json()["reply"]
        self.assertIn("Income: ₹10,000.00", balance)
        self.assertIn("Expenses: ₹4,400.00", balance)
        self.assertIn("Recorded net balance: ₹5,600.00", balance)

    def test_final_grocery_transaction_dates_and_electricity_receipt(self):
        grocery = self.post_chat("When did I purchase groceries?").json()["reply"]
        self.assertIn(self.today.strftime("%d %b %Y"), grocery)

        electricity = self.post_chat("Show my electricity bill").json()["reply"]
        self.assertIn("Electricity bill", electricity)
