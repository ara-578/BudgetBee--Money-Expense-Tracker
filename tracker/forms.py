from pathlib import Path

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from io import BytesIO
from pathlib import Path
from PIL import Image
from django.core.files.uploadedfile import InMemoryUploadedFile
from .models import Transaction, Category, Budget, SavingsGoal, UserProfile


MAX_RECEIPT_SIZE = 5 * 1024 * 1024
RECEIPT_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".webp": (b"RIFF",),
}


class BudgetBeeRegistrationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("username",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.update({
            "autocomplete": "username",
            "autocapitalize": "none",
            "spellcheck": "false",
            "placeholder": "Choose a username",
        })
        self.fields["password1"].widget.attrs.update({
            "autocomplete": "new-password",
            "placeholder": "Create a password",
        })
        self.fields["password2"].widget.attrs.update({
            "autocomplete": "new-password",
            "placeholder": "Confirm your password",
        })


class UserProfileEditForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ("first_name", "last_name", "username", "email")
        widgets = {
            "first_name": forms.TextInput(attrs={"class": "form-control", "autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"class": "form-control", "autocomplete": "family-name"}),
            "username": forms.TextInput(attrs={"class": "form-control", "autocomplete": "username"}),
            "email": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
        }


class ProfileDetailsForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ("phone", "date_of_birth", "gender", "location", "bio", "avatar")
        widgets = {
            "phone": forms.TextInput(attrs={"class": "form-control", "autocomplete": "tel", "placeholder": "+91 98765 43210"}),
            "date_of_birth": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "gender": forms.Select(attrs={"class": "form-control"}),
            "location": forms.TextInput(attrs={"class": "form-control", "autocomplete": "address-level2"}),
            "bio": forms.Textarea(attrs={"class": "form-control", "rows": 4, "maxlength": "500"}),
            "avatar": forms.ClearableFileInput(attrs={"class": "form-control", "accept": ".jpg,.jpeg,.png,.webp"}),
        }

    def clean_avatar(self):
        avatar = self.cleaned_data.get("avatar")
        if not avatar or getattr(avatar, "_committed", False):
            return avatar
        extension = Path(avatar.name).suffix.lower()
        if extension not in {".jpg", ".jpeg", ".png", ".webp"}:
            raise forms.ValidationError("Upload a JPG, JPEG, PNG, or WEBP image.")
        if avatar.size > 3 * 1024 * 1024:
            raise forms.ValidationError("Profile images must be 3 MB or smaller.")
        try:
            image = Image.open(avatar)
            image.verify()
            image = Image.open(avatar)
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise forms.ValidationError("The uploaded image format is not supported.")
            image.thumbnail((512, 512), Image.Resampling.LANCZOS)
            if image.mode not in {"RGB", "RGBA"}:
                image = image.convert("RGB")
            output = BytesIO()
            save_format = "JPEG" if extension in {".jpg", ".jpeg"} else "PNG" if extension == ".png" else "WEBP"
            image.save(output, format=save_format, quality=88, optimize=True)
            output.seek(0)
            return InMemoryUploadedFile(
                output,
                "avatar",
                f"profile{extension}",
                f"image/{save_format.lower()}",
                output.getbuffer().nbytes,
                None,
            )
        except forms.ValidationError:
            raise
        except Exception:
            raise forms.ValidationError("The uploaded file is not a valid image.")


class ProfilePreferencesForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = (
            "theme",
            "currency",
            "date_format",
            "compact_dashboard",
            "show_financial_summary",
            "budget_alerts",
            "spending_alerts",
            "savings_reminders",
            "recurring_reminders",
            "monthly_summaries",
        )
        widgets = {
            "theme": forms.Select(attrs={"class": "form-control"}),
            "currency": forms.Select(attrs={"class": "form-control"}),
            "date_format": forms.Select(attrs={"class": "form-control"}),
        }


class AccountDeleteForm(forms.Form):
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}),
        label="Confirm your password",
    )
    confirmation = forms.CharField(
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "DELETE"}),
        label='Type DELETE to confirm',
    )

    def clean_confirmation(self):
        value = self.cleaned_data.get("confirmation", "")
        if value != "DELETE":
            raise forms.ValidationError('Please type DELETE exactly.')
        return value


