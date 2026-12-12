from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from bookings.models import Appointment
from salons.models import Salon, StaffProfile


class Review(models.Model):
    """Verified customer review tied 1-to-1 with a COMPLETED appointment."""

    appointment = models.OneToOneField(
        Appointment,
        on_delete=models.CASCADE,
        related_name="review",
    )
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviews",
    )
    rating = models.SmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    comment = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "reviews"

    def __str__(self) -> str:
        return f"Review #{self.pk} ({self.rating}/5)"


class ReviewPhoto(models.Model):
    """Photo attached to a verified customer review."""

    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    image_url = models.CharField(max_length=500)

    class Meta:
        db_table = "review_photos"

    def __str__(self) -> str:
        return f"Review #{self.review_id} photo #{self.pk}"
