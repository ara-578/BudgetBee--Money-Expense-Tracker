import os
from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.utils import timezone


class Category(models.Model):

    CATEGORY_TYPES = [
        ('income', 'Income'),
        ('expense', 'Expense'),
    ]

    name = models.CharField(max_length=100)

    category_type = models.CharField(
        max_length=10,
        choices=CATEGORY_TYPES
    )

    icon = models.CharField(
        max_length=50,
        blank=True,
        default='wallet'
    )

    color = models.CharField(
        max_length=20,
        blank=True,
        default='#8B1E3F'
    )

    class Meta:
        verbose_name = "Category"
        verbose_name_plural = "Categories"
        ordering = ['name']
        unique_together = ('name', 'category_type')

    def __str__(self):
        return f"{self.name} ({self.get_category_type_display()})"


class Transaction(models.Model):

    TRANSACTION_TYPES = [
        ('income', 'Income'),
        ('expense', 'Expense'),
    ]

    PAYMENT_METHODS = [
        ('cash', 'Cash'),
        ('upi', 'UPI'),
        ('card', 'Card'),
        ('bank', 'Bank Transfer'),
        ('other', 'Other'),
    ]

    transaction_type = models.CharField(
        max_length=10,
        choices=TRANSACTION_TYPES
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="transactions",
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)]
    )

    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name='transactions'
    )

    description = models.CharField(max_length=255)

    date = models.DateField(default=timezone.localdate)

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHODS,
        default='other'
    )

    receipt = models.FileField(
        upload_to='receipts/',
        blank=True,
        null=True
    )
    receipt_uploaded_at = models.DateTimeField(blank=True, null=True)
    bill_date = models.DateField(blank=True, null=True)
    due_date = models.DateField(blank=True, null=True)

    notes = models.TextField(blank=True)

    recurring_source = models.ForeignKey(
        "RecurringExpense",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_transactions",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', '-created_at']
        indexes = [
            models.Index(fields=['transaction_type', 'date']),
            models.Index(fields=['date']),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(amount__gt=0),
                name='transaction_amount_positive',
            ),
            models.UniqueConstraint(
                fields=["recurring_source", "date"],
                condition=models.Q(recurring_source__isnull=False),
                name="unique_recurring_transaction_per_date",
            ),
        ]

    def __str__(self):
        return (
            f"{self.transaction_type.title()} - "
            f"₹{self.amount} - {self.description}"
        )

    def clean(self):
        super().clean()
        if not self.category_id or not self.transaction_type:
            return

        category_type = Category.objects.filter(
            pk=self.category_id
        ).values_list('category_type', flat=True).first()
        if category_type and category_type != self.transaction_type:
            raise ValidationError({
                'category': (
                    "The category type must match the transaction type."
                )
            })

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        receipt_name = self.receipt.name if self.receipt else ""
        previous_receipt = ""
        if not self._state.adding and self.pk:
            previous_receipt = (
                Transaction.objects.filter(pk=self.pk)
                .values_list("receipt", flat=True)
                .first()
                or ""
            )
        if receipt_name and (
            self._state.adding or receipt_name != previous_receipt
        ):
            self.receipt_uploaded_at = timezone.now()
        elif not receipt_name and previous_receipt:
            self.receipt_uploaded_at = None
        if update_fields is not None and (
            "receipt" in update_fields
            and (
                receipt_name != previous_receipt
                or "receipt_uploaded_at" not in update_fields
            )
        ):
            kwargs["update_fields"] = set(update_fields) | {"receipt_uploaded_at"}
        fields_requiring_validation = {
            'amount',
            'category',
            'category_id',
            'transaction_type',
        }
        if (
            update_fields is None
            or self._state.adding
            or fields_requiring_validation.intersection(update_fields)
        ):
            self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        receipt_name = self.receipt.name if self.receipt else ""
        result = super().delete(*args, **kwargs)
        if receipt_name and not Transaction.objects.filter(receipt=receipt_name).exists():
            receipt_path = os.path.join(settings.MEDIA_ROOT, receipt_name)
            if os.path.isfile(receipt_path):
                os.remove(receipt_path)
        return result

class Budget(models.Model):
    MONTH_CHOICES = [
        (1, "January"), (2, "February"), (3, "March"),
        (4, "April"), (5, "May"), (6, "June"),
        (7, "July"), (8, "August"), (9, "September"),
        (10, "October"), (11, "November"), (12, "December"),
    ]

    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name="budgets",
        null=True,
        blank=True,
        limit_choices_to={"category_type": "expense"},
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="budgets",
    )

    month = models.PositiveSmallIntegerField(choices=MONTH_CHOICES)
    year = models.PositiveSmallIntegerField()

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year", "-month", "category__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "year", "month"],
                condition=models.Q(category__isnull=True),
                name="unique_user_overall_budget_per_month",
            ),
            models.UniqueConstraint(
                fields=["user", "year", "month", "category"],
                condition=models.Q(category__isnull=False),
                name="unique_user_category_budget_per_month",
            ),
        ]

    def __str__(self):
        category_name = self.category.name if self.category else "Overall"
        return f"{category_name} - {self.month}/{self.year} - ₹{self.amount}"


