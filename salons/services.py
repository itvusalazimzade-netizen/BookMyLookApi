import math
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet
from rest_framework.exceptions import NotFound

from accounts.models import User
from config.exceptions import BusinessRuleError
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
)

EARTH_RADIUS_KM = 6371.0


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
                queryset=StaffProfile.objects.filter(is_active=True)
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
