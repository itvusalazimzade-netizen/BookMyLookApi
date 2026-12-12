import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from rest_framework.exceptions import NotFound

from accounts.models import User
from bookings.models import Appointment, AppointmentService, InSalonPayment
from config.exceptions import BusinessRuleError, ConflictError, ForbiddenActionError
from salons.models import (
    Salon,
    SalonOperatingHour,
    Service,
    StaffProfile,
    StaffShift,
    StaffTimeOff,
)
from salons.services import get_active_staff_profile_for_user

BAKU_TZ = ZoneInfo("Asia/Baku")
SLOT_STEP_MINUTES = 15
CANCELLATION_CUTOFF = timedelta(hours=2)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_CONFIRMATION_CODE_ATTEMPTS = 5
ACTIVE_APPOINTMENT_STATUSES = (
    Appointment.Status.PENDING,
    Appointment.Status.CONFIRMED,
    Appointment.Status.IN_PROGRESS,
)
EDITABLE_APPOINTMENT_STATUSES = (
    Appointment.Status.PENDING,
    Appointment.Status.CONFIRMED,
)
ALLOWED_STATUS_TRANSITIONS: dict[str, tuple[str, ...]] = {
    Appointment.Status.PENDING: (
        Appointment.Status.CONFIRMED,
        Appointment.Status.CANCELLED,
    ),
    Appointment.Status.CONFIRMED: (
        Appointment.Status.IN_PROGRESS,
        Appointment.Status.COMPLETED,
        Appointment.Status.NO_SHOW,
    ),
    Appointment.Status.IN_PROGRESS: (
        Appointment.Status.COMPLETED,
        Appointment.Status.NO_SHOW,
    ),
}
PAYMENT_SETTLEMENT_ALLOWED_STATUSES = (
    Appointment.Status.CONFIRMED,
    Appointment.Status.IN_PROGRESS,
    Appointment.Status.COMPLETED,
)


def _notify_booking_confirmed(appointment_id: int) -> None:
    """Dispatch BOOKING_CONFIRMED notifications after transaction commit."""
    from notifications.models import Notification
    from notifications.services import notify_appointment_event

    notify_appointment_event(appointment_id, Notification.Type.BOOKING_CONFIRMED)


def _notify_booking_cancelled(appointment_id: int) -> None:
    """Dispatch CANCELLED notifications after transaction commit."""
    from notifications.models import Notification
    from notifications.services import notify_appointment_event

    notify_appointment_event(appointment_id, Notification.Type.CANCELLED)


def _notify_status_changed(appointment_id: int) -> None:
    """Dispatch STATUS_CHANGED notifications after transaction commit."""
    from notifications.models import Notification
    from notifications.services import notify_appointment_event

    notify_appointment_event(appointment_id, Notification.Type.STATUS_CHANGED)


def _ensure_baku_aware(dt: datetime) -> datetime:
    """Normalize a naive or aware datetime to `Asia/Baku`."""
    if timezone.is_naive(dt):
        return dt.replace(tzinfo=BAKU_TZ)
    return dt.astimezone(BAKU_TZ)


def _generate_confirmation_code() -> str:
    """Generate a candidate `BML-XXXXXX` booking confirmation code."""
    suffix = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    return f"BML-{suffix}"


def _validate_positive_int(raw_id: int, field_name: str) -> int:
    if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id <= 0:
        raise BusinessRuleError({field_name: f"{field_name} must be a positive integer."})
    return raw_id


def _validate_positive_int_list(service_ids: list[int] | None) -> list[int]:
    if not service_ids:
        raise BusinessRuleError({"service_ids": "At least one service must be selected."})
    cleaned = [_validate_positive_int(raw_id, "service_ids") for raw_id in service_ids]
    return list(dict.fromkeys(cleaned))


def _resolve_active_salon_services(salon_id: int, service_ids: list[int] | None) -> list[Service]:
    unique_ids = _validate_positive_int_list(service_ids)
    services_by_id = Service.objects.filter(
        id__in=unique_ids,
        salon_id=salon_id,
        is_active=True,
    ).in_bulk()
    if len(services_by_id) != len(unique_ids):
        raise BusinessRuleError(
            {"service_ids": "All selected services must be active and belong to this salon."}
        )
    return [services_by_id[sid] for sid in unique_ids]


