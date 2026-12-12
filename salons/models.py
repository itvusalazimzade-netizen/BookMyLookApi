from datetime import time
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class ServiceCategory(models.Model):
    """Service category taxonomy for salon services."""

    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "service_categories"

    def __str__(self) -> str:
        return self.name


class Salon(models.Model):
    """Salon entity owned by an OWNER user and moderated by ADMIN."""

    class GenderType(models.TextChoices):
        MEN = "MEN", "Men"
        WOMEN = "WOMEN", "Women"
        UNISEX = "UNISEX", "Unisex"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CHANGES_REQUESTED = "CHANGES_REQUESTED", "Changes Requested"
        SUSPENDED = "SUSPENDED", "Suspended"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="owned_salons",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column="reviewed_by",
        related_name="reviewed_salons",
    )
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True, default="")
    gender_type = models.CharField(max_length=16, choices=GenderType.choices)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    phone = models.CharField(max_length=20)
    email = models.EmailField(max_length=255)
    tax_id = models.CharField(max_length=50, unique=True)
    registration_certificate_url = models.CharField(max_length=500, blank=True, default="")
    cover_photo_url = models.CharField(max_length=500, blank=True, default="")
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING,
    )
    admin_note = models.TextField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    avg_rating = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "salons"

    def __str__(self) -> str:
        return f"{self.name} ({self.city})"


class SalonOperatingHour(models.Model):
    """Daily operating hours for a salon (`0 = Monday .. 6 = Sunday`)."""

    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="operating_hours",
    )
    day_of_week = models.SmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(6)],
    )
    open_time = models.TimeField(default=time(0, 0))
    close_time = models.TimeField(default=time(0, 0))
    is_closed = models.BooleanField(default=False)

    class Meta:
        db_table = "salon_operating_hours"
        constraints = [
            models.UniqueConstraint(
                fields=["salon", "day_of_week"],
                name="uq_salon_operating_hour_salon_day",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.salon.name} day={self.day_of_week}"


class SalonPhoto(models.Model):
    """Gallery photo uploaded for a salon."""

    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    image_url = models.CharField(max_length=500)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "salon_photos"

    def __str__(self) -> str:
        return f"{self.salon.name} photo #{self.pk}"


class Service(models.Model):
    """Bookable service offered by a salon."""

    class GenderApplicability(models.TextChoices):
        MEN = "MEN", "Men"
        WOMEN = "WOMEN", "Women"
        ALL = "ALL", "All"

    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="services",
    )
    category = models.ForeignKey(
        ServiceCategory,
        on_delete=models.PROTECT,
        related_name="services",
    )
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True, default="")
    gender_applicability = models.CharField(
        max_length=16,
        choices=GenderApplicability.choices,
        default=GenderApplicability.ALL,
    )
    price = models.DecimalField(max_digits=10, decimal_places=2)
    duration_minutes = models.IntegerField(validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "services"

    def __str__(self) -> str:
        return f"{self.salon.name} - {self.name}"


class StaffProfile(models.Model):
    """Staff member profile linked 1-to-1 with a User and assigned to a Salon."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_profile",
    )
    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="staff_profiles",
    )
    specialization = models.CharField(max_length=100, blank=True, default="")
    bio = models.TextField(blank=True, default="")
    avg_rating = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    is_active = models.BooleanField(default=True)
    joined_at = models.DateField(default=timezone.localdate)

    class Meta:
        db_table = "staff_profiles"

    def __str__(self) -> str:
        return f"{self.user.full_name} @ {self.salon.name}"


class StaffService(models.Model):
    """Explicit join mapping which staff members are qualified for which services."""

    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="staff_services",
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name="staff_services",
    )

    class Meta:
        db_table = "staff_services"
        constraints = [
            models.UniqueConstraint(
                fields=["staff", "service"],
                name="uq_staff_service_staff_service",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.staff_id}:{self.service_id}"


class StaffPortfolioPhoto(models.Model):
    """Portfolio photo showcasing a staff member's work."""

    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="portfolio_photos",
    )
    image_url = models.CharField(max_length=500)
    caption = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "staff_portfolio_photos"

    def __str__(self) -> str:
        return f"Portfolio #{self.pk} ({self.staff_id})"


class StaffShift(models.Model):
    """Recurring weekly shift window for a staff member (`0 = Monday .. 6 = Sunday`)."""

    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="shifts",
    )
    day_of_week = models.SmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(6)],
    )
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        db_table = "staff_shifts"

    def __str__(self) -> str:
        return f"{self.staff_id} day={self.day_of_week} {self.start_time}-{self.end_time}"


class StaffTimeOff(models.Model):
    """Scheduled break, lunch, vacation, or day-off interval for a staff member."""

    class Type(models.TextChoices):
        BREAK = "BREAK", "Break"
        LUNCH = "LUNCH", "Lunch"
        VACATION = "VACATION", "Vacation"
        DAY_OFF = "DAY_OFF", "Day Off"

    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="time_off",
    )
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()
    type = models.CharField(max_length=16, choices=Type.choices)
    reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "staff_time_off"

    def __str__(self) -> str:
        return f"{self.staff_id} {self.type} ({self.start_datetime})"


class Favorite(models.Model):
    """Customer's saved/favorited salon."""

    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorites",
    )
    salon = models.ForeignKey(
        Salon,
        on_delete=models.CASCADE,
        related_name="favorited_by",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "favorites"
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "salon"],
                name="uq_favorite_customer_salon",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.customer_id} -> {self.salon_id}"
