from tracker.models import Budget, RecurringExpense, SavingsGoal, Transaction


def _belongs_to_user(queryset, user):
    if user is None or not getattr(user, "is_authenticated", False):
        return queryset.none()
    return queryset.filter(user_id=user.pk)


def transactions_for(user):
    return _belongs_to_user(Transaction.objects.all(), user)


def budgets_for(user):
    return _belongs_to_user(Budget.objects.all(), user)


def savings_goals_for(user):
    return _belongs_to_user(SavingsGoal.objects.all(), user)


def recurring_expenses_for(user):
    return _belongs_to_user(RecurringExpense.objects.all(), user)