def _get_salon_operating_window(
    salon_id: int,
    target_date: date,
) -> tuple[datetime, datetime] | None:
    operating_hour = SalonOperatingHour.objects.filter(
        salon_id=salon_id,
        day_of_week=target_date.weekday(),
    ).first()
    if operating_hour is None or operating_hour.is_closed:
        return None
    if operating_hour.open_time >= operating_hour.close_time:
        return None
    salon_open = datetime.combine(target_date, operating_hour.open_time, tzinfo=BAKU_TZ)
    salon_close = datetime.combine(target_date, operating_hour.close_time, tzinfo=BAKU_TZ)
    return salon_open, salon_close


def _assert_within_operating_window(
    salon_id: int,
    start_baku: datetime,
    end_baku: datetime,
) -> None:
    operating_window = _get_salon_operating_window(salon_id, start_baku.date())
    if operating_window is None:
        raise BusinessRuleError("Salon is closed on the requested date.")
    salon_open, salon_close = operating_window
    if start_baku < salon_open or end_baku > salon_close:
        raise BusinessRuleError("Requested time slot is outside salon operating hours.")


def _qualified_staff_queryset(
    salon_id: int,
    unique_service_ids: list[int],
    *,
    staff_id: int | None = None,
) -> QuerySet[StaffProfile]:
    qs = StaffProfile.objects.filter(
        salon_id=salon_id,
        is_active=True,
        user__is_active=True,
    )
    if staff_id is not None:
        qs = qs.filter(pk=staff_id)
    return (
        qs.annotate(
            matched_services=Count(
                "staff_services__service_id",
                filter=Q(staff_services__service_id__in=unique_service_ids),
                distinct=True,
            )
        )
        .filter(matched_services=len(unique_service_ids))
        .order_by("id")
    )


def _is_staff_free(
    staff_id: int,
    target_date: date,
    start_baku: datetime,
    end_baku: datetime,
    *,
    exclude_appointment_id: int | None = None,
) -> bool:
    shifts = StaffShift.objects.filter(staff_id=staff_id, day_of_week=target_date.weekday())
    has_shift = any(
        datetime.combine(target_date, shift.start_time, tzinfo=BAKU_TZ) <= start_baku
        and end_baku <= datetime.combine(target_date, shift.end_time, tzinfo=BAKU_TZ)
        for shift in shifts
        if shift.start_time < shift.end_time
    )
    if not has_shift:
        return False

    if StaffTimeOff.objects.filter(
        staff_id=staff_id,
        start_datetime__lt=end_baku,
        end_datetime__gt=start_baku,
    ).exists():
        return False

    appt_qs = Appointment.objects.filter(
        staff_id=staff_id,
        status__in=ACTIVE_APPOINTMENT_STATUSES,
        start_datetime__lt=end_baku,
        end_datetime__gt=start_baku,
    )
    if exclude_appointment_id is not None:
        appt_qs = appt_qs.exclude(pk=exclude_appointment_id)
    return not appt_qs.exists()


def _lock_and_pick_staff(
    *,
    salon_id: int,
    unique_service_ids: list[int],
    start_baku: datetime,
    end_baku: datetime,
    explicit_staff_id: int | None = None,
    preferred_staff_id: int | None = None,
    exclude_appointment_id: int | None = None,
) -> StaffProfile:
    """Lock candidate `StaffProfile` rows by ascending `id` and pick the first free stylist."""
    target_date = start_baku.date()
    if explicit_staff_id is not None:
        _validate_positive_int(explicit_staff_id, "staff_id")
        if not _qualified_staff_queryset(
            salon_id, unique_service_ids, staff_id=explicit_staff_id
        ).exists():
            raise BusinessRuleError(
                {"staff_id": "Selected stylist is not active or qualified for these services."}
            )
        locked = (
            StaffProfile.objects.select_for_update(of=("self",))
            .filter(
                pk=explicit_staff_id,
                salon_id=salon_id,
                is_active=True,
                user__is_active=True,
            )
            .first()
        )
        if locked is None or not _is_staff_free(
            locked.id,
            target_date,
            start_baku,
            end_baku,
            exclude_appointment_id=exclude_appointment_id,
        ):
            raise ConflictError("Selected stylist is not available for this time slot.")
        return locked

    qualified_ids = list(
        _qualified_staff_queryset(salon_id, unique_service_ids).values_list("id", flat=True)
    )
    if not qualified_ids:
        raise ConflictError("No qualified stylist is available for the selected services.")

    # Acquire row locks deterministically by ascending `id` to prevent cross-transaction deadlocks.
    locked_candidates = list(
        StaffProfile.objects.select_for_update(of=("self",))
        .filter(
            id__in=qualified_ids,
            salon_id=salon_id,
            is_active=True,
            user__is_active=True,
        )
        .order_by("id")
    )
    ordered_candidates = locked_candidates
    if preferred_staff_id is not None:
        preferred = [s for s in locked_candidates if s.id == preferred_staff_id]
        others = [s for s in locked_candidates if s.id != preferred_staff_id]
        ordered_candidates = preferred + others

    for candidate in ordered_candidates:
        if _is_staff_free(
            candidate.id,
            target_date,
            start_baku,
            end_baku,
            exclude_appointment_id=exclude_appointment_id,
        ):
            return candidate

    raise ConflictError("No qualified stylist is free for the requested time slot.")


