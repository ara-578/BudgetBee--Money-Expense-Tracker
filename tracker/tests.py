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

from .models import Budget, Category, ChatMessage, RecurringExpense, SavingsGoal, Transaction, UserProfile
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
        self.assertIn("Sources:", saving.json()["reply"])
        self.assertIn("saving_tips.txt", saving.json()["sources"])
        budget = self.post_chat(self.client, "How can I manage my monthly budget?")
        self.assertIn("budgeting.txt", budget.json()["sources"])
        unusual = self.post_chat(self.client, "Detect unusual expenses.")
        self.assertIn("at least 8", unusual.json()["reply"])

        clear = self.post_chat(self.client, "Clear my chat.")
        self.assertTrue(clear.json()["cleared"])
        self.assertEqual(Transaction.objects.count(), 2)
        self.assertFalse(ChatMessage.objects.exists())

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
        self.assertIn("saving_tips.txt", suggestion.json()["sources"])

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
        self.assertNotIn(f"#{original.pk}", history_reply)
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
