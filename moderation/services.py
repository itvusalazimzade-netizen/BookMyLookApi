from collections.abc import Mapping
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from rest_framework.exceptions import NotFound

from accounts.models import User
from config.exceptions import BusinessRuleError
from moderation.models import AuditLog
from salons.models import Salon, Service, ServiceCategory

SALON_REVIEW_TARGET_STATUSES = (
    Salon.Status.APPROVED,
    Salon.Status.REJECTED,
    Salon.Status.CHANGES_REQUESTED,
    Salon.Status.SUSPENDED,
)


def list_admin_salons(status_filter: str | None = None) -> QuerySet[Salon]:
    """List salons for admin moderation, optionally filtered by status."""
    qs = Salon.objects.select_related("owner", "reviewed_by").order_by("-created_at", "-id")
    if status_filter is not None and status_filter.strip() != "":
        normalized = status_filter.strip().upper()
        if normalized not in Salon.Status.values:
            raise BusinessRuleError(
                {"status": f"status must be one of {list(Salon.Status.values)}."}
            )
        qs = qs.filter(status=normalized)
    return qs


def review_salon(
    admin_user: User,
    salon_id: int,
    new_status: str,
    admin_note: str = "",
) -> Salon:
    """Moderate a salon status and atomically append an AuditLog entry."""
    normalized_status = (new_status or "").strip().upper()
    if normalized_status not in SALON_REVIEW_TARGET_STATUSES:
        raise BusinessRuleError(
            {
                "status": (
                    f"status must be one of {[s.value for s in SALON_REVIEW_TARGET_STATUSES]}."
                )
            }
        )

    cleaned_note = (admin_note or "").strip()

    with transaction.atomic():
        salon = (
            Salon.objects.select_for_update(of=("self",))
            .select_related("owner", "reviewed_by")
            .filter(pk=salon_id)
            .first()
        )
        if salon is None:
            raise NotFound("Salon not found.")

        previous_status = salon.status
        salon.status = normalized_status
        salon.admin_note = cleaned_note
        salon.reviewed_by = admin_user
        salon.reviewed_at = timezone.now()
        salon.save(update_fields=["status", "admin_note", "reviewed_by", "reviewed_at"])

        AuditLog.objects.create(
            actor=admin_user,
            action=f"SALON_{normalized_status}",
            target_type="SALON",
            target_id=salon.id,
            details={
                "previous_status": previous_status,
                "new_status": normalized_status,
                "admin_note": cleaned_note,
                "salon_name": salon.name,
            },
        )
        return salon


def list_admin_users(
    *,
    role_filter: str | None = None,
    is_active_filter: str | None = None,
    search: str | None = None,
) -> QuerySet[User]:
    """List users for admin management with optional role, active, and search filters."""
    qs = User.objects.order_by("-created_at", "-id")
    if role_filter is not None and role_filter.strip() != "":
        normalized_role = role_filter.strip().upper()
        if normalized_role not in User.Role.values:
            raise BusinessRuleError({"role": f"role must be one of {list(User.Role.values)}."})
        qs = qs.filter(role=normalized_role)

    if is_active_filter is not None and is_active_filter.strip() != "":
        lowered = is_active_filter.strip().lower()
        if lowered in ("true", "1", "yes"):
            qs = qs.filter(is_active=True)
        elif lowered in ("false", "0", "no"):
            qs = qs.filter(is_active=False)
        else:
            raise BusinessRuleError({"is_active": "is_active must be 'true' or 'false'."})

    if search is not None and search.strip() != "":
        term = search.strip()
        qs = qs.filter(
            Q(full_name__icontains=term)
            | Q(email__icontains=term)
            | Q(phone__icontains=term)
        )
    return qs