def _assert_customer_can_modify_appointment(
    appointment: Appointment | None,
    customer: User,
    *,
    action: str,
    past_participle: str,
    now_utc: datetime,
) -> Appointment:
    if appointment is None:
        raise NotFound("Appointment not found.")
    if appointment.customer_id != customer.id:
        raise ForbiddenActionError(
            f"You do not have permission to {action} this appointment."
        )
    if appointment.status not in EDITABLE_APPOINTMENT_STATUSES:
        raise BusinessRuleError(
            {"status": f"Cannot {action} an appointment with status {appointment.status}."}
        )
    if appointment.start_datetime - now_utc < CANCELLATION_CUTOFF:
        raise BusinessRuleError(
            {
                "start_datetime": (
                    f"Appointments cannot be {past_participle} less than 2 hours before start."
                )
            }
        )
    return appointment


def _load_appointment_for_response(appointment_id: int) -> Appointment:
    return (
        Appointment.objects.select_related("customer", "salon", "staff__user", "payment")
        .prefetch_related("appointment_services__service")
        .get(pk=appointment_id)
    )


def compute_available_slots(
    salon_id: int,
    target_date: date,
    service_ids: list[int],
    staff_id: int | None = None,
) -> list[dict]:
    """Compute 15-minute bookable slot windows for an approved salon on `target_date`."""
    salon = (
        Salon.objects.select_related("owner")
        .filter(pk=salon_id, status=Salon.Status.APPROVED, owner__is_active=True)
        .first()
    )
    if salon is None:
        raise NotFound("Salon not found.")

    now_utc = timezone.now()
    today_baku = now_utc.astimezone(BAKU_TZ).date()
    if target_date < today_baku:
        raise BusinessRuleError({"date": "Cannot compute slots for a past date."})

    if staff_id is not None:
        _validate_positive_int(staff_id, "staff_id")

    services = _resolve_active_salon_services(salon_id, service_ids)
    unique_service_ids = [svc.id for svc in services]
    total_duration = sum(svc.duration_minutes for svc in services)

    operating_window = _get_salon_operating_window(salon_id, target_date)
    if operating_window is None:
        return []
    salon_open, salon_close = operating_window

    staff_ids = list(
        _qualified_staff_queryset(salon_id, unique_service_ids, staff_id=staff_id)
        .values_list("id", flat=True)
    )
    if not staff_ids:
        return []

    shifts_by_staff: dict[int, list[tuple[datetime, datetime]]] = {sid: [] for sid in staff_ids}
    for shift in StaffShift.objects.filter(
        staff_id__in=staff_ids,
        day_of_week=target_date.weekday(),
    ):
        sh_start = max(salon_open, datetime.combine(target_date, shift.start_time, tzinfo=BAKU_TZ))
        sh_end = min(salon_close, datetime.combine(target_date, shift.end_time, tzinfo=BAKU_TZ))
        if sh_start < sh_end:
            shifts_by_staff[shift.staff_id].append((sh_start, sh_end))

    busy_by_staff: dict[int, list[tuple[datetime, datetime]]] = {sid: [] for sid in staff_ids}
    for time_off in StaffTimeOff.objects.filter(
        staff_id__in=staff_ids,
        start_datetime__lt=salon_close,
        end_datetime__gt=salon_open,
    ):
        busy_by_staff[time_off.staff_id].append((time_off.start_datetime, time_off.end_datetime))

    for appt in Appointment.objects.filter(
        staff_id__in=staff_ids,
        status__in=ACTIVE_APPOINTMENT_STATUSES,
        start_datetime__lt=salon_close,
        end_datetime__gt=salon_open,
    ):
        if appt.staff_id is not None:
            busy_by_staff[appt.staff_id].append((appt.start_datetime, appt.end_datetime))

    slots: list[dict] = []
    step = timedelta(minutes=SLOT_STEP_MINUTES)
    duration_delta = timedelta(minutes=total_duration)
    cursor = salon_open

    while cursor + duration_delta <= salon_close:
        slot_start = cursor
        slot_end = cursor + duration_delta
        cursor += step

        if slot_start <= now_utc:
            continue

        available_staff_ids: list[int] = []
        for sid in staff_ids:
            shifts = shifts_by_staff[sid]
            has_covering_shift = any(
                sh_start <= slot_start and slot_end <= sh_end for sh_start, sh_end in shifts
            )
            if not has_covering_shift:
                continue
            busy_intervals = busy_by_staff[sid]
            if any(b_start < slot_end and b_end > slot_start for b_start, b_end in busy_intervals):
                continue
            available_staff_ids.append(sid)

        if available_staff_ids:
            slots.append(
                {
                    "start_datetime": slot_start,
                    "end_datetime": slot_end,
                    "available_staff_ids": available_staff_ids,
                }
            )

    return slots


