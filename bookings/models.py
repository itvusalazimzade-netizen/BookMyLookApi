from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from salons.models import Salon, Service, StaffProfile


class Appointment(models.Model):
    """Customer booking at an approved salon with snapshotted totals and status."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONFIRMED = "CONFIRMED", "Confirmed"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        NO_SHOW = "NO_SHOW", "No Show"

    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="appointments",
    )
    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="appointments",
    )
    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="appointments",
    )
    confirmation_code = models.CharField(max_length=20, unique=True)
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.CONFIRMED,
    )
    any_staff_requested = models.BooleanField(default=False)
    total_duration_minutes = models.IntegerField(validators=[MinValueValidator(1)])
    estimated_total_price = models.DecimalField(max_digits=10, decimal_places=2)
    customer_note = models.TextField(blank=True, default="")
    cancellation_reason = models.CharField(max_length=255, null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "appointments"
        indexes = [
            models.Index(fields=["salon", "start_datetime", "end_datetime"]),
            models.Index(fields=["staff", "start_datetime", "end_datetime"]),
        ]

    def __str__(self) -> str:
        return f"{self.confirmation_code} ({self.status})"


class AppointmentService(models.Model):
    """Immutable price and duration snapshot of a booked service."""

    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.CASCADE,
        related_name="appointment_services",
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name="appointment_services",
    )
    price_at_booking = models.DecimalField(max_digits=10, decimal_places=2)
    duration_at_booking = models.IntegerField(validators=[MinValueValidator(1)])

    class Meta:
        db_table = "appointment_services"

    def __str__(self) -> str:
        return f"{self.appointment_id}:{self.service_id}"


class InSalonPayment(models.Model):
    """Pay-at-Salon settlement record paired 1-to-1 with an Appointment."""

    class Method(models.TextChoices):
        CASH = "CASH", "Cash"
        CARD_AT_POS = "CARD_AT_POS", "Card at POS"

    class Status(models.TextChoices):
        UNPAID = "UNPAID", "Unpaid"
        PAID = "PAID", "Paid"

    appointment = models.OneToOneField(
        Appointment,
        on_delete=models.CASCADE,
        related_name="payment",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(
        max_length=20,
        choices=Method.choices,
        default=Method.CASH,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.UNPAID,
    )
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "in_salon_payments"

    def __str__(self) -> str:
        return f"{self.appointment_id} - {self.status} ({self.method})"