def moderate_user(
    admin_user: User,
    user_id: int,
    is_active: bool,
    reason: str = "",
) -> User:
    """Activate or suspend a user account and record an AuditLog entry."""
    if not isinstance(is_active, bool):
        raise BusinessRuleError({"is_active": "is_active must be a boolean."})
    if user_id == admin_user.id and not is_active:
        raise BusinessRuleError(
            {"is_active": "Administrators cannot suspend their own account."}
        )

    cleaned_reason = (reason or "").strip()

    with transaction.atomic():
        target_user = User.objects.select_for_update(of=("self",)).filter(pk=user_id).first()
        if target_user is None:
            raise NotFound("User not found.")
        if target_user.id == admin_user.id and not is_active:
            raise BusinessRuleError(
                {"is_active": "Administrators cannot suspend their own account."}
            )

        previous_is_active = target_user.is_active
        target_user.is_active = is_active
        target_user.save(update_fields=["is_active"])

        AuditLog.objects.create(
            actor=admin_user,
            action="USER_ACTIVATED" if is_active else "USER_SUSPENDED",
            target_type="USER",
            target_id=target_user.id,
            details={
                "previous_is_active": previous_is_active,
                "new_is_active": is_active,
                "reason": cleaned_reason,
                "user_email": target_user.email,
                "user_role": target_user.role,
            },
        )
        return target_user


def list_audit_logs(
    *,
    action_filter: str | None = None,
    target_type_filter: str | None = None,
) -> QuerySet[AuditLog]:
    """List admin audit logs ordered newest-first."""
    qs = AuditLog.objects.select_related("actor").order_by("-created_at", "-id")
    if action_filter is not None and action_filter.strip() != "":
        qs = qs.filter(action__iexact=action_filter.strip())
    if target_type_filter is not None and target_type_filter.strip() != "":
        qs = qs.filter(target_type__iexact=target_type_filter.strip())
    return qs


def list_admin_categories() -> QuerySet[ServiceCategory]:
    """List all service categories (active and inactive) for admin management."""
    return ServiceCategory.objects.order_by("id")


def get_admin_category(category_id: int) -> ServiceCategory:
    """Fetch a single service category or raise 404."""
    category = ServiceCategory.objects.filter(pk=category_id).first()
    if category is None:
        raise NotFound("Service category not found.")
    return category


def create_admin_category(data: Mapping[str, Any]) -> ServiceCategory:
    """Create a new service category enforcing case-insensitive unique naming."""
    name = (data.get("name") or "").strip()
    if not name:
        raise BusinessRuleError({"name": "Category name is required."})
    if ServiceCategory.objects.filter(name__iexact=name).exists():
        raise BusinessRuleError({"name": "A service category with this name already exists."})

    try:
        return ServiceCategory.objects.create(
            name=name,
            description=(data.get("description") or "").strip(),
            is_active=bool(data.get("is_active", True)),
        )
    except IntegrityError as exc:
        raise BusinessRuleError(
            {"name": "A service category with this name already exists."}
        ) from exc


def update_admin_category(category_id: int, data: Mapping[str, Any]) -> ServiceCategory:
    """Partially update a service category."""
    category = get_admin_category(category_id)
    update_fields: list[str] = []

    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            raise BusinessRuleError({"name": "Category name cannot be blank."})
        if ServiceCategory.objects.exclude(pk=category.id).filter(name__iexact=name).exists():
            raise BusinessRuleError(
                {"name": "A service category with this name already exists."}
            )
        category.name = name
        update_fields.append("name")

    if "description" in data:
        category.description = (data.get("description") or "").strip()
        update_fields.append("description")

    if "is_active" in data:
        category.is_active = bool(data["is_active"])
        update_fields.append("is_active")

    if update_fields:
        try:
            category.save(update_fields=update_fields)
        except IntegrityError as exc:
            raise BusinessRuleError(
                {"name": "A service category with this name already exists."}
            ) from exc
    return category


def delete_admin_category(category_id: int) -> None:
    """Delete an unreferenced category, or soft-deactivate if linked to services."""
    with transaction.atomic():
        category = (
            ServiceCategory.objects.select_for_update(of=("self",))
            .filter(pk=category_id)
            .first()
        )
        if category is None:
            raise NotFound("Service category not found.")
        if Service.objects.filter(category=category).exists():
            if category.is_active:
                category.is_active = False
                category.save(update_fields=["is_active"])
            return
        category.delete()