class SavingsGoal(models.Model):
    title = models.CharField(max_length=150)

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="savings_goals",
    )

    description = models.TextField(blank=True)

    target_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )

    saved_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )

    target_date = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["target_date", "-created_at"]

    def __str__(self):
        return self.title

    @property
    def progress(self):
        if self.target_amount <= 0:
            return 0
        return min(
            float(self.saved_amount / self.target_amount * 100),
            100,
        )

    @property
    def remaining_amount(self):
        return max(self.target_amount - self.saved_amount, 0)

    @property
    def is_completed(self):
        return self.saved_amount >= self.target_amount


class RecurringExpense(models.Model):
    TRANSACTION_TYPES = Transaction.TRANSACTION_TYPES
    FREQUENCIES = [
        ("daily", "Daily"),
        ("weekly", "Weekly"),
        ("monthly", "Monthly"),
        ("yearly", "Yearly"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="recurring_transactions",
    )
    transaction_type = models.CharField(
        max_length=10,
        choices=TRANSACTION_TYPES,
        default="expense",
    )
    title = models.CharField(max_length=150)
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="recurring_expenses",
    )
    payment_method = models.CharField(
        max_length=20,
        choices=Transaction.PAYMENT_METHODS,
        default="other",
    )
    frequency = models.CharField(max_length=10, choices=FREQUENCIES)
    next_date = models.DateField()
    anchor_day = models.PositiveSmallIntegerField(default=1)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["next_date", "title"]

    def __str__(self):
        return f"{self.title} - ₹{self.amount} ({self.frequency})"

    def clean(self):
        super().clean()
        if self.category_id and self.transaction_type:
            category_type = Category.objects.filter(
                pk=self.category_id
            ).values_list("category_type", flat=True).first()
            if category_type and category_type != self.transaction_type:
                raise ValidationError({
                    "category": "The category type must match the recurring transaction type."
                })

    def save(self, *args, **kwargs):
        if self._state.adding and self.next_date:
            self.anchor_day = self.next_date.day
        self.full_clean()
        super().save(*args, **kwargs)


class UserProfile(models.Model):
    GENDER_CHOICES = [
        ("", "Prefer not to say"),
        ("female", "Female"),
        ("male", "Male"),
        ("non_binary", "Non-binary"),
        ("other", "Other"),
    ]
    CURRENCY_CHOICES = [
        ("INR", "Indian Rupee (₹)"),
        ("USD", "US Dollar ($)"),
        ("EUR", "Euro (€)"),
        ("GBP", "British Pound (£)"),
    ]
    THEME_CHOICES = [("dark", "Dark"), ("light", "Light")]
    DATE_FORMAT_CHOICES = [
        ("d-m-Y", "DD-MM-YYYY"),
        ("Y-m-d", "YYYY-MM-DD"),
        ("m/d/Y", "MM/DD/YYYY"),
        ("d M Y", "11 Dec 2026"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    phone = models.CharField(max_length=30, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, blank=True)
    location = models.CharField(max_length=150, blank=True)
    bio = models.TextField(max_length=500, blank=True)
    avatar = models.ImageField(upload_to="avatars/", blank=True, null=True)
    theme = models.CharField(max_length=10, choices=THEME_CHOICES, default="dark")
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default="INR")
    date_format = models.CharField(max_length=10, choices=DATE_FORMAT_CHOICES, default="d M Y")
    compact_dashboard = models.BooleanField(default=False)
    show_financial_summary = models.BooleanField(default=True)
    budget_alerts = models.BooleanField(default=True)
    spending_alerts = models.BooleanField(default=True)
    savings_reminders = models.BooleanField(default=True)
    recurring_reminders = models.BooleanField(default=True)
    monthly_summaries = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.user.get_username()} profile"


class CashlyDocument(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="cashly_documents",
    )
    chat_message = models.ForeignKey(
        "ChatMessage",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attachments",
    )
    session_key = models.CharField(max_length=40, db_index=True)
    file = models.FileField(upload_to="cashly_documents/")
    original_name = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=100)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    extracted_text = models.TextField(blank=True)
    extraction_status = models.CharField(
        max_length=20,
        default="processed",
    )
    extraction_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.original_name} ({self.user_id})"


class ChatMessage(models.Model):

    ROLE_CHOICES = [
        ("user", "User"),
        ("assistant", "Assistant"),
    ]

    session_key = models.CharField(max_length=40, db_index=True)

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="cashly_messages",
    )

    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES
    )

    content = models.TextField()

    attachment_name = models.CharField(max_length=255, blank=True, default="")

    is_deleted = models.BooleanField(default=False, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.role}: {self.content[:50]}"
