import logging
import os
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import requests
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone
from rest_framework.exceptions import NotFound

from accounts.models import DeviceToken, User
from bookings.models import Appointment
from config.exceptions import BusinessRuleError, ForbiddenActionError
from notifications.models import Notification
from salons.models import Salon

logger = logging.getLogger(__name__)

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
EXPO_TIMEOUT_SECONDS = 5
BAKU_TZ = ZoneInfo("Asia/Baku")


def dispatch_expo_push(
    tokens: Sequence[str],
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> bool:
    """Send Expo Push notifications; logs warning and returns False on network/HTTP errors."""
    cleaned_tokens = list(
        dict.fromkeys(tok.strip() for tok in tokens if isinstance(tok, str) and tok.strip())
    )
    if not cleaned_tokens:
        return False

    payload = [
        {
            "to": token,
            "title": title,
            "body": body,
            "data": data or {},
            "sound": "default",
        }
        for token in cleaned_tokens
    ]
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    expo_access_token = os.getenv("EXPO_ACCESS_TOKEN", "").strip()
    if expo_access_token:
        headers["Authorization"] = f"Bearer {expo_access_token}"

    try:
        response = requests.post(
            EXPO_PUSH_URL,
            json=payload,
            headers=headers,
            timeout=EXPO_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return True
    except requests.RequestException as exc:
        logger.warning("Expo Push dispatch failed: %s", exc)
        return False


def _format_baku_start(appointment: Appointment) -> str:
    return appointment.start_datetime.astimezone(BAKU_TZ).strftime("%Y-%m-%d %H:%M")


def _build_event_messages(
    appointment: Appointment,
    event_type: str,
) -> list[tuple[User, str, str]]:
    start_str = _format_baku_start(appointment)
    salon_name = appointment.salon.name
    code = appointment.confirmation_code
    customer = appointment.customer
    staff_user = appointment.staff.user if appointment.staff is not None else None

    messages: list[tuple[User, str, str]] = []
    if event_type == Notification.Type.BOOKING_CONFIRMED:
        if customer.is_active:
            messages.append(
                (
                    customer,
                    f"Booking Confirmed: {salon_name}"[:150],
                    f"Your appointment {code} at {salon_name} is confirmed for {start_str}.",
                )
            )
        if staff_user is not None and staff_user.is_active and staff_user.id != customer.id:
            messages.append(
                (
                    staff_user,
                    f"New Booking: {code}"[:150],
                    f"{customer.full_name} booked an appointment for {start_str}.",
                )
            )
    elif event_type == Notification.Type.CANCELLED:
        if customer.is_active:
            messages.append(
                (
                    customer,
                    f"Booking Cancelled: {code}"[:150],
                    f"Your appointment {code} at {salon_name} has been cancelled.",
                )
            )
        if staff_user is not None and staff_user.is_active and staff_user.id != customer.id:
            messages.append(
                (
                    staff_user,
                    f"Booking Cancelled: {code}"[:150],
                    f"Appointment {code} with {customer.full_name} ({start_str}) was cancelled.",
                )
            )
    elif event_type == Notification.Type.STATUS_CHANGED:
        if customer.is_active:
            messages.append(
                (
                    customer,
                    f"Appointment Updated: {code}"[:150],
                    f"Your appointment at {salon_name} ({start_str}) is now {appointment.status}.",
                )
            )
    elif event_type == Notification.Type.REMINDER:
        if customer.is_active:
            messages.append(
                (
                    customer,
                    f"Upcoming Appointment: {salon_name}"[:150],
                    f"Reminder: your appointment {code} starts at {start_str}.",
                )
            )
        if (
            appointment.staff is not None
            and appointment.staff.is_active
            and staff_user is not None
            and staff_user.is_active
            and staff_user.id != customer.id
        ):
            messages.append(
                (
                    staff_user,
                    f"Upcoming Client: {customer.full_name}"[:150],
                    f"Reminder: appointment {code} starts at {start_str}.",
                )
            )
    else:
        raise BusinessRuleError({"type": f"Unsupported notification type '{event_type}'."})
    return messages


def notify_appointment_event(appointment_id: int, event_type: str) -> list[Notification]:
    """Persist Notification rows and dispatch Expo Push payloads for an appointment event."""
    appointment = (
        Appointment.objects.select_related("customer", "salon", "staff__user")
        .filter(pk=appointment_id)
        .first()
    )
    if appointment is None:
        logger.warning(
            "Skipping %s notification: appointment %s not found.",
            event_type,
            appointment_id,
        )
        return []

    messages = _build_event_messages(appointment, event_type)
    if not messages:
        return []

    user_ids = [user.id for user, _, _ in messages]
    tokens_by_user: dict[int, list[str]] = {uid: [] for uid in user_ids}
    for dt in DeviceToken.objects.filter(user_id__in=user_ids).order_by("id"):
        tokens_by_user[dt.user_id].append(dt.expo_push_token)

    created = Notification.objects.bulk_create(
        [
            Notification(
                user=user,
                appointment=appointment,
                type=event_type,
                title=title,
                body=body,
            )
            for user, title, body in messages
        ]
    )

    payload_data = {
        "appointment_id": appointment.id,
        "type": event_type,
        "confirmation_code": appointment.confirmation_code,
    }
    for notif in created:
        dispatch_expo_push(
            tokens_by_user.get(notif.user_id, []),
            notif.title,
            notif.body,
            data=payload_data,
        )
    return created


def send_due_reminders(now: datetime | None = None) -> int:
    """Send deduplicated 2-hour REMINDER notifications for upcoming CONFIRMED appointments."""
    now_utc = now if now is not None else timezone.now()
    if timezone.is_naive(now_utc):
        now_utc = now_utc.replace(tzinfo=BAKU_TZ)
    window_end = now_utc + timedelta(hours=2)

    due_appointments = list(
        Appointment.objects.select_related("customer", "salon", "salon__owner", "staff__user")
        .filter(
            status=Appointment.Status.CONFIRMED,
            salon__status=Salon.Status.APPROVED,
            salon__owner__is_active=True,
            customer__is_active=True,
            start_datetime__gt=now_utc,
            start_datetime__lte=window_end,
        )
        .order_by("start_datetime", "id")
    )
    if not due_appointments:
        return 0

    pending_pushes: list[tuple[int, str, str, dict[str, Any]]] = []
    recipient_user_ids: set[int] = set()

    with transaction.atomic():
        for appt in due_appointments:
            for recipient, title, body in _build_event_messages(appt, Notification.Type.REMINDER):
                if Notification.objects.filter(
                    appointment_id=appt.id,
                    user_id=recipient.id,
                    type=Notification.Type.REMINDER,
                ).exists():
                    continue
                try:
                    with transaction.atomic():
                        Notification.objects.create(
                            user=recipient,
                            appointment=appt,
                            type=Notification.Type.REMINDER,
                            title=title,
                            body=body,
                        )
                except IntegrityError:
                    continue

                recipient_user_ids.add(recipient.id)
                pending_pushes.append(
                    (
                        recipient.id,
                        title,
                        body,
                        {
                            "appointment_id": appt.id,
                            "type": Notification.Type.REMINDER,
                            "confirmation_code": appt.confirmation_code,
                        },
                    )
                )

    if not pending_pushes:
        return 0

    tokens_by_user: dict[int, list[str]] = {uid: [] for uid in recipient_user_ids}
    for dt in DeviceToken.objects.filter(user_id__in=recipient_user_ids).order_by("id"):
        tokens_by_user[dt.user_id].append(dt.expo_push_token)

    for user_id, title, body, data in pending_pushes:
        dispatch_expo_push(tokens_by_user.get(user_id, []), title, body, data=data)

    return len(pending_pushes)


def list_user_notifications(
    user: User,
    is_read_raw: str | None = None,
) -> QuerySet[Notification]:
    """List notifications scoped to `user`, optionally filtered by `is_read`."""
    qs = Notification.objects.filter(user=user)
    if is_read_raw is not None and is_read_raw.strip() != "":
        lowered = is_read_raw.strip().lower()
        if lowered in ("true", "1", "yes"):
            qs = qs.filter(is_read=True)
        elif lowered in ("false", "0", "no"):
            qs = qs.filter(is_read=False)
        else:
            raise BusinessRuleError({"is_read": "is_read must be 'true' or 'false'."})
    return qs.order_by("-sent_at", "-id")


def mark_notification_read(user: User, notification_id: int) -> Notification:
    """Mark a single notification as read after checking existence (404) and ownership (403)."""
    notification = Notification.objects.filter(pk=notification_id).first()
    if notification is None:
        raise NotFound("Notification not found.")
    if notification.user_id != user.id:
        raise ForbiddenActionError("You do not have permission to update this notification.")
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])
    return notification


def mark_all_notifications_read(user: User) -> int:
    """Mark all unread notifications belonging to `user` as read and return updated count."""
    return Notification.objects.filter(user=user, is_read=False).update(is_read=True)
