from django.urls import reverse

from .models import UserProfile


def profile_context(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {}
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    currency_symbols = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}
    return {
        "budgetbee_profile": profile,
        "budgetbee_avatar_url": (
            reverse("tracker:profile_avatar")
            if profile.avatar
            else None
        ),
        "budgetbee_theme": profile.theme,
        "budgetbee_currency": profile.currency,
        "budgetbee_currency_symbol": currency_symbols.get(profile.currency, profile.currency),
        "budgetbee_date_format": profile.date_format,
    }
