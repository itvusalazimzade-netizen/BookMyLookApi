import math
from collections.abc import Mapping
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q, QuerySet, Sum
from django.db.models.functions import Coalesce, ExtractHour, TruncDate, TruncMonth
from django.utils import timezone
from rest_framework.exceptions import NotFound

from accounts.models import User
from accounts.services import create_staff_user
from bookings.models import Appointment, AppointmentService, InSalonPayment
from config.exceptions import BusinessRuleError, ConflictError, ForbiddenActionError
from config.storage import save_uploaded_media
from reviews.models import Review, ReviewPhoto
from salons.models import (
    Favorite,
    Salon,
    SalonOperatingHour,
    SalonPhoto,
    Service,
    ServiceCategory,
    StaffPortfolioPhoto,
    StaffProfile,
    StaffService,
    StaffShift,
    StaffTimeOff,
)

EARTH_RADIUS_KM = 6371.0
BAKU_TZ = ZoneInfo("Asia/Baku")
IMAGE_ALLOWED_EXTS = (".jpg", ".jpeg", ".png", ".webp")
CERT_ALLOWED_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".webp")


def haversine_km(
    lat1: float | Decimal,
    lng1: float | Decimal,
    lat2: float | Decimal,
    lng2: float | Decimal,
) -> float:
    """Compute great-circle distance in kilometers with clamped cosine dot product."""
    f_lat1 = float(lat1)
    f_lng1 = float(lng1)
    f_lat2 = float(lat2)
    f_lng2 = float(lng2)
    if f_lat1 == f_lat2 and f_lng1 == f_lng2:
        return 0.0
    phi1 = math.radians(f_lat1)
    phi2 = math.radians(f_lat2)
    delta_lambda = math.radians(f_lng2 - f_lng1)
    cos_val = (
        math.sin(phi1) * math.sin(phi2)
        + math.cos(phi1) * math.cos(phi2) * math.cos(delta_lambda)
    )
    cos_val = max(-1.0, min(1.0, cos_val))
    return EARTH_RADIUS_KM * math.acos(cos_val)