class TransactionForm(forms.ModelForm):

    class Meta:
        model = Transaction
        fields = [
            "amount",
            "category",
            "description",
            "date",
            "payment_method",
            "receipt",
            "bill_date",
            "due_date",
            "notes",
        ]

        widgets = {
            "amount": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "Enter amount",
                "min": "0.01",
                "step": "0.01",
            }),

            "category": forms.Select(attrs={
                "class": "form-control",
            }),

            "description": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Enter description",
            }),

            "date": forms.DateInput(attrs={
                "class": "form-control",
                "type": "date",
            }),

            "payment_method": forms.Select(attrs={
                "class": "form-control",
            }),

            "receipt": forms.ClearableFileInput(attrs={
                "class": "form-control",
                "accept": ".pdf,.jpg,.jpeg,.png,.webp",
            }),

            "bill_date": forms.DateInput(attrs={
                "class": "form-control",
                "type": "date",
            }),

            "due_date": forms.DateInput(attrs={
                "class": "form-control",
                "type": "date",
            }),

            "notes": forms.Textarea(attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Additional notes (optional)",
            }),
        }

    def __init__(self, *args, transaction_type=None, **kwargs):
        super().__init__(*args, **kwargs)

        if transaction_type:
            self.fields["category"].queryset = Category.objects.filter(
                category_type=transaction_type
            )
            if transaction_type != "expense":
                self.fields.pop("receipt", None)
                self.fields.pop("bill_date", None)
                self.fields.pop("due_date", None)

    def clean_amount(self):
        amount = self.cleaned_data.get("amount")

        if amount is None or amount <= 0:
            raise forms.ValidationError(
                "Amount must be greater than zero."
            )

        return amount

    def clean_receipt(self):
        receipt = self.cleaned_data.get("receipt")
        if not receipt or getattr(receipt, "_committed", False):
            return receipt

        extension = Path(receipt.name).suffix.lower()
        if extension not in RECEIPT_SIGNATURES:
            raise forms.ValidationError(
                "Upload a PDF, JPG, PNG, or WebP receipt."
            )
        if receipt.size > MAX_RECEIPT_SIZE:
            raise forms.ValidationError(
                "Receipt files must be 5 MB or smaller."
            )

        header = receipt.read(12)
        receipt.seek(0)
        is_valid_signature = any(
            header.startswith(signature)
            for signature in RECEIPT_SIGNATURES[extension]
        )
        if extension == ".webp":
            is_valid_signature = (
                header.startswith(b"RIFF") and header[8:12] == b"WEBP"
            )
        if not is_valid_signature:
            raise forms.ValidationError(
                "The uploaded file does not match its file type."
            )

        return receipt


    
class BudgetForm(forms.ModelForm):

    class Meta:
        model = Budget
        fields = ["category", "month", "year", "amount"]

        widgets = {
            "category": forms.Select(attrs={
                "class": "form-control",
            }),
            "month": forms.Select(attrs={
                "class": "form-control",
            }),
            "year": forms.NumberInput(attrs={
                "class": "form-control",
                "min": "2020",
                "max": "2100",
            }),
            "amount": forms.NumberInput(attrs={
                "class": "form-control",
                "placeholder": "Enter budget amount",
                "min": "0.01",
                "step": "0.01",
            }),
        }

        labels = {
            "category": "Expense category (leave blank for overall budget)",
            "month": "Budget month",
            "year": "Budget year",
            "amount": "Monthly spending limit (₹)",
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user or getattr(self.instance, "user", None)

        self.fields["category"].queryset = Category.objects.filter(
            category_type="expense"
        )
        self.fields["category"].required = False
        self.fields["category"].empty_label = "Overall budget"

    def clean_amount(self):
        amount = self.cleaned_data["amount"]

        if amount <= 0:
            raise forms.ValidationError(
                "Budget amount must be greater than zero."
            )

        return amount

    def clean(self):
        cleaned_data = super().clean()

        category = cleaned_data.get("category")
        month = cleaned_data.get("month")
        year = cleaned_data.get("year")

        if month and year:
            duplicate = Budget.objects.filter(
                month=month,
                year=year,
                category=category,
            )
            if self.user is not None:
                duplicate = duplicate.filter(user=self.user)

            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)

            if duplicate.exists():
                self.add_error(
                    None,
                    "A budget already exists for this category and month."
                )

        return cleaned_data

class SavingsGoalForm(forms.ModelForm):

    class Meta:
        model = SavingsGoal
        fields = [
            "title",
            "description",
            "target_amount",
            "saved_amount",
            "target_date",
        ]

        widgets = {
            "title": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Example: New Laptop",
            }),
            "description": forms.Textarea(attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Describe your savings goal",
            }),
            "target_amount": forms.NumberInput(attrs={
                "class": "form-control",
                "min": "0.01",
                "step": "0.01",
                "placeholder": "Enter target amount",
            }),
            "saved_amount": forms.NumberInput(attrs={
                "class": "form-control",
                "min": "0",
                "step": "0.01",
                "placeholder": "Amount already saved",
            }),
            "target_date": forms.DateInput(attrs={
                "class": "form-control",
                "type": "date",
            }),
        }

    def clean(self):
        cleaned_data = super().clean()

        target = cleaned_data.get("target_amount")
        saved = cleaned_data.get("saved_amount")

        if target is not None and saved is not None:
            if saved > target:
                self.add_error(
                    "saved_amount",
                    "Saved amount cannot exceed the target amount.",
                )

        return cleaned_data
