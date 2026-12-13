from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Avg, Prefetch, QuerySet
from rest_framework.exceptions import NotFound

from accounts.models import User
from bookings.models import Appointment
from config.exceptions import BusinessRuleError, ConflictError, ForbiddenActionError
from config.storage import save_uploaded_media
from reviews.models import Review, ReviewPhoto
from salons.models import Salon, StaffProfile

IMAGE_ALLOWED_EXTS = (".jpg", ".jpeg", ".png", ".webp")
MAX_REVIEW_PHOTO_MB = 5


def _quantize_rating(raw_avg: Any) -> Decimal:
    if raw_avg is None:
        return Decimal("0.00")
    dec = raw_avg if isinstance(raw_avg, Decimal) else Decimal(str(raw_avg))
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _validate_photo_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        raise BusinessRuleError({"photo_urls": "Photo URL cannot be blank."})
    if len(cleaned) > 500:
        raise BusinessRuleError({"photo_urls": "Photo URL cannot exceed 500 characters."})
    if not cleaned.startswith(("http://", "https://", "/")):
        raise BusinessRuleError(
            {"photo_urls": "Photo URL must be an http(s) URL or /media/ path."}
        )
    return cleaned


def _prevalidate_uploaded_image(uploaded_file: Any) -> None:
    if not uploaded_file or not getattr(uploaded_file, "name", None):
        raise BusinessRuleError({"review_photos": "Invalid uploaded photo."})
    ext = Path(uploaded_file.name).suffix.lower()
    if ext not in IMAGE_ALLOWED_EXTS:
        raise BusinessRuleError(
            {
                "review_photos": (
                    f"Unsupported file type '{ext}'. Allowed: {', '.join(IMAGE_ALLOWED_EXTS)}."
                )
            }
        )
    size = getattr(uploaded_file, "size", 0) or 0
    if size <= 0:
        raise BusinessRuleError({"review_photos": "Uploaded file is empty."})
    if size > MAX_REVIEW_PHOTO_MB * 1024 * 1024:
        raise BusinessRuleError(
            {"review_photos": f"File exceeds maximum allowed size of {MAX_REVIEW_PHOTO_MB} MB."}
        )


def _resolve_review_photo_urls(
    appointment_id: int,
    photos: Sequence[Any] | None = None,
    photo_urls: Sequence[str] | None = None,
) -> list[str]:
    files_to_upload: list[Any] = []
    urls_to_attach: list[str] = []

    for item in photos or ():
        if isinstance(item, str):
            urls_to_attach.append(_validate_photo_url(item))
        else:
            _prevalidate_uploaded_image(item)
            files_to_upload.append(item)

    for url in photo_urls or ():
        urls_to_attach.append(_validate_photo_url(url))

    for uploaded in files_to_upload:
        urls_to_attach.append(
            save_uploaded_media(
                uploaded,
                subdir=f"reviews/{appointment_id}",
                allowed_exts=IMAGE_ALLOWED_EXTS,
                max_mb=MAX_REVIEW_PHOTO_MB,
            )
        )
    return urls_to_attach


def create_review(
    customer: User,
    appointment_id: int,
    rating: int,
    comment: str = "",
    photos: Sequence[Any] | None = None,
    *,
    photo_urls: Sequence[str] | None = None,
) -> Review:
    """Create a verified review for a COMPLETED appointment and recompute avg ratings."""
    if isinstance(rating, bool) or not isinstance(rating, int) or rating < 1 or rating > 5:
        raise BusinessRuleError({"rating": "Rating must be an integer between 1 and 5."})

    cleaned_comment = (comment or "").strip()

    pre_appt = Appointment.objects.filter(pk=appointment_id).first()
    if pre_appt is None:
        raise NotFound("Appointment not found.")
    if pre_appt.customer_id != customer.id:
        raise ForbiddenActionError("You do not have permission to review this appointment.")
    if pre_appt.status != Appointment.Status.COMPLETED:
        raise BusinessRuleError({"status": "Only COMPLETED appointments can be reviewed."})
    if Review.objects.filter(appointment_id=appointment_id).exists():
        raise ConflictError("This appointment has already been reviewed.")

    # Validate and upload media BEFORE acquiring DB row locks.
    resolved_urls = _resolve_review_photo_urls(
        appointment_id,
        photos=photos,
        photo_urls=photo_urls,
    )

    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update(of=("self",))
            .filter(pk=appointment_id)
            .first()
        )
        if appointment is None:
            raise NotFound("Appointment not found.")
        if appointment.customer_id != customer.id:
            raise ForbiddenActionError("You do not have permission to review this appointment.")
        if appointment.status != Appointment.Status.COMPLETED:
            raise BusinessRuleError({"status": "Only COMPLETED appointments can be reviewed."})

        salon = Salon.objects.select_for_update(of=("self",)).get(pk=appointment.salon_id)
        staff = (
            StaffProfile.objects.select_for_update(of=("self",)).get(pk=appointment.staff_id)
            if appointment.staff_id is not None
            else None
        )

        try:
            with transaction.atomic():
                review = Review.objects.create(
                    appointment=appointment,
                    customer=customer,
                    salon=salon,
                    staff=staff,
                    rating=rating,
                    comment=cleaned_comment,
                )
        except IntegrityError as exc:
            raise ConflictError("This appointment has already been reviewed.") from exc

        if resolved_urls:
            ReviewPhoto.objects.bulk_create(
                [ReviewPhoto(review=review, image_url=url) for url in resolved_urls]
            )

        _recalculate_locked_ratings(salon, staff)

    return (
        Review.objects.select_related("customer", "staff__user")
        .prefetch_related(Prefetch("photos", queryset=ReviewPhoto.objects.order_by("id")))
        .get(pk=review.pk)
    )


def _recalculate_locked_ratings(salon: Salon, staff: StaffProfile | None = None) -> None:
    """Recompute cached average ratings from visible (non-hidden) reviews."""
    visible = Review.objects.exclude(ai_analysis__moderation_status="HIDDEN")
    salon_avg = visible.filter(salon_id=salon.id).aggregate(avg=Avg("rating"))["avg"]
    salon.avg_rating = _quantize_rating(salon_avg)
    salon.save(update_fields=["avg_rating"])

    if staff is not None:
        staff_avg = visible.filter(staff_id=staff.id).aggregate(avg=Avg("rating"))["avg"]
        staff.avg_rating = _quantize_rating(staff_avg)
        staff.save(update_fields=["avg_rating"])


def recalculate_review_ratings(salon_id: int, staff_id: int | None = None) -> None:
    """Lock target salon/staff rows inside an atomic block and update average ratings."""
    with transaction.atomic():
        salon = Salon.objects.select_for_update(of=("self",)).filter(pk=salon_id).first()
        if salon is None:
            return
        staff = (
            StaffProfile.objects.select_for_update(of=("self",)).filter(pk=staff_id).first()
            if staff_id is not None
            else None
        )
        _recalculate_locked_ratings(salon, staff)


def list_salon_reviews(salon_id: int) -> QuerySet[Review]:
    """Return paginated visible reviews with photos for an APPROVED salon, or 404."""
    is_public = Salon.objects.filter(
        pk=salon_id,
        status=Salon.Status.APPROVED,
        owner__is_active=True,
    ).exists()
    if not is_public:
        raise NotFound("Salon not found.")

    return (
        Review.objects.filter(salon_id=salon_id)
        .exclude(ai_analysis__moderation_status="HIDDEN")
        .select_related("customer", "staff__user")
        .prefetch_related(Prefetch("photos", queryset=ReviewPhoto.objects.order_by("id")))
        .order_by("-created_at", "-id")
    )
