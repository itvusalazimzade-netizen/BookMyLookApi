from django.urls import path

from accounts.views import (
    DeviceTokenView,
    LoginView,
    MeView,
    RefreshTokenView,
    RegisterView,
)

urlpatterns = [
    path("register/", RegisterView.as_view(), name="auth-register"),
    path("login/", LoginView.as_view(), name="auth-login"),
    path("refresh/", RefreshTokenView.as_view(), name="auth-refresh"),
    path("me/", MeView.as_view(), name="auth-me"),
    path("device-tokens/", DeviceTokenView.as_view(), name="auth-device-tokens"),
]