def list_customer_appointments(
    customer: User,
    status_filter: str | None = None,
) -> QuerySet[Appointment]:
    """List appointments owned by `customer`, optionally filtered by status."""
    qs = (
        Appointment.objects.select_related("salon", "staff__user", "payment")
        .prefetch_related("appointment_services__service")
        .filter(customer=customer)
    )
    if status_filter is not None and status_filter.strip() != "":
        normalized = status_filter.strip().upper()
        if normalized not in Appointment.Status.values:
            raise BusinessRuleError(
                {"status": f"status must be one of {list(Appointment.Status.values)}."}
            )
        qs = qs.filter(status=normalized)
    return qs.order_by("-start_datetime", "-id")


def get_customer_appointment(customer: User, appointment_id: int) -> Appointment:
    """Fetch a single appointment owned by `customer`, raising 404 or 403 otherwise."""
    appointment = (
        Appointment.objects.select_related("salon", "staff__user", "payment")
        .prefetch_related("appointment_services__service")
        .filter(pk=appointment_id)
        .first()
    )
    if appointment is None:
        raise NotFound("Appointment not found.")
    if appointment.customer_id != customer.id:
        raise ForbiddenActionError("You do not have permission to access this appointment.")
    return appointment


def create_appointment(
    customer: User,
    salon_id: int,
    service_ids: list[int],
    start_datetime: datetime,
    staff_id: int | None = None,
    customer_note: str = "",
) -> Appointment:
    """Atomically book an appointment with PostgreSQL `SELECT ... FOR UPDATE` staff locking."""
    salon = Salon.objects.select_related("owner").filter(pk=salon_id).first()
    if salon is None:
        raise NotFound("Salon not found.")
    if salon.status != Salon.Status.APPROVED or not salon.owner.is_active:
        raise BusinessRuleError("Salon is not currently accepting bookings.")

    start_baku = _ensure_baku_aware(start_datetime)
    if start_baku <= timezone.now():
        raise BusinessRuleError({"start_datetime": "Appointment start time must be in the future."})

    services = _resolve_active_salon_services(salon_id, service_ids)
    unique_service_ids = [svc.id for svc in services]
    total_duration = sum(svc.duration_minutes for svc in services)
    estimated_total = sum((svc.price for svc in services), Decimal("0.00"))
    end_baku = start_baku + timedelta(minutes=total_duration)
    _assert_within_operating_window(salon_id, start_baku, end_baku)

    any_staff_requested = staff_id is None
    note_text = (customer_note or "").strip()

    with transaction.atomic():
        chosen_staff = _lock_and_pick_staff(
            salon_id=salon_id,
            unique_service_ids=unique_service_ids,
            start_baku=start_baku,
            end_baku=end_baku,
            explicit_staff_id=staff_id,
        )

        appointment = None
        for _ in range(MAX_CONFIRMATION_CODE_ATTEMPTS):
            code = _generate_confirmation_code()
            if Appointment.objects.filter(confirmation_code=code).exists():
                continue
            try:
                with transaction.atomic():
                    appointment = Appointment.objects.create(
                        customer=customer,
                        salon=salon,
                        staff=chosen_staff,
                        confirmation_code=code,
                        start_datetime=start_baku,
                        end_datetime=end_baku,
                        status=Appointment.Status.CONFIRMED,
                        any_staff_requested=any_staff_requested,
                        total_duration_minutes=total_duration,
                        estimated_total_price=estimated_total,
                        customer_note=note_text,
                    )
                break
            except IntegrityError as exc:
                if "confirmation_code" not in str(exc).lower():
                    raise

        if appointment is None:
            raise ConflictError("Could not generate a unique confirmation code. Please retry.")

        AppointmentService.objects.bulk_create(
            [
                AppointmentService(
                    appointment=appointment,
                    service=svc,
                    price_at_booking=svc.price,
                    duration_at_booking=svc.duration_minutes,
                )
                for svc in services
            ]
        )
        InSalonPayment.objects.create(
            appointment=appointment,
            amount=estimated_total,
            method=InSalonPayment.Method.CASH,
            status=InSalonPayment.Status.UNPAID,
            paid_at=None,
        )
        appt_id = appointment.id
        transaction.on_commit(lambda: _notify_booking_confirmed(appt_id))

    return _load_appointment_for_response(appt_id)