def _clean_param(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text != "" else None


def _parse_finite_float(raw: Any, field_name: str) -> float:
    try:
        val = float(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise BusinessRuleError({field_name: f"Invalid numeric value for {field_name}."}) from exc
    if not math.isfinite(val):
        raise BusinessRuleError({field_name: f"Invalid numeric value for {field_name}."})
    return val


def _parse_decimal(raw: Any, field_name: str) -> Decimal:
    try:
        val = Decimal(str(raw).strip())
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BusinessRuleError({field_name: f"Invalid numeric value for {field_name}."}) from exc
    if not val.is_finite():
        raise BusinessRuleError({field_name: f"Invalid numeric value for {field_name}."})
    return val


def _parse_positive_int(raw: Any, field_name: str) -> int:
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise BusinessRuleError({field_name: f"{field_name} must be an integer."}) from exc
    if val <= 0:
        raise BusinessRuleError({field_name: f"{field_name} must be greater than 0."})
    return val


def list_active_categories() -> QuerySet[ServiceCategory]:
    """Return active service categories ordered deterministically."""
    return ServiceCategory.objects.filter(is_active=True).order_by("id")


def _public_salons_queryset() -> QuerySet[Salon]:
    return Salon.objects.select_related("owner").filter(
        status=Salon.Status.APPROVED,
        owner__is_active=True,
    )


def list_public_salons(filters: Mapping[str, Any] | None = None) -> list[Salon]:
    """Filter public approved salons and optionally annotate/sort by Haversine distance."""
    params = filters or {}
    queryset = _public_salons_queryset()

    search_term = _clean_param(params.get("search"))
    if search_term is not None:
        matching_services = Service.objects.filter(
            salon=OuterRef("pk"),
            is_active=True,
            name__icontains=search_term,
        )
        queryset = queryset.filter(
            Q(name__icontains=search_term)
            | Q(description__icontains=search_term)
            | Q(city__icontains=search_term)
            | Q(address__icontains=search_term)
            | Exists(matching_services)
        )

    city = _clean_param(params.get("city"))
    if city is not None:
        queryset = queryset.filter(city__iexact=city)

    gender_raw = _clean_param(params.get("gender_type"))
    if gender_raw is not None:
        gender_val = gender_raw.upper()
        if gender_val not in Salon.GenderType.values:
            raise BusinessRuleError(
                {"gender_type": f"gender_type must be one of {list(Salon.GenderType.values)}."}
            )
        queryset = queryset.filter(gender_type=gender_val)

    category_raw = _clean_param(params.get("category_id"))
    min_price_raw = _clean_param(params.get("min_price"))
    max_price_raw = _clean_param(params.get("max_price"))

    if any(v is not None for v in (category_raw, min_price_raw, max_price_raw)):
        service_subquery = Service.objects.filter(salon=OuterRef("pk"), is_active=True)
        if category_raw is not None:
            cat_id = _parse_positive_int(category_raw, "category_id")
            service_subquery = service_subquery.filter(category_id=cat_id)
        if min_price_raw is not None:
            min_price = _parse_decimal(min_price_raw, "min_price")
            if min_price < 0:
                raise BusinessRuleError({"min_price": "min_price cannot be negative."})
            service_subquery = service_subquery.filter(price__gte=min_price)
        if max_price_raw is not None:
            max_price = _parse_decimal(max_price_raw, "max_price")
            if max_price < 0:
                raise BusinessRuleError({"max_price": "max_price cannot be negative."})
            service_subquery = service_subquery.filter(price__lte=max_price)
        queryset = queryset.filter(Exists(service_subquery))

    min_rating_raw = _clean_param(params.get("min_rating"))
    if min_rating_raw is not None:
        min_rating = _parse_decimal(min_rating_raw, "min_rating")
        if min_rating < 0 or min_rating > Decimal("5"):
            raise BusinessRuleError({"min_rating": "min_rating must be between 0 and 5."})
        queryset = queryset.filter(avg_rating__gte=min_rating)

    lat_raw = _clean_param(params.get("lat"))
    lng_raw = _clean_param(params.get("lng"))
    radius_raw = _clean_param(params.get("radius_km"))

    if (lat_raw is None) != (lng_raw is None):
        raise BusinessRuleError({"lat": "Both lat and lng must be provided together."})
    if radius_raw is not None and lat_raw is None:
        raise BusinessRuleError({"radius_km": "radius_km requires both lat and lng."})

    if lat_raw is not None and lng_raw is not None:
        lat = _parse_finite_float(lat_raw, "lat")
        lng = _parse_finite_float(lng_raw, "lng")
        if abs(lat) > 90.0:
            raise BusinessRuleError({"lat": "Latitude must be between -90 and 90."})
        if abs(lng) > 180.0:
            raise BusinessRuleError({"lng": "Longitude must be between -180 and 180."})

        radius_km: float | None = None
        if radius_raw is not None:
            radius_km = _parse_finite_float(radius_raw, "radius_km")
            if radius_km <= 0.0:
                raise BusinessRuleError({"radius_km": "radius_km must be greater than 0."})

        salons: list[Salon] = []
        for salon in queryset.order_by("-avg_rating", "id"):
            dist = haversine_km(lat, lng, salon.latitude, salon.longitude)
            if radius_km is not None and dist > radius_km:
                continue
            salon.distance_km = dist
            salons.append(salon)

        salons.sort(key=lambda s: (s.distance_km, -s.avg_rating, s.id))
        return salons

    salons = list(queryset.order_by("-avg_rating", "id"))
    for salon in salons:
        salon.distance_km = None
    return salons


def get_public_salon_detail(salon_id: int) -> Salon:
    """Fetch a public APPROVED salon with active owner and prefetched relations, or 404."""
    salon = (
        _public_salons_queryset()
        .prefetch_related(
            Prefetch(
                "operating_hours",
                queryset=SalonOperatingHour.objects.order_by("day_of_week"),
            ),
            Prefetch(
                "photos",
                queryset=SalonPhoto.objects.order_by("id"),
            ),
            Prefetch(
                "services",
                queryset=Service.objects.filter(is_active=True)
                .select_related("category")
                .order_by("id"),
                to_attr="active_services",
            ),
            Prefetch(
                "staff_profiles",
                queryset=StaffProfile.objects.filter(is_active=True, user__is_active=True)
                .select_related("user")
                .prefetch_related(
                    Prefetch(
                        "portfolio_photos",
                        queryset=StaffPortfolioPhoto.objects.order_by("id"),
                    ),
                    Prefetch(
                        "staff_services",
                        queryset=StaffService.objects.select_related("service"),
                    ),
                )
                .order_by("id"),
                to_attr="active_staff_profiles",
            ),
            Prefetch(
                "reviews",
                queryset=Review.objects.select_related("customer", "staff__user")
                .prefetch_related(Prefetch("photos", queryset=ReviewPhoto.objects.order_by("id")))
                .order_by("-created_at", "-id"),
                to_attr="ordered_reviews",
            ),
        )
        .filter(pk=salon_id)
        .first()
    )
    if salon is None:
        raise NotFound("Salon not found.")
    return salon


def list_customer_favorites(customer: User) -> QuerySet[Favorite]:
    """List favorites for `customer` where the salon remains approved with an active owner."""
    return (
        Favorite.objects.select_related("salon", "salon__owner")
        .filter(
            customer=customer,
            salon__status=Salon.Status.APPROVED,
            salon__owner__is_active=True,
        )
        .order_by("-created_at", "-id")
    )


def add_favorite(customer: User, salon_id: int) -> tuple[Favorite, bool]:
    """Idempotently favorite an APPROVED active-owner salon (`get_or_create`), or raise 404."""
    salon = _public_salons_queryset().filter(pk=salon_id).first()
    if salon is None:
        raise NotFound("Salon not found.")
    return Favorite.objects.get_or_create(customer=customer, salon=salon)


def remove_favorite(customer: User, salon_id: int) -> None:
    """Remove a salon from `customer`'s favorites by `salon_id`, or raise 404."""
    deleted_count, _ = Favorite.objects.filter(customer=customer, salon_id=salon_id).delete()
    if deleted_count == 0:
        raise NotFound("Favorite not found.")


def toggle_favorite(customer: User, salon_id: int) -> tuple[Favorite | None, bool]:
    """Toggle a customer favorite on/off for an APPROVED active-owner salon."""
    existing = Favorite.objects.filter(customer=customer, salon_id=salon_id).first()
    if existing is not None:
        existing.delete()
        return None, False
    favorite, _ = add_favorite(customer, salon_id)
    return favorite, True


def _ensure_baku_aware(dt: datetime) -> datetime:
    if timezone.is_naive(dt):
        return dt.replace(tzinfo=BAKU_TZ)
    return dt.astimezone(BAKU_TZ)


def _validate_day_of_week(day_of_week: Any) -> int:
    if isinstance(day_of_week, bool) or not isinstance(day_of_week, int):
        raise BusinessRuleError({"day_of_week": "day_of_week must be an integer between 0 and 6."})
    if day_of_week < 0 or day_of_week > 6:
        raise BusinessRuleError({"day_of_week": "day_of_week must be between 0 (Mon) and 6 (Sun)."})
    return day_of_week


def _validate_coordinates(latitude: Any, longitude: Any) -> tuple[Decimal, Decimal]:
    lat = _parse_decimal(latitude, "latitude")
    lng = _parse_decimal(longitude, "longitude")
    if abs(lat) > Decimal("90"):
        raise BusinessRuleError({"latitude": "Latitude must be between -90 and 90."})
    if abs(lng) > Decimal("180"):
        raise BusinessRuleError({"longitude": "Longitude must be between -180 and 180."})
    return lat, lng


def _resolve_media_url(
    *,
    uploaded_file=None,
    direct_url: str | None = None,
    subdir: str,
    allowed_exts: tuple[str, ...],
    field_name: str,
    required: bool = False,
) -> str | None:
    """Resolve either a multipart upload via `save_uploaded_media` or a validated URL string."""
    if uploaded_file is not None:
        return save_uploaded_media(
            uploaded_file,
            subdir=subdir,
            allowed_exts=allowed_exts,
            max_mb=5,
        )
    if direct_url is not None:
        cleaned = direct_url.strip()
        if cleaned == "":
            if required:
                raise BusinessRuleError(
                    {field_name: f"A valid {field_name} or uploaded file is required."}
                )
            return ""
        if len(cleaned) > 500:
            raise BusinessRuleError({field_name: f"{field_name} cannot exceed 500 characters."})
        if not cleaned.startswith(("http://", "https://", "/")):
            raise BusinessRuleError(
                {field_name: f"{field_name} must be an http(s) URL or /media/ path."}
            )
        return cleaned
    if required:
        raise BusinessRuleError(
            {field_name: f"A valid {field_name} or uploaded file is required."}
        )
    return None


def get_active_staff_profile_for_user(user: User) -> StaffProfile:
    """Return the active `StaffProfile` for `user` or raise 403 Forbidden."""
    staff_profile = (
        StaffProfile.objects.select_related("salon", "user")
        .filter(user=user, is_active=True, user__is_active=True)
        .first()
    )
    if staff_profile is None:
        raise ForbiddenActionError("Active staff profile required.")
    return staff_profile


def get_owned_salon(owner: User, salon_id: int) -> Salon:
    """Fetch a salon by ID verifying `salon.owner_id == owner.id` (404/403)."""
    salon = Salon.objects.select_related("owner").filter(pk=salon_id).first()
    if salon is None:
        raise NotFound("Salon not found.")
    if salon.owner_id != owner.id:
        raise ForbiddenActionError("You do not have permission to manage this salon.")
    return salon


def get_owner_staff_profile(owner: User, salon_id: int, staff_id: int) -> StaffProfile:
    """Fetch a `StaffProfile` belonging to `owner`'s salon (`404`/`403`)."""
    salon = get_owned_salon(owner, salon_id)
    staff_profile = (
        StaffProfile.objects.select_related("user", "salon")
        .prefetch_related("staff_services")
        .filter(pk=staff_id, salon=salon)
        .first()
    )
    if staff_profile is None:
        raise NotFound("Staff profile not found.")
    return staff_profile


def list_staff_shifts(staff: StaffProfile) -> QuerySet[StaffShift]:
    """List recurring weekly shifts for `staff` ordered by weekday and start time."""
    return StaffShift.objects.filter(staff=staff).order_by("day_of_week", "start_time", "id")


def create_staff_shift(
    staff: StaffProfile,
    *,
    day_of_week: int,
    start_time: time,
    end_time: time,
) -> StaffShift:
    """Create a validated weekly shift (`0..6`, `start_time < end_time`)."""
    dow = _validate_day_of_week(day_of_week)
    if start_time >= end_time:
        raise BusinessRuleError({"end_time": "end_time must be strictly after start_time."})
    return StaffShift.objects.create(
        staff=staff,
        day_of_week=dow,
        start_time=start_time,
        end_time=end_time,
    )


def update_staff_shift(
    staff: StaffProfile,
    shift_id: int,
    *,
    day_of_week: int | None = None,
    start_time: time | None = None,
    end_time: time | None = None,
) -> StaffShift:
    """Partially update a `StaffShift`, enforcing ownership and time bounds."""
    shift = StaffShift.objects.filter(pk=shift_id).first()
    if shift is None:
        raise NotFound("Shift not found.")
    if shift.staff_id != staff.id:
        raise ForbiddenActionError("You do not have permission to modify this shift.")

    new_dow = _validate_day_of_week(day_of_week) if day_of_week is not None else shift.day_of_week
    new_start = start_time if start_time is not None else shift.start_time
    new_end = end_time if end_time is not None else shift.end_time
    if new_start >= new_end:
        raise BusinessRuleError({"end_time": "end_time must be strictly after start_time."})

    shift.day_of_week = new_dow
    shift.start_time = new_start
    shift.end_time = new_end
    shift.save(update_fields=["day_of_week", "start_time", "end_time"])
    return shift


def delete_staff_shift(staff: StaffProfile, shift_id: int) -> None:
    """Delete a `StaffShift` owned by `staff` (`404`/`403`)."""
    shift = StaffShift.objects.filter(pk=shift_id).first()
    if shift is None:
        raise NotFound("Shift not found.")
    if shift.staff_id != staff.id:
        raise ForbiddenActionError("You do not have permission to delete this shift.")
    shift.delete()


def list_staff_time_off(staff: StaffProfile) -> QuerySet[StaffTimeOff]:
    """List scheduled time-off intervals for `staff`."""
    return StaffTimeOff.objects.filter(staff=staff).order_by("start_datetime", "id")


def create_staff_time_off(
    staff: StaffProfile,
    *,
    start_datetime: datetime,
    end_datetime: datetime,
    off_type: str,
    reason: str = "",
) -> StaffTimeOff:
    """Create a validated time-off interval for `staff`."""
    normalized_type = (off_type or "").strip().upper()
    if normalized_type not in StaffTimeOff.Type.values:
        raise BusinessRuleError(
            {"type": f"type must be one of {list(StaffTimeOff.Type.values)}."}
        )
    start_baku = _ensure_baku_aware(start_datetime)
    end_baku = _ensure_baku_aware(end_datetime)
    if start_baku >= end_baku:
        raise BusinessRuleError(
            {"end_datetime": "end_datetime must be strictly after start_datetime."}
        )
    cleaned_reason = (reason or "").strip()
    if len(cleaned_reason) > 255:
        raise BusinessRuleError({"reason": "reason cannot exceed 255 characters."})
    return StaffTimeOff.objects.create(
        staff=staff,
        start_datetime=start_baku,
        end_datetime=end_baku,
        type=normalized_type,
        reason=cleaned_reason,
    )


def delete_staff_time_off(staff: StaffProfile, time_off_id: int) -> None:
    """Delete a `StaffTimeOff` entry owned by `staff` (`404`/`403`)."""
    time_off = StaffTimeOff.objects.filter(pk=time_off_id).first()
    if time_off is None:
        raise NotFound("Time-off entry not found.")
    if time_off.staff_id != staff.id:
        raise ForbiddenActionError("You do not have permission to delete this time-off entry.")
    time_off.delete()


def list_staff_portfolio_photos(staff: StaffProfile) -> QuerySet[StaffPortfolioPhoto]:
    """List portfolio photos belonging to `staff`."""
    return StaffPortfolioPhoto.objects.filter(staff=staff).order_by("id")


def create_staff_portfolio_photo(
    staff: StaffProfile,
    *,
    uploaded_file=None,
    image_url: str | None = None,
    caption: str = "",
) -> StaffPortfolioPhoto:
    """Upload or link a portfolio photo for `staff`."""
    resolved_url = _resolve_media_url(
        uploaded_file=uploaded_file,
        direct_url=image_url,
        subdir=f"staff/{staff.id}/portfolio",
        allowed_exts=IMAGE_ALLOWED_EXTS,
        field_name="image_url",
        required=True,
    )
    cleaned_caption = (caption or "").strip()
    if len(cleaned_caption) > 255:
        raise BusinessRuleError({"caption": "caption cannot exceed 255 characters."})
    return StaffPortfolioPhoto.objects.create(
        staff=staff,
        image_url=resolved_url,
        caption=cleaned_caption,
    )


def delete_staff_portfolio_photo(staff: StaffProfile, photo_id: int) -> None:
    """Delete a portfolio photo owned by `staff` (`404`/`403`)."""
    photo = StaffPortfolioPhoto.objects.filter(pk=photo_id).first()
    if photo is None:
        raise NotFound("Portfolio photo not found.")
    if photo.staff_id != staff.id:
        raise ForbiddenActionError("You do not have permission to delete this photo.")
    photo.delete()


def list_owner_salons(owner: User) -> QuerySet[Salon]:
    """List all salons owned by `owner` regardless of moderation status."""
    return Salon.objects.filter(owner=owner).order_by("-created_at", "-id")


def create_owner_salon(owner: User, data: Mapping[str, Any]) -> Salon:
    """Onboard a new `PENDING` salon for `owner` with dual file/URL media support."""
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip()
    gender_type = (data.get("gender_type") or "").strip().upper()
    address = (data.get("address") or "").strip()
    city = (data.get("city") or "").strip()
    phone = (data.get("phone") or "").strip()
    email = (data.get("email") or "").strip().lower()
    tax_id = (data.get("tax_id") or "").strip()

    for key, val in (
        ("name", name),
        ("address", address),
        ("city", city),
        ("phone", phone),
        ("email", email),
        ("tax_id", tax_id),
    ):
        if not val:
            raise BusinessRuleError({key: f"{key} is required."})

    if gender_type not in Salon.GenderType.values:
        raise BusinessRuleError(
            {"gender_type": f"gender_type must be one of {list(Salon.GenderType.values)}."}
        )

    lat, lng = _validate_coordinates(data.get("latitude"), data.get("longitude"))

    if Salon.objects.filter(tax_id__iexact=tax_id).exists():
        raise BusinessRuleError({"tax_id": "A salon with this tax_id already exists."})

    cert_url = (
        _resolve_media_url(
            uploaded_file=data.get("registration_certificate"),
            direct_url=data.get("registration_certificate_url"),
            subdir="salons/certificates",
            allowed_exts=CERT_ALLOWED_EXTS,
            field_name="registration_certificate_url",
            required=False,
        )
        or ""
    )
    cover_url = (
        _resolve_media_url(
            uploaded_file=data.get("cover_photo"),
            direct_url=data.get("cover_photo_url"),
            subdir="salons/covers",
            allowed_exts=IMAGE_ALLOWED_EXTS,
            field_name="cover_photo_url",
            required=False,
        )
        or ""
    )

    try:
        with transaction.atomic():
            return Salon.objects.create(
                owner=owner,
                name=name,
                description=description,
                gender_type=gender_type,
                address=address,
                city=city,
                latitude=lat,
                longitude=lng,
                phone=phone,
                email=email,
                tax_id=tax_id,
                registration_certificate_url=cert_url,
                cover_photo_url=cover_url,
                status=Salon.Status.PENDING,
            )
    except IntegrityError as exc:
        raise BusinessRuleError({"tax_id": "A salon with this tax_id already exists."}) from exc


def _check_owner_salon_mutable(salon: Salon) -> None:
    if salon.status in (Salon.Status.REJECTED, Salon.Status.SUSPENDED):
        raise ForbiddenActionError(f"Cannot modify a salon in {salon.status} status.")


def _validate_owner_salon_updates(salon: Salon, data: Mapping[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    for text_field in ("name", "address", "city", "phone", "email"):
        if text_field in data:
            val = (data.get(text_field) or "").strip()
            if not val:
                raise BusinessRuleError({text_field: f"{text_field} cannot be blank."})
            updates[text_field] = val.lower() if text_field == "email" else val

    if "description" in data:
        updates["description"] = (data.get("description") or "").strip()

    if "gender_type" in data:
        gender_val = (data.get("gender_type") or "").strip().upper()
        if gender_val not in Salon.GenderType.values:
            raise BusinessRuleError(
                {"gender_type": f"gender_type must be one of {list(Salon.GenderType.values)}."}
            )
        updates["gender_type"] = gender_val

    if "latitude" in data or "longitude" in data:
        lat, lng = _validate_coordinates(
            data.get("latitude", salon.latitude),
            data.get("longitude", salon.longitude),
        )
        if "latitude" in data:
            updates["latitude"] = lat
        if "longitude" in data:
            updates["longitude"] = lng

    if "tax_id" in data:
        new_tax_id = (data.get("tax_id") or "").strip()
        if not new_tax_id:
            raise BusinessRuleError({"tax_id": "tax_id cannot be blank."})
        if Salon.objects.exclude(pk=salon.pk).filter(tax_id__iexact=new_tax_id).exists():
            raise BusinessRuleError({"tax_id": "A salon with this tax_id already exists."})
        updates["tax_id"] = new_tax_id

    return updates


def update_owner_salon(owner: User, salon_id: int, data: Mapping[str, Any]) -> Salon:
    """Update owner's salon; resets CHANGES_REQUESTED -> PENDING, blocks REJECTED/SUSPENDED."""
    # Pre-lock ownership/status/field checks avoid external media uploads on invalid requests.
    pre_salon = get_owned_salon(owner, salon_id)
    _check_owner_salon_mutable(pre_salon)
    updates = _validate_owner_salon_updates(pre_salon, data)

    has_cert_update = (
        data.get("registration_certificate") is not None
        or "registration_certificate_url" in data
    )
    if has_cert_update:
        resolved_cert = _resolve_media_url(
            uploaded_file=data.get("registration_certificate"),
            direct_url=data.get("registration_certificate_url"),
            subdir="salons/certificates",
            allowed_exts=CERT_ALLOWED_EXTS,
            field_name="registration_certificate_url",
            required=False,
        )
        if resolved_cert is not None:
            updates["registration_certificate_url"] = resolved_cert

    if data.get("cover_photo") is not None or "cover_photo_url" in data:
        resolved_cover = _resolve_media_url(
            uploaded_file=data.get("cover_photo"),
            direct_url=data.get("cover_photo_url"),
            subdir="salons/covers",
            allowed_exts=IMAGE_ALLOWED_EXTS,
            field_name="cover_photo_url",
            required=False,
        )
        if resolved_cover is not None:
            updates["cover_photo_url"] = resolved_cover

    with transaction.atomic():
        salon = (
            Salon.objects.select_for_update(of=("self",))
            .select_related("owner")
            .filter(pk=salon_id)
            .first()
        )
        if salon is None:
            raise NotFound("Salon not found.")
        if salon.owner_id != owner.id:
            raise ForbiddenActionError("You do not have permission to manage this salon.")
        _check_owner_salon_mutable(salon)

        if "tax_id" in updates:
            if (
                Salon.objects.exclude(pk=salon.pk)
                .filter(tax_id__iexact=updates["tax_id"])
                .exists()
            ):
                raise BusinessRuleError({"tax_id": "A salon with this tax_id already exists."})

        update_fields: list[str] = []
        for field_name, field_value in updates.items():
            setattr(salon, field_name, field_value)
            update_fields.append(field_name)

        if salon.status == Salon.Status.CHANGES_REQUESTED:
            salon.status = Salon.Status.PENDING
            update_fields.append("status")

        if update_fields:
            try:
                salon.save(update_fields=update_fields)
            except IntegrityError as exc:
                raise BusinessRuleError(
                    {"tax_id": "A salon with this tax_id already exists."}
                ) from exc
        return salon


def upsert_operating_hours(
    owner: User,
    salon_id: int,
    entries: list[Mapping[str, Any]],
) -> list[SalonOperatingHour]:
    """Bulk upsert operating hours (`0..6`), enforcing uniqueness and `open_time < close_time`."""
    salon = get_owned_salon(owner, salon_id)
    if not entries:
        raise BusinessRuleError(
            {"operating_hours": "At least one operating-hour entry is required."}
        )

    seen_days: set[int] = set()
    cleaned_entries: list[tuple[int, time, time, bool]] = []
    for entry in entries:
        dow = _validate_day_of_week(entry.get("day_of_week"))
        if dow in seen_days:
            raise BusinessRuleError(
                {"day_of_week": f"Duplicate operating hours entry for day_of_week={dow}."}
            )
        seen_days.add(dow)

        is_closed = bool(entry.get("is_closed", False))
        open_t = entry.get("open_time")
        close_t = entry.get("close_time")
        if is_closed:
            cleaned_entries.append(
                (dow, open_t or time(0, 0), close_t or time(0, 0), True)
            )
            continue

        if open_t is None or close_t is None:
            raise BusinessRuleError(
                {"open_time": "open_time and close_time are required when is_closed is False."}
            )
        if open_t >= close_t:
            raise BusinessRuleError(
                {"close_time": "close_time must be strictly after open_time when open."}
            )
        cleaned_entries.append((dow, open_t, close_t, False))

    with transaction.atomic():
        for dow, open_t, close_t, is_closed in cleaned_entries:
            SalonOperatingHour.objects.update_or_create(
                salon=salon,
                day_of_week=dow,
                defaults={
                    "open_time": open_t,
                    "close_time": close_t,
                    "is_closed": is_closed,
                },
            )
    return list(SalonOperatingHour.objects.filter(salon=salon).order_by("day_of_week"))


def list_salon_photos(owner: User, salon_id: int) -> QuerySet[SalonPhoto]:
    """List gallery photos for `owner`'s salon."""
    salon = get_owned_salon(owner, salon_id)
    return SalonPhoto.objects.filter(salon=salon).order_by("id")


def add_salon_photo(
    owner: User,
    salon_id: int,
    *,
    uploaded_file=None,
    image_url: str | None = None,
) -> SalonPhoto:
    """Add a salon gallery photo via multipart upload or direct URL."""
    salon = get_owned_salon(owner, salon_id)
    resolved_url = _resolve_media_url(
        uploaded_file=uploaded_file,
        direct_url=image_url,
        subdir=f"salons/{salon.id}/photos",
        allowed_exts=IMAGE_ALLOWED_EXTS,
        field_name="image_url",
        required=True,
    )
    return SalonPhoto.objects.create(salon=salon, image_url=resolved_url)


def delete_salon_photo(owner: User, salon_id: int, photo_id: int) -> None:
    """Delete a gallery photo belonging to `owner`'s salon (`404`/`403`)."""
    salon = get_owned_salon(owner, salon_id)
    photo = SalonPhoto.objects.filter(pk=photo_id, salon=salon).first()
    if photo is None:
        raise NotFound("Salon photo not found.")
    photo.delete()


def list_owner_services(owner: User, salon_id: int) -> QuerySet[Service]:
    """List all services (active and inactive) for `owner`'s salon."""
    salon = get_owned_salon(owner, salon_id)
    return Service.objects.select_related("category").filter(salon=salon).order_by("id")


def get_owner_service(owner: User, salon_id: int, service_id: int) -> Service:
    """Fetch a single service belonging to `owner`'s salon (`404`/`403`)."""
    salon = get_owned_salon(owner, salon_id)
    service = Service.objects.select_related("category").filter(pk=service_id, salon=salon).first()
    if service is None:
        raise NotFound("Service not found.")
    return service


def _validate_active_category(category_id: Any) -> ServiceCategory:
    category = ServiceCategory.objects.filter(pk=category_id, is_active=True).first()
    if category is None:
        raise BusinessRuleError({"category_id": "Active service category not found."})
    return category


def _validate_service_gender(raw_gender: Any) -> str:
    gender_app = (raw_gender or "").strip().upper()
    if gender_app not in Service.GenderApplicability.values:
        raise BusinessRuleError(
            {
                "gender_applicability": (
                    f"Must be one of {list(Service.GenderApplicability.values)}."
                )
            }
        )
    return gender_app


def _validate_service_price(raw_price: Any) -> Decimal:
    price = _parse_decimal(raw_price, "price")
    if price < Decimal("0.00"):
        raise BusinessRuleError({"price": "price cannot be negative."})
    return price


def _validate_service_duration(raw_duration: Any) -> int:
    if isinstance(raw_duration, bool) or not isinstance(raw_duration, int) or raw_duration <= 0:
        raise BusinessRuleError({"duration_minutes": "duration_minutes must be at least 1."})
    return raw_duration


def create_owner_service(owner: User, salon_id: int, data: Mapping[str, Any]) -> Service:
    """Create a bookable service under `owner`'s salon."""
    salon = get_owned_salon(owner, salon_id)
    category = _validate_active_category(data.get("category_id"))

    name = (data.get("name") or "").strip()
    if not name:
        raise BusinessRuleError({"name": "Service name is required."})

    gender_app = _validate_service_gender(
        data.get("gender_applicability") or Service.GenderApplicability.ALL
    )
    price = _validate_service_price(data.get("price"))
    duration = _validate_service_duration(data.get("duration_minutes"))

    return Service.objects.create(
        salon=salon,
        category=category,
        name=name,
        description=(data.get("description") or "").strip(),
        gender_applicability=gender_app,
        price=price,
        duration_minutes=duration,
        is_active=bool(data.get("is_active", True)),
    )


def update_owner_service(
    owner: User,
    salon_id: int,
    service_id: int,
    data: Mapping[str, Any],
) -> Service:
    """Update a service belonging to `owner`'s salon."""
    service = get_owner_service(owner, salon_id, service_id)

    update_fields: list[str] = []
    if "category_id" in data:
        service.category = _validate_active_category(data["category_id"])
        update_fields.append("category")

    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            raise BusinessRuleError({"name": "Service name cannot be blank."})
        service.name = name
        update_fields.append("name")

    if "description" in data:
        service.description = (data.get("description") or "").strip()
        update_fields.append("description")

    if "gender_applicability" in data:
        service.gender_applicability = _validate_service_gender(data.get("gender_applicability"))
        update_fields.append("gender_applicability")

    if "price" in data:
        service.price = _validate_service_price(data.get("price"))
        update_fields.append("price")

    if "duration_minutes" in data:
        service.duration_minutes = _validate_service_duration(data.get("duration_minutes"))
        update_fields.append("duration_minutes")

    if "is_active" in data:
        service.is_active = bool(data.get("is_active"))
        update_fields.append("is_active")

    if update_fields:
        service.save(update_fields=update_fields)
    return service


def delete_owner_service(owner: User, salon_id: int, service_id: int) -> None:
    """Delete an unbooked service, or soft-deactivate if referenced by `AppointmentService`."""
    salon = get_owned_salon(owner, salon_id)
    with transaction.atomic():
        service = (
            Service.objects.select_for_update(of=("self",))
            .filter(pk=service_id, salon=salon)
            .first()
        )
        if service is None:
            raise NotFound("Service not found.")
        # AppointmentService.service uses CASCADE; preserve booked history via soft-deactivate.
        if AppointmentService.objects.filter(service=service).exists():
            if service.is_active:
                service.is_active = False
                service.save(update_fields=["is_active"])
            return
        service.delete()


def _validate_salon_service_ids(salon: Salon, service_ids: list[int] | None) -> list[int]:
    if not service_ids:
        return []
    unique_ids: list[int] = []
    for raw_id in service_ids:
        if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0:
            raise BusinessRuleError({"service_ids": "service_ids must be positive integers."})
        if raw_id not in unique_ids:
            unique_ids.append(raw_id)
    valid_count = Service.objects.filter(id__in=unique_ids, salon=salon).count()
    if valid_count != len(unique_ids):
        raise BusinessRuleError(
            {"service_ids": "All service_ids must belong to this salon."}
        )
    return unique_ids


def _sync_staff_services(staff: StaffProfile, service_ids: list[int]) -> None:
    StaffService.objects.filter(staff=staff).delete()
    if service_ids:
        StaffService.objects.bulk_create(
            [StaffService(staff=staff, service_id=sid) for sid in service_ids]
        )


def list_owner_staff(owner: User, salon_id: int) -> QuerySet[StaffProfile]:
    """List all staff profiles assigned to `owner`'s salon."""
    salon = get_owned_salon(owner, salon_id)
    return (
        StaffProfile.objects.select_related("user")
        .prefetch_related("staff_services")
        .filter(salon=salon)
        .order_by("id")
    )


def add_owner_staff(owner: User, salon_id: int, data: Mapping[str, Any]) -> StaffProfile:
    """Create a new STAFF user or link an existing STAFF/self-OWNER user to the salon."""
    salon = get_owned_salon(owner, salon_id)
    unique_service_ids = _validate_salon_service_ids(salon, data.get("service_ids"))

    user_id = data.get("user_id")
    email = (data.get("email") or "").strip()
    full_name = data.get("full_name")
    phone = data.get("phone")
    password = data.get("password")

    with transaction.atomic():
        if user_id is not None:
            target_user = User.objects.filter(pk=user_id).first()
            if target_user is None:
                raise BusinessRuleError({"user_id": "User not found."})
            _validate_existing_staff_candidate(target_user, owner, field_name="user_id")
        elif any((v or "").strip() for v in (full_name, phone, password)):
            target_user = create_staff_user(
                full_name=full_name or "",
                email=email,
                phone=phone or "",
                password=password or "",
            )
        elif email:
            target_user = User.objects.filter(email__iexact=email).first()
            if target_user is None:
                raise BusinessRuleError(
                    {
                        "email": (
                            "No user found with this email. "
                            "Provide full_name, phone, and password to create a new staff user."
                        )
                    }
                )
            _validate_existing_staff_candidate(target_user, owner, field_name="email")
        else:
            raise BusinessRuleError(
                "Provide user_id/email for an existing user, or full_name, email, phone, "
                "and password to create a new staff user."
            )

        try:
            with transaction.atomic():
                staff_profile = StaffProfile.objects.create(
                    user=target_user,
                    salon=salon,
                    specialization=(data.get("specialization") or "").strip(),
                    bio=(data.get("bio") or "").strip(),
                    is_active=bool(data.get("is_active", True)),
                )
        except IntegrityError as exc:
            raise ConflictError("This user already has a staff profile.") from exc
        if unique_service_ids:
            _sync_staff_services(staff_profile, unique_service_ids)

    return (
        StaffProfile.objects.select_related("user")
        .prefetch_related("staff_services")
        .get(pk=staff_profile.pk)
    )


def _validate_existing_staff_candidate(
    target_user: User,
    owner: User,
    *,
    field_name: str,
) -> None:
    if not target_user.is_active:
        raise BusinessRuleError({field_name: "Cannot assign an inactive user as staff."})
    is_allowed_role = target_user.role == User.Role.STAFF or (
        target_user.role == User.Role.OWNER and target_user.id == owner.id
    )
    if not is_allowed_role:
        raise BusinessRuleError(
            {field_name: "Existing user must have STAFF role or be the salon owner."}
        )
    if StaffProfile.objects.filter(user=target_user).exists():
        raise ConflictError("This user already has a staff profile.")


def update_owner_staff(
    owner: User,
    salon_id: int,
    staff_id: int,
    data: Mapping[str, Any],
) -> StaffProfile:
    """Update a staff profile and optionally replace its qualified `service_ids`."""
    salon = get_owned_salon(owner, salon_id)
    with transaction.atomic():
        staff_profile = (
            StaffProfile.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(pk=staff_id, salon=salon)
            .first()
        )
        if staff_profile is None:
            raise NotFound("Staff profile not found.")

        update_fields: list[str] = []
        if "specialization" in data:
            staff_profile.specialization = (data.get("specialization") or "").strip()
            update_fields.append("specialization")
        if "bio" in data:
            staff_profile.bio = (data.get("bio") or "").strip()
            update_fields.append("bio")
        if "is_active" in data:
            staff_profile.is_active = bool(data.get("is_active"))
            update_fields.append("is_active")

        if "service_ids" in data:
            unique_service_ids = _validate_salon_service_ids(salon, data.get("service_ids"))
            _sync_staff_services(staff_profile, unique_service_ids)

        if update_fields:
            staff_profile.save(update_fields=update_fields)

    return (
        StaffProfile.objects.select_related("user")
        .prefetch_related("staff_services")
        .get(pk=staff_profile.pk)
    )


def delete_owner_staff(owner: User, salon_id: int, staff_id: int) -> None:
    """Remove an unbooked staff profile or soft-deactivate if linked to appointments."""
    salon = get_owned_salon(owner, salon_id)
    with transaction.atomic():
        staff_profile = (
            StaffProfile.objects.select_for_update(of=("self",))
            .filter(pk=staff_id, salon=salon)
            .first()
        )
        if staff_profile is None:
            raise NotFound("Staff profile not found.")
        if Appointment.objects.filter(staff=staff_profile).exists():
            if staff_profile.is_active:
                staff_profile.is_active = False
                staff_profile.save(update_fields=["is_active"])
            return
        staff_profile.delete()


def get_salon_analytics(
    owner: User,
    salon_id: int,
    period: str = "daily",
) -> dict[str, Any]:
    """Aggregate revenue (`COMPLETED` + `PAID`), volume, peak hours, and top staff."""
    salon = get_owned_salon(owner, salon_id)
    normalized_period = (period or "daily").strip().lower()
    if normalized_period not in ("daily", "monthly"):
        raise BusinessRuleError({"period": "period must be 'daily' or 'monthly'."})

    base_qs = Appointment.objects.filter(salon=salon)

    volume_by_status = {status_val: 0 for status_val in Appointment.Status.values}
    for row in base_qs.values("status").annotate(cnt=Count("id")):
        volume_by_status[row["status"]] = row["cnt"]

    paid_completed_qs = base_qs.filter(
        status=Appointment.Status.COMPLETED,
        payment__status=InSalonPayment.Status.PAID,
    )
    total_revenue = paid_completed_qs.aggregate(
        total=Coalesce(Sum("payment__amount"), Decimal("0.00"))
    )["total"]

    if normalized_period == "daily":
        trunc_expr = TruncDate("start_datetime", tzinfo=BAKU_TZ)
        bucket_fmt = "%Y-%m-%d"
    else:
        trunc_expr = TruncMonth("start_datetime", tzinfo=BAKU_TZ)
        bucket_fmt = "%Y-%m"

    revenue_series = [
        {
            "period": row["bucket"].strftime(bucket_fmt),
            "revenue": row["revenue"],
            "appointment_count": row["appointment_count"],
        }
        for row in paid_completed_qs.annotate(bucket=trunc_expr)
        .values("bucket")
        .annotate(
            revenue=Coalesce(Sum("payment__amount"), Decimal("0.00")),
            appointment_count=Count("id"),
        )
        .order_by("bucket")
    ]

    non_cancelled_qs = base_qs.exclude(
        status__in=[Appointment.Status.CANCELLED, Appointment.Status.NO_SHOW]
    )
    peak_hours = [
        {
            "hour": int(row["hour"]),
            "appointment_count": row["appointment_count"],
        }
        for row in non_cancelled_qs.annotate(hour=ExtractHour("start_datetime", tzinfo=BAKU_TZ))
        .values("hour")
        .annotate(appointment_count=Count("id"))
        .order_by("-appointment_count", "hour")
    ]

    top_staff = [
        {
            "staff_id": row["staff_id"],
            "full_name": row["staff__user__full_name"],
            "appointment_count": row["appointment_count"],
            "completed_count": row["completed_count"],
            "revenue": row["revenue"],
        }
        for row in non_cancelled_qs.filter(staff__isnull=False)
        .values("staff_id", "staff__user__full_name")
        .annotate(
            appointment_count=Count("id"),
            completed_count=Count("id", filter=Q(status=Appointment.Status.COMPLETED)),
            revenue=Coalesce(
                Sum(
                    "payment__amount",
                    filter=Q(
                        status=Appointment.Status.COMPLETED,
                        payment__status=InSalonPayment.Status.PAID,
                    ),
                ),
                Decimal("0.00"),
            ),
        )
        .order_by("-revenue", "-appointment_count", "staff_id")
    ]

    return {
        "period": normalized_period,
        "total_revenue": total_revenue,
        "revenue_series": revenue_series,
        "volume_by_status": volume_by_status,
        "peak_hours": peak_hours,
        "top_staff": top_staff,
    }
