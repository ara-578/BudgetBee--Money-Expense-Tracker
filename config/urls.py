from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include
from tracker.views import BudgetBeeLoginView

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        BudgetBeeLoginView.as_view(),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", include("tracker.urls")),
]