def reschedule_appointment(
    customer: User,
    appointment_id: int,
    new_start_datetime: datetime,
    staff_id: int | None = None,
) -> Appointment:
    """Reschedule a future appointment >= 2h before start, keeping booked totals immutable."""
    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update(of=("self",))
            .select_related("salon", "salon__owner", "staff", "payment")
            .filter(pk=appointment_id)
            .first()
        )
        now_utc = timezone.now()
        appointment = _assert_customer_can_modify_appointment(
            appointment,
            customer,
            action="reschedule",
            past_participle="rescheduled",
            now_utc=now_utc,
        )

        if (
            appointment.salon.status != Salon.Status.APPROVED
            or not appointment.salon.owner.is_active
        ):
            raise BusinessRuleError("Salon is not currently accepting bookings.")

        new_start_baku = _ensure_baku_aware(new_start_datetime)
        if new_start_baku <= now_utc:
            raise BusinessRuleError({"new_start_datetime": "New start time must be in the future."})

        new_end_baku = new_start_baku + timedelta(minutes=appointment.total_duration_minutes)
        _assert_within_operating_window(appointment.salon_id, new_start_baku, new_end_baku)

        appt_service_ids = list(
            dict.fromkeys(
                AppointmentService.objects.filter(appointment=appointment).values_list(
                    "service_id", flat=True
                )
            )
        )

        if staff_id is not None:
            chosen_staff = _lock_and_pick_staff(
                salon_id=appointment.salon_id,
                unique_service_ids=appt_service_ids,
                start_baku=new_start_baku,
                end_baku=new_end_baku,
                explicit_staff_id=staff_id,
                exclude_appointment_id=appointment.id,
            )
            appointment.any_staff_requested = False
        elif appointment.any_staff_requested:
            chosen_staff = _lock_and_pick_staff(
                salon_id=appointment.salon_id,
                unique_service_ids=appt_service_ids,
                start_baku=new_start_baku,
                end_baku=new_end_baku,
                preferred_staff_id=appointment.staff_id,
                exclude_appointment_id=appointment.id,
            )
        else:
            if appointment.staff_id is None:
                raise BusinessRuleError("No stylist is assigned to this appointment.")
            locked_staff = (
                StaffProfile.objects.select_for_update(of=("self",))
                .filter(
                    pk=appointment.staff_id,
                    salon_id=appointment.salon_id,
                    is_active=True,
                    user__is_active=True,
                )
                .first()
            )
            if locked_staff is None or not _is_staff_free(
                locked_staff.id,
                new_start_baku.date(),
                new_start_baku,
                new_end_baku,
                exclude_appointment_id=appointment.id,
            ):
                raise ConflictError("Assigned stylist is not free for the rescheduled slot.")
            chosen_staff = locked_staff

        appointment.staff = chosen_staff
        appointment.start_datetime = new_start_baku
        appointment.end_datetime = new_end_baku
        appointment.save(
            update_fields=[
                "staff",
                "any_staff_requested",
                "start_datetime",
                "end_datetime",
                "updated_at",
            ]
        )
        appt_id = appointment.id
        transaction.on_commit(lambda: _notify_status_changed(appt_id))

    return _load_appointment_for_response(appt_id)


