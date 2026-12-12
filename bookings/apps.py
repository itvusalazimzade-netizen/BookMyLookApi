from django.apps import AppConfig


class BookingsConfig(AppConfig):
    """Django application configuration for bookings and slot locking."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "bookings"
