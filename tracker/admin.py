from django.contrib import admin
from .models import Category, RecurringExpense, Transaction
from .models import SavingsGoal
from .models import ChatMessage
@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'category_type', 'icon', 'color')
    list_filter = ('category_type',)
    search_fields = ('name',)


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = (
        'description',
        'transaction_type',
        'amount',
        'category',
        'date',
        'payment_method',
    )

    list_filter = (
        'transaction_type',
        'category',
        'payment_method',
        'date',
    )

    search_fields = ('description', 'notes')
    date_hierarchy = 'date'


@admin.register(RecurringExpense)
class RecurringExpenseAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "amount",
        "category",
        "frequency",
        "next_date",
        "active",
    )
    list_filter = ("active", "frequency", "category")
    search_fields = ("title",)


@admin.register(SavingsGoal)
class SavingsGoalAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "target_amount",
        "saved_amount",
        "target_date",
        "created_at",
    )

    search_fields = ("title", "description")
    list_filter = ("target_date",)

@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):

    list_display = (
        "session_key",
        "user",
        "role",
        "created_at"
    )

    list_filter = (
        "role",
        "created_at"
    )

    search_fields = (
        "content",
        "session_key",
        "user__username",
    )

    readonly_fields = (
        "session_key",
        "user",
        "role",
        "content",
        "created_at"
    )
    