def cancel_appointment(
    customer: User,
    appointment_id: int,
    cancellation_reason: str = "",
) -> Appointment:
    """Cancel a PENDING/CONFIRMED appointment >= 2 hours before start_datetime."""
    reason = (cancellation_reason or "").strip()
    if len(reason) > 255:
        raise BusinessRuleError(
            {"cancellation_reason": "cancellation_reason cannot exceed 255 characters."}
        )

    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update(of=("self",))
            .filter(pk=appointment_id)
            .first()
        )
        now_utc = timezone.now()
        appointment = _assert_customer_can_modify_appointment(
            appointment,
            customer,
            action="cancel",
            past_participle="cancelled",
            now_utc=now_utc,
        )

        appointment.status = Appointment.Status.CANCELLED
        appointment.cancellation_reason = reason
        appointment.cancelled_at = now_utc
        appointment.save(
            update_fields=["status", "cancellation_reason", "cancelled_at", "updated_at"]
        )
        appt_id = appointment.id
        transaction.on_commit(lambda: _notify_booking_cancelled(appt_id))

    return _load_appointment_for_response(appt_id)


def get_voucher_data(user: User, appointment_id: int) -> dict:
    """Return itemized Pay-at-Salon booking voucher data for the appointment owner."""
    appointment = (
        Appointment.objects.select_related("customer", "salon", "staff__user", "payment")
        .prefetch_related("appointment_services__service")
        .filter(pk=appointment_id)
        .first()
    )
    if appointment is None:
        raise NotFound("Appointment not found.")
    if appointment.customer_id != user.id:
        raise ForbiddenActionError("You do not have permission to view this voucher.")

    payment = getattr(appointment, "payment", None)
    staff_obj = appointment.staff
    return {
        "appointment_id": appointment.id,
        "confirmation_code": appointment.confirmation_code,
        "status": appointment.status,
        "any_staff_requested": appointment.any_staff_requested,
        "start_datetime": appointment.start_datetime,
        "end_datetime": appointment.end_datetime,
        "total_duration_minutes": appointment.total_duration_minutes,
        "estimated_total_price": appointment.estimated_total_price,
        "customer_note": appointment.customer_note,
        "customer": {
            "id": appointment.customer_id,
            "full_name": appointment.customer.full_name,
            "phone": appointment.customer.phone,
        },
        "salon": {
            "id": appointment.salon_id,
            "name": appointment.salon.name,
            "address": appointment.salon.address,
            "city": appointment.salon.city,
            "phone": appointment.salon.phone,
        },
        "staff": (
            {
                "id": staff_obj.id,
                "full_name": staff_obj.user.full_name,
                "specialization": staff_obj.specialization,
            }
            if staff_obj is not None
            else None
        ),
        "appointment_services": [
            {
                "id": item.id,
                "service_id": item.service_id,
                "service_name": item.service.name,
                "price_at_booking": item.price_at_booking,
                "duration_at_booking": item.duration_at_booking,
            }
            for item in appointment.appointment_services.all().order_by("id")
        ],
        "payment": (
            {
                "id": payment.id,
                "amount": payment.amount,
                "method": payment.method,
                "status": payment.status,
                "paid_at": payment.paid_at,
            }
            if payment is not None
            else None
        ),
    }


def _assert_salon_staff_or_owner(actor: User, appointment: Appointment) -> None:
    """Allow the salon's OWNER or an active STAFF member of `appointment.salon` (403 otherwise)."""
    if actor.role == User.Role.OWNER and appointment.salon.owner_id == actor.id:
        return
    if actor.role in (User.Role.STAFF, User.Role.OWNER):
        is_salon_staff = StaffProfile.objects.filter(
            user=actor,
            salon_id=appointment.salon_id,
            is_active=True,
            user__is_active=True,
        ).exists()
        if is_salon_staff:
            return
    raise ForbiddenActionError(
        "You do not have permission to manage appointments for this salon."
    )


