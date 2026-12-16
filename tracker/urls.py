from django.urls import path
from . import views
from .cashly import views as cashly_views

app_name = "tracker"

urlpatterns = [
    path("", views.welcome, name="welcome"),
    path("accounts/register/", views.register, name="register"),
    path("dashboard/", views.home, name="home"),
    path("analytics/", views.analytics, name="analytics"),
    path("profile/", views.profile, name="profile"),
    path("profile/edit/", views.profile_edit, name="profile_edit"),
    path("profile/security/", views.profile_security, name="profile_security"),
    path("profile/preferences/", views.profile_preferences, name="profile_preferences"),
    path("profile/delete/", views.profile_delete, name="profile_delete"),
    path("profile/avatar/", views.profile_avatar, name="profile_avatar"),
    path("profile/avatar/remove/", views.profile_avatar_remove, name="profile_avatar_remove"),
    path("profile/theme/", views.profile_theme, name="profile_theme"),

    path("income/add/", views.add_income, name="add_income"),
    path("expense/add/", views.add_expense, name="add_expense"),

    path("transactions/", views.transactions, name="transactions"),
    path("transactions/export/", views.export_transactions, name="export_transactions"),

    path("transactions/<int:pk>/edit/",
         views.edit_transaction,
         name="edit_transaction"),

    path("transactions/<int:pk>/delete/",
         views.delete_transaction,
         name="delete_transaction"),
    path("bills/", views.bills_receipts, name="bills_receipts"),
    path("receipts/<int:pk>/view/", views.receipt_view, name="receipt_view"),
    path("receipts/<int:pk>/download/", views.receipt_download, name="receipt_download"),
    path("receipts/<int:pk>/delete/", views.receipt_delete, name="receipt_delete"),
         path("budgets/", views.budgets, name="budgets"),
path("budgets/add/", views.budget_form, name="add_budget"),
path("budgets/<int:pk>/edit/", views.budget_form, name="edit_budget"),
path("budgets/<int:pk>/delete/", views.delete_budget, name="delete_budget"),

path("savings-goals/", views.savings_goals, name="savings_goals"),
path("savings-goals/add/", views.add_savings_goal, name="add_savings_goal"),
path(
    "savings-goals/<int:pk>/edit/",
    views.edit_savings_goal,
    name="edit_savings_goal",
),
path(
    "savings-goals/<int:pk>/delete/",
    views.delete_savings_goal,
    name="delete_savings_goal",
),
path(
    "expense-suggestions/",
    views.expense_suggestions,
    name="expense_suggestions",
),
path("cashly/", cashly_views.cashly_chat, name="cashly_chat"),
path("cashly/api/", cashly_views.cashly_api, name="cashly_api"),
path("cashly/api/history/", cashly_views.cashly_history, name="cashly_history"),
path(
    "cashly/documents/<int:document_id>/view/",
    cashly_views.cashly_document_view,
    name="cashly_document_view",
),
path(
    "cashly/documents/<int:document_id>/download/",
    cashly_views.cashly_document_download,
    name="cashly_document_download",
),
path("cashly/api/clear/", cashly_views.cashly_clear, name="cashly_clear"),
path("cashly/api/new/", cashly_views.cashly_new_chat, name="cashly_new_chat"),
path("cashly/api/messages/<int:message_id>/delete/", cashly_views.cashly_delete_message, name="cashly_delete_message"),
]