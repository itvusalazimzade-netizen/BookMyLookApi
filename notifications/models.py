from django.conf import settings
from django.db import models
from django.db.models import Q

from bookings.models import Appointment


class Notification(models.Model):
    """Persisted in-app notification & push dispatch record for a BookMyLook user."""

    class Type(models.TextChoices):
        BOOKING_CONFIRMED = "BOOKING_CONFIRMED", "Booking Confirmed"
        REMINDER = "REMINDER", "Reminder"
        CANCELLED = "CANCELLED", "Cancelled"
        STATUS_CHANGED = "STATUS_CHANGED", "Status Changed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
    )
    type = models.CharField(max_length=24, choices=Type.choices)
    title = models.CharField(max_length=150)
    body = models.TextField()
    is_read = models.BooleanField(default=False)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notifications"
        indexes = [
            models.Index(fields=["user", "is_read", "-sent_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["appointment", "user", "type"],
                condition=Q(type="REMINDER", appointment__isnull=False),
                name="uq_notification_reminder_appt_user",
            ),
        ]

    def __str__(self) -> str:
        return f"[{self.type}] {self.user_id}: {self.title}"