def get_staff_schedule(
    actor: User,
    from_date: date | None = None,
    to_date: date | None = None,
) -> QuerySet[Appointment]:
    """Return appointments assigned to `actor`'s active `StaffProfile`, filtered by Baku dates."""
    staff_profile = get_active_staff_profile_for_user(actor)
    if from_date is not None and to_date is not None and from_date > to_date:
        raise BusinessRuleError({"to": "to date must be on or after from date."})

    qs = (
        Appointment.objects.select_related("customer", "salon", "staff__user", "payment")
        .prefetch_related("appointment_services__service")
        .filter(staff=staff_profile)
    )
    if from_date is not None:
        qs = qs.filter(
            start_datetime__gte=datetime.combine(from_date, time.min, tzinfo=BAKU_TZ)
        )
    if to_date is not None:
        qs = qs.filter(
            start_datetime__lt=datetime.combine(
                to_date + timedelta(days=1), time.min, tzinfo=BAKU_TZ
            )
        )
    return qs.order_by("start_datetime", "id")


def update_appointment_status(
    actor: User,
    appointment_id: int,
    new_status: str,
) -> Appointment:
    """Transition appointment status by salon STAFF/OWNER and emit commit notification."""
    normalized_status = (new_status or "").strip().upper()
    if normalized_status not in Appointment.Status.values:
        raise BusinessRuleError(
            {"status": f"status must be one of {list(Appointment.Status.values)}."}
        )

    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update(of=("self",))
            .select_related("salon")
            .filter(pk=appointment_id)
            .first()
        )
        if appointment is None:
            raise NotFound("Appointment not found.")
        _assert_salon_staff_or_owner(actor, appointment)

        allowed_targets = ALLOWED_STATUS_TRANSITIONS.get(appointment.status, ())
        if normalized_status not in allowed_targets:
            raise BusinessRuleError(
                {
                    "status": (
                        f"Cannot transition appointment from {appointment.status} "
                        f"to {normalized_status}."
                    )
                }
            )

        appointment.status = normalized_status
        update_fields = ["status", "updated_at"]
        if normalized_status == Appointment.Status.CANCELLED:
            appointment.cancelled_at = timezone.now()
            update_fields.append("cancelled_at")
        appointment.save(update_fields=update_fields)
        appt_id = appointment.id
        notify_fn = (
            _notify_booking_cancelled
            if normalized_status == Appointment.Status.CANCELLED
            else _notify_status_changed
        )
        transaction.on_commit(lambda: notify_fn(appt_id))

    return _load_appointment_for_response(appt_id)


def settle_in_salon_payment(
    actor: User,
    appointment_id: int,
    method: str,
    payment_status: str,
) -> InSalonPayment:
    """Settle Pay-at-Salon payment (`UNPAID -> PAID`) for CONFIRMED/IN_PROGRESS/COMPLETED."""
    normalized_method = (method or "").strip().upper()
    if normalized_method not in InSalonPayment.Method.values:
        raise BusinessRuleError(
            {"method": f"method must be one of {list(InSalonPayment.Method.values)}."}
        )
    normalized_status = (payment_status or "").strip().upper()
    if normalized_status != InSalonPayment.Status.PAID:
        raise BusinessRuleError({"status": "Payment status must be PAID."})

    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update(of=("self",))
            .select_related("salon")
            .filter(pk=appointment_id)
            .first()
        )
        if appointment is None:
            raise NotFound("Appointment not found.")
        _assert_salon_staff_or_owner(actor, appointment)

        if appointment.status not in PAYMENT_SETTLEMENT_ALLOWED_STATUSES:
            raise BusinessRuleError(
                {
                    "status": (
                        f"Cannot settle payment for appointment with status {appointment.status}."
                    )
                }
            )

        payment = (
            InSalonPayment.objects.select_for_update(of=("self",))
            .filter(appointment=appointment)
            .first()
        )
        if payment is None:
            payment = InSalonPayment(
                appointment=appointment,
                amount=appointment.estimated_total_price,
            )
        elif payment.status == InSalonPayment.Status.PAID:
            raise BusinessRuleError({"status": "Payment has already been marked as PAID."})

        payment.method = normalized_method
        payment.status = InSalonPayment.Status.PAID
        payment.paid_at = timezone.now()
        payment.save()
        return payment
