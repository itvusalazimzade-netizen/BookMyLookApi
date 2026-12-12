import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
import requests
from django.apps import apps
from django.contrib import admin
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework import status

from accounts.models import DeviceToken, User
from bookings.models import Appointment, AppointmentService, InSalonPayment
from bookings.services import (
    cancel_appointment,
    create_appointment,
    reschedule_appointment,
    update_appointment_status,
)
from config.exceptions import BusinessRuleError, ConflictError
from moderation.models import AuditLog
from moderation.services import moderate_user, review_salon
from notifications.models import Notification
from notifications.scheduler import start_scheduler, stop_scheduler
from notifications.services import (
    dispatch_expo_push,
    notify_appointment_event,
    send_due_reminders,
)
from reviews.models import Review, ReviewPhoto
from reviews.services import create_review
from salons.models import (
    Salon,
    SalonOperatingHour,
    Service,
    ServiceCategory,
    StaffProfile,
    StaffService,
    StaffShift,
)
from salons.serializers import SalonDetailSerializer

BAKU_TZ = ZoneInfo("Asia/Baku")
LOCAL_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}


def _make_user(
    *,
    email: str,
    phone: str,
    full_name: str = "Test User",
    role: str = User.Role.CUSTOMER,
    is_active: bool = True,
) -> User:
    return User.objects.create_user(
        email=email,
        full_name=full_name,
        phone=phone,
        password="Password123!",
        role=role,
        is_active=is_active,
    )


def _make_salon(
    *,
    owner: User,
    name: str = "Baku Luxe Salon",
    tax_id: str = "TAX-RNM-1",
    salon_status: str = Salon.Status.APPROVED,
) -> Salon:
    return Salon.objects.create(
        owner=owner,
        name=name,
        description="Moderation and review test salon",
        gender_type=Salon.GenderType.UNISEX,
        address="Nizami St 88",
        city="Baku",
        latitude=Decimal("40.371200"),
        longitude=Decimal("49.836400"),
        phone="+994124001122",
        email=f"{tax_id.lower()}@bookmylook.az",
        tax_id=tax_id,
        status=salon_status,
    )


def _baku_dt(target_date: date, hour: int, minute: int = 0) -> datetime:
    return datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        hour,
        minute,
        tzinfo=BAKU_TZ,
    )


def _setup_fixture(prefix: str = "rnm"):
    seed = sum(ord(ch) for ch in prefix) % 700 + 200
    owner = _make_user(
        email=f"{prefix}-own@bookmylook.az",
        phone=f"+99450{seed}0001",
        full_name="Salon Owner",
        role=User.Role.OWNER,
    )
    customer = _make_user(
        email=f"{prefix}-cust@bookmylook.az",
        phone=f"+99450{seed}0002",
        full_name="Customer One",
        role=User.Role.CUSTOMER,
    )
    other_customer = _make_user(
        email=f"{prefix}-cust2@bookmylook.az",
        phone=f"+99450{seed}0003",
        full_name="Customer Two",
        role=User.Role.CUSTOMER,
    )
    staff_u1 = _make_user(
        email=f"{prefix}-stf1@bookmylook.az",
        phone=f"+99450{seed}0004",
        full_name="Stylist A",
        role=User.Role.STAFF,
    )
    staff_u2 = _make_user(
        email=f"{prefix}-stf2@bookmylook.az",
        phone=f"+99450{seed}0005",
        full_name="Stylist B",
        role=User.Role.STAFF,
    )
    admin_u = _make_user(
        email=f"{prefix}-adm@bookmylook.az",
        phone=f"+99450{seed}0006",
        full_name="Admin Moderator",
        role=User.Role.ADMIN,
    )

    salon = _make_salon(owner=owner, name="Atelier Baku", tax_id=f"TAX-{prefix.upper()}-1")
    for dow in range(7):
        SalonOperatingHour.objects.create(
            salon=salon,
            day_of_week=dow,
            open_time=time(9, 0),
            close_time=time(21, 0),
            is_closed=False,
        )

    cat = ServiceCategory.objects.create(name=f"Styling-{prefix}", is_active=True)
    svc = Service.objects.create(
        salon=salon,
        category=cat,
        name="Signature Cut",
        price=Decimal("30.00"),
        duration_minutes=30,
        is_active=True,
    )
    staff1 = StaffProfile.objects.create(
        user=staff_u1, salon=salon, specialization="Master Barber", is_active=True
    )
    staff2 = StaffProfile.objects.create(
        user=staff_u2, salon=salon, specialization="Colorist", is_active=True
    )
    StaffService.objects.create(staff=staff1, service=svc)
    StaffService.objects.create(staff=staff2, service=svc)
    for dow in range(7):
        StaffShift.objects.create(
            staff=staff1, day_of_week=dow, start_time=time(9, 0), end_time=time(21, 0)
        )
        StaffShift.objects.create(
            staff=staff2, day_of_week=dow, start_time=time(9, 0), end_time=time(21, 0)
        )

    return {
        "owner": owner,
        "customer": customer,
        "other_customer": other_customer,
        "staff_u1": staff_u1,
        "staff_u2": staff_u2,
        "admin": admin_u,
        "salon": salon,
        "category": cat,
        "service": svc,
        "staff1": staff1,
        "staff2": staff2,
    }


def _create_appt_direct(
    *,
    customer: User,
    salon: Salon,
    staff: StaffProfile | None,
    service: Service,
    code: str,
    start_dt: datetime,
    appt_status: str,
) -> Appointment:
    appt = Appointment.objects.create(
        customer=customer,
        salon=salon,
        staff=staff,
        confirmation_code=code,
        start_datetime=start_dt,
        end_datetime=start_dt + timedelta(minutes=service.duration_minutes),
        status=appt_status,
        any_staff_requested=(staff is None),
        total_duration_minutes=service.duration_minutes,
        estimated_total_price=service.price,
    )
    AppointmentService.objects.create(
        appointment=appt,
        service=service,
        price_at_booking=service.price,
        duration_at_booking=service.duration_minutes,
    )
    InSalonPayment.objects.create(
        appointment=appt,
        amount=service.price,
        method=InSalonPayment.Method.CASH,
        status=InSalonPayment.Status.UNPAID,
    )
    return appt


@pytest.mark.django_db
def test_all_20_models_tables_and_admin_registered_and_render_200(client):
    expected_tables = {
        "accounts.User": "users",
        "accounts.DeviceToken": "device_tokens",
        "salons.ServiceCategory": "service_categories",
        "salons.Salon": "salons",
        "salons.SalonOperatingHour": "salon_operating_hours",
        "salons.SalonPhoto": "salon_photos",
        "salons.Service": "services",
        "salons.StaffProfile": "staff_profiles",
        "salons.StaffService": "staff_services",
        "salons.StaffPortfolioPhoto": "staff_portfolio_photos",
        "salons.StaffShift": "staff_shifts",
        "salons.StaffTimeOff": "staff_time_off",
        "salons.Favorite": "favorites",
        "bookings.Appointment": "appointments",
        "bookings.AppointmentService": "appointment_services",
        "bookings.InSalonPayment": "in_salon_payments",
        "reviews.Review": "reviews",
        "reviews.ReviewPhoto": "review_photos",
        "notifications.Notification": "notifications",
        "moderation.AuditLog": "audit_logs",
    }
    assert len(expected_tables) == 20
    for model_label, db_table in expected_tables.items():
        model_cls = apps.get_model(model_label)
        assert model_cls._meta.db_table == db_table
        assert model_cls in admin.site._registry, f"{model_label} missing from admin"

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'audit_logs' AND column_name = 'details'"
        )
        col = cursor.fetchone()
        assert col is not None and col[0].lower() == "jsonb"

    admin_user = _make_user(
        email="adm-smoke@bookmylook.az",
        phone="+994509990001",
        full_name="Smoke Admin",
        role=User.Role.ADMIN,
    )
    client.force_login(admin_user)
    for model_label in expected_tables:
        app_label, model_name = model_label.lower().split(".")
        resp = client.get(f"/admin/{app_label}/{model_name}/")
        assert resp.status_code == status.HTTP_200_OK, f"/admin/{app_label}/{model_name}/"


@pytest.mark.django_db
def test_reviews_rules_multipart_upload_atomic_ratings_and_public_endpoints(
    api_client, auth_client, tmp_path, settings
):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_fixture("rev")
    past_day = timezone.now().astimezone(BAKU_TZ).date() - timedelta(days=2)
    future_day = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=2)

    appt_confirmed = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REV001",
        start_dt=_baku_dt(future_day, 10, 0),
        appt_status=Appointment.Status.CONFIRMED,
    )
    appt_completed_1 = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REV002",
        start_dt=_baku_dt(past_day, 11, 0),
        appt_status=Appointment.Status.COMPLETED,
    )
    appt_completed_2 = _create_appt_direct(
        customer=fx["other_customer"],
        salon=fx["salon"],
        staff=fx["staff2"],
        service=fx["service"],
        code="BML-REV003",
        start_dt=_baku_dt(past_day, 13, 0),
        appt_status=Appointment.Status.COMPLETED,
    )
    appt_no_staff = _create_appt_direct(
        customer=fx["other_customer"],
        salon=fx["salon"],
        staff=None,
        service=fx["service"],
        code="BML-REV004",
        start_dt=_baku_dt(past_day, 15, 0),
        appt_status=Appointment.Status.COMPLETED,
    )

    cust_client = auth_client(fx["customer"])
    other_client = auth_client(fx["other_customer"])

    # Auth & RBAC
    assert (
        api_client.post(
            "/api/reviews/", {"appointment_id": appt_completed_1.id, "rating": 5}, format="json"
        ).status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert (
        auth_client(fx["staff_u1"])
        .post("/api/reviews/", {"appointment_id": appt_completed_1.id, "rating": 5}, format="json")
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        other_client.post(
            "/api/reviews/", {"appointment_id": appt_completed_1.id, "rating": 5}, format="json"
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )

    # Non-COMPLETED rejected with 400; bad rating rejected with 400
    assert (
        cust_client.post(
            "/api/reviews/", {"appointment_id": appt_confirmed.id, "rating": 5}, format="json"
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        cust_client.post(
            "/api/reviews/", {"appointment_id": appt_completed_1.id, "rating": 6}, format="json"
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Disallowed photo extension fails validation without creating review
    bad_file = SimpleUploadedFile("virus.exe", b"MZ", content_type="application/octet-stream")
    assert (
        cust_client.post(
            "/api/reviews/",
            {
                "appointment_id": appt_completed_1.id,
                "rating": 5,
                "comment": "Bad file",
                "review_photos": [bad_file],
            },
            format="multipart",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert Review.objects.filter(appointment=appt_completed_1).exists() is False

    # Valid COMPLETED review with multiple multipart review_photos -> 201
    img1 = SimpleUploadedFile("cut1.jpg", b"\xff\xd8\xff\xe0jpeg1", content_type="image/jpeg")
    img2 = SimpleUploadedFile("cut2.png", b"\x89PNG\r\n\x1a\npng2", content_type="image/png")
    r1 = cust_client.post(
        "/api/reviews/",
        {
            "appointment_id": appt_completed_1.id,
            "rating": 5,
            "comment": "Sharpest fade in Baku!",
            "review_photos": [img1, img2],
        },
        format="multipart",
    )
    assert r1.status_code == status.HTTP_201_CREATED
    assert r1.data["rating"] == 5
    assert len(r1.data["photos"]) == 2
    assert all(p["image_url"].startswith("/media/reviews/") for p in r1.data["photos"])

    fx["salon"].refresh_from_db()
    fx["staff1"].refresh_from_db()
    assert fx["salon"].avg_rating == Decimal("5.00")
    assert fx["staff1"].avg_rating == Decimal("5.00")

    # Duplicate review for same appointment -> 409 Conflict (via API and DB unique constraint)
    dup_resp = cust_client.post(
        "/api/reviews/",
        {"appointment_id": appt_completed_1.id, "rating": 4, "comment": "Again"},
        format="json",
    )
    assert dup_resp.status_code == status.HTTP_409_CONFLICT
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Review.objects.create(
                appointment=appt_completed_1,
                customer=fx["customer"],
                salon=fx["salon"],
                staff=fx["staff1"],
                rating=4,
            )

    # Second review (rating 4 on staff2) -> salon avg becomes (5+4)/2 = 4.50, staff2 becomes 4.00
    r2 = other_client.post(
        "/api/reviews/",
        {
            "appointment_id": appt_completed_2.id,
            "rating": 4,
            "comment": "Great styling",
            "photo_urls": ["https://cdn.example.com/review-2.jpg"],
        },
        format="json",
    )
    assert r2.status_code == status.HTTP_201_CREATED
    assert r2.data["photos"][0]["image_url"] == "https://cdn.example.com/review-2.jpg"

    # Third review via service directly (no staff, rating 4) -> salon avg = (5+4+4)/3 = 4.33
    r3_obj = create_review(
        fx["other_customer"], appt_no_staff.id, 4, "Quick service", []
    )
    assert r3_obj.staff_id is None
    assert ReviewPhoto.objects.filter(review_id=r1.data["id"]).count() == 2

    fx["salon"].refresh_from_db()
    fx["staff1"].refresh_from_db()
    fx["staff2"].refresh_from_db()
    assert fx["salon"].avg_rating == Decimal("4.33")
    assert fx["staff1"].avg_rating == Decimal("5.00")
    assert fx["staff2"].avg_rating == Decimal("4.00")

    # GET /api/salons/{id}/reviews/ returns paginated reviews with photos
    list_resp = api_client.get(f"/api/salons/{fx['salon'].id}/reviews/")
    assert list_resp.status_code == status.HTTP_200_OK
    assert list_resp.data["count"] == 3
    rev_by_id = {item["id"]: item for item in list_resp.data["results"]}
    assert len(rev_by_id[r1.data["id"]]["photos"]) == 2

    # GET /api/salons/{id}/ includes recent reviews WITH photos AND hides suspended staff
    fx["staff_u2"].is_active = False
    fx["staff_u2"].save(update_fields=["is_active"])
    detail_resp = api_client.get(f"/api/salons/{fx['salon'].id}/")
    assert detail_resp.status_code == status.HTTP_200_OK
    assert detail_resp.data["review_count"] == 3
    assert len(detail_resp.data["reviews"]) == 3
    detail_rev_by_id = {item["id"]: item for item in detail_resp.data["reviews"]}
    assert len(detail_rev_by_id[r1.data["id"]]["photos"]) == 2
    assert [sp["id"] for sp in detail_resp.data["staff_profiles"]] == [fx["staff1"].id]

    # Non-approved salon -> 404 on /reviews/
    pending_salon = _make_salon(
        owner=fx["owner"], name="Hidden Salon", tax_id="TAX-REV-HID", salon_status="PENDING"
    )
    assert api_client.get(f"/api/salons/{pending_salon.id}/reviews/").status_code == (
        status.HTTP_404_NOT_FOUND
    )


@pytest.mark.django_db
def test_notifications_booking_hooks_expo_push_error_resilience_and_endpoints(
    api_client, auth_client, django_capture_on_commit_callbacks, caplog
):
    fx = _setup_fixture("ntf")
    DeviceToken.objects.create(
        user=fx["customer"],
        expo_push_token="ExponentPushToken[cust-1]",
        platform=DeviceToken.Platform.IOS,
    )
    DeviceToken.objects.create(
        user=fx["staff_u1"],
        expo_push_token="ExponentPushToken[staff-1]",
        platform=DeviceToken.Platform.ANDROID,
    )

    future_day = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=3)
    slot_start = _baku_dt(future_day, 10, 0)

    # 1. Booking creation -> BOOKING_CONFIRMED notifications + Expo push for customer AND staff
    with (
        patch("notifications.services.requests.post") as mock_post,
        django_capture_on_commit_callbacks(execute=True),
    ):
        mock_post.return_value.status_code = 200
        mock_post.return_value.raise_for_status.return_value = None
        appt = create_appointment(
            customer=fx["customer"],
            salon_id=fx["salon"].id,
            service_ids=[fx["service"].id],
            start_datetime=slot_start,
            staff_id=fx["staff1"].id,
        )

    assert Notification.objects.filter(
        appointment=appt, user=fx["customer"], type=Notification.Type.BOOKING_CONFIRMED
    ).exists()
    assert Notification.objects.filter(
        appointment=appt, user=fx["staff_u1"], type=Notification.Type.BOOKING_CONFIRMED
    ).exists()
    assert mock_post.call_count == 2
    sent_tokens = set()
    for call in mock_post.call_args_list:
        payload = call.kwargs["json"]
        items = payload if isinstance(payload, list) else [payload]
        for msg in items:
            sent_tokens.add(msg["to"])
    assert sent_tokens == {"ExponentPushToken[cust-1]", "ExponentPushToken[staff-1]"}

    # 2. Status change & reschedule -> STATUS_CHANGED to customer; push timeout NEVER fails booking!
    with (
        patch(
            "notifications.services.requests.post",
            side_effect=requests.Timeout("Expo Push timed out"),
        ) as mock_timeout,
        django_capture_on_commit_callbacks(execute=True),
        caplog.at_level("WARNING"),
    ):
        rescheduled = reschedule_appointment(
            customer=fx["customer"],
            appointment_id=appt.id,
            new_start_datetime=_baku_dt(future_day, 12, 0),
        )
        assert rescheduled.start_datetime == _baku_dt(future_day, 12, 0)
        updated = update_appointment_status(
            fx["staff_u1"], appt.id, Appointment.Status.IN_PROGRESS
        )
        assert updated.status == Appointment.Status.IN_PROGRESS

    assert mock_timeout.call_count == 2
    assert (
        Notification.objects.filter(
            appointment=appt, user=fx["customer"], type=Notification.Type.STATUS_CHANGED
        ).count()
        == 2
    )
    assert any("expo push" in rec.message.lower() for rec in caplog.records)

    # 3. Cancellation -> CANCELLED notifications to customer & staff (resilient to HTTP 500)
    appt2 = Appointment.objects.create(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        confirmation_code="BML-NTF-CAN",
        start_datetime=_baku_dt(future_day, 15, 0),
        end_datetime=_baku_dt(future_day, 15, 30),
        status=Appointment.Status.CONFIRMED,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    with (
        patch("notifications.services.requests.post") as mock_err_post,
        django_capture_on_commit_callbacks(execute=True),
        caplog.at_level("WARNING"),
    ):
        mock_err_post.return_value.raise_for_status.side_effect = requests.HTTPError(
            "502 Bad Gateway"
        )
        cancel_appointment(fx["customer"], appt2.id, "Change of plans")

    assert Notification.objects.filter(
        appointment=appt2, user=fx["customer"], type=Notification.Type.CANCELLED
    ).exists()
    assert Notification.objects.filter(
        appointment=appt2, user=fx["staff_u1"], type=Notification.Type.CANCELLED
    ).exists()

    # Empty tokens skips HTTP POST
    with patch("notifications.services.requests.post") as mock_skip:
        assert dispatch_expo_push([], "Title", "Body") is False
        mock_skip.assert_not_called()

    # 4. Notifications REST API endpoints (scoped per user, read, read-all)
    assert api_client.get("/api/notifications/").status_code == status.HTTP_401_UNAUTHORIZED
    cust_client = auth_client(fx["customer"])
    other_client = auth_client(fx["other_customer"])

    list_resp = cust_client.get("/api/notifications/")
    assert list_resp.status_code == status.HTTP_200_OK
    assert list_resp.data["count"] == 4
    first_id = list_resp.data["results"][0]["id"]
    assert all(n["is_read"] is False for n in list_resp.data["results"])

    # Other user cannot mark customer's notification read -> 403; missing -> 404
    assert (
        other_client.patch(f"/api/notifications/{first_id}/read/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        cust_client.patch("/api/notifications/999999/read/").status_code
        == status.HTTP_404_NOT_FOUND
    )

    read_one = cust_client.patch(f"/api/notifications/{first_id}/read/")
    assert read_one.status_code == status.HTTP_200_OK
    assert read_one.data["is_read"] is True

    read_all = cust_client.post("/api/notifications/read-all/")
    assert read_all.status_code == status.HTTP_200_OK
    assert read_all.data["updated_count"] == 3
    assert Notification.objects.filter(user=fx["customer"], is_read=False).count() == 0
    # Staff notifications remain unread
    assert Notification.objects.filter(user=fx["staff_u1"], is_read=False).count() == 2


@pytest.mark.django_db
def test_send_due_reminders_window_dedup_and_scheduler_safety():
    fx = _setup_fixture("rem")
    DeviceToken.objects.create(
        user=fx["customer"],
        expo_push_token="ExponentPushToken[rem-cust]",
        platform=DeviceToken.Platform.IOS,
    )
    DeviceToken.objects.create(
        user=fx["staff_u1"],
        expo_push_token="ExponentPushToken[rem-staff]",
        platform=DeviceToken.Platform.ANDROID,
    )

    now = timezone.now()
    # Due: CONFIRMED inside (now, now + 2h]
    appt_due = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REM-DUE",
        start_dt=now + timedelta(minutes=90),
        appt_status=Appointment.Status.CONFIRMED,
    )
    # Exactly at +2h boundary -> due (inclusive <=)
    appt_edge = _create_appt_direct(
        customer=fx["other_customer"],
        salon=fx["salon"],
        staff=None,
        service=fx["service"],
        code="BML-REM-EDG",
        start_dt=now + timedelta(hours=2),
        appt_status=Appointment.Status.CONFIRMED,
    )
    # Excluded: too far (> 2h), past (<= now), PENDING, CANCELLED, unapproved salon
    _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REM-FAR",
        start_dt=now + timedelta(hours=2, minutes=15),
        appt_status=Appointment.Status.CONFIRMED,
    )
    _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REM-PST",
        start_dt=now - timedelta(minutes=10),
        appt_status=Appointment.Status.CONFIRMED,
    )
    _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REM-PND",
        start_dt=now + timedelta(minutes=45),
        appt_status=Appointment.Status.PENDING,
    )
    _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-REM-CAN",
        start_dt=now + timedelta(minutes=45),
        appt_status=Appointment.Status.CANCELLED,
    )
    pending_salon = _make_salon(
        owner=fx["owner"], name="Unapproved", tax_id="TAX-REM-PEN", salon_status="PENDING"
    )
    _create_appt_direct(
        customer=fx["customer"],
        salon=pending_salon,
        staff=None,
        service=fx["service"],
        code="BML-REM-SAL",
        start_dt=now + timedelta(minutes=30),
        appt_status=Appointment.Status.CONFIRMED,
    )

    with patch("notifications.services.requests.post") as mock_post:
        mock_post.return_value.raise_for_status.return_value = None
        sent_first = send_due_reminders(now=now)
        # appt_due (customer + staff = 2) + appt_edge (customer only = 1) = 3
        assert sent_first == 3
        assert mock_post.call_count == 2  # appt_edge has no device token -> skipped POST

        # Idempotent / deduplicated on second run & via management command
        sent_second = send_due_reminders(now=now)
        assert sent_second == 0
        call_command("send_due_reminders")
        assert mock_post.call_count == 2

    assert Notification.objects.filter(
        appointment=appt_due, type=Notification.Type.REMINDER
    ).count() == 2
    assert Notification.objects.filter(
        appointment=appt_edge, type=Notification.Type.REMINDER
    ).count() == 1
    assert Notification.objects.filter(type=Notification.Type.REMINDER).count() == 3

    # Scheduler is disabled by default and safely gated
    assert start_scheduler() is None
    stop_scheduler()


@pytest.mark.django_db
def test_admin_moderation_audit_logs_categories_and_suspension_effects(api_client, auth_client):
    fx = _setup_fixture("mod")
    pending_salon = _make_salon(
        owner=fx["owner"],
        name="Pending Beauty",
        tax_id="TAX-MOD-PEN",
        salon_status=Salon.Status.PENDING,
    )
    future_day = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=4)

    # Non-admin users receive 403 across all /api/admin/... endpoints (401 unauthenticated)
    assert api_client.get("/api/admin/salons/").status_code == status.HTTP_401_UNAUTHORIZED
    for non_admin in (fx["customer"], fx["staff_u1"], fx["owner"]):
        c = auth_client(non_admin)
        assert c.get("/api/admin/salons/").status_code == status.HTTP_403_FORBIDDEN
        assert (
            c.patch(
                f"/api/admin/salons/{pending_salon.id}/review/",
                {"status": "APPROVED"},
                format="json",
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert c.get("/api/admin/users/").status_code == status.HTTP_403_FORBIDDEN
        assert (
            c.patch(
                f"/api/admin/users/{fx['customer'].id}/moderate/",
                {"is_active": False},
                format="json",
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert c.get("/api/admin/audit-logs/").status_code == status.HTTP_403_FORBIDDEN
        assert c.get("/api/admin/categories/").status_code == status.HTTP_403_FORBIDDEN
        assert (
            c.post("/api/admin/categories/", {"name": "Nope"}, format="json").status_code
            == status.HTTP_403_FORBIDDEN
        )

    admin_client = auth_client(fx["admin"])

    # Filter PENDING salons
    pending_list = admin_client.get("/api/admin/salons/?status=PENDING")
    assert pending_list.status_code == status.HTTP_200_OK
    assert [s["id"] for s in pending_list.data["results"]] == [pending_salon.id]

    # Approve pending salon -> sets reviewed_by, reviewed_at, admin_note, and creates AuditLog
    approve_resp = admin_client.patch(
        f"/api/admin/salons/{pending_salon.id}/review/",
        {"status": "APPROVED", "admin_note": "Documents verified"},
        format="json",
    )
    assert approve_resp.status_code == status.HTTP_200_OK
    pending_salon.refresh_from_db()
    assert pending_salon.status == Salon.Status.APPROVED
    assert pending_salon.reviewed_by_id == fx["admin"].id
    assert pending_salon.reviewed_at is not None
    assert pending_salon.admin_note == "Documents verified"

    salon_log = AuditLog.objects.filter(target_type="SALON", target_id=pending_salon.id).first()
    assert salon_log is not None
    assert salon_log.actor_id == fx["admin"].id
    assert salon_log.details["new_status"] == "APPROVED"

    # Suspend main salon -> disappears from public discovery and blocks new bookings
    suspend_salon_resp = admin_client.patch(
        f"/api/admin/salons/{fx['salon'].id}/review/",
        {"status": "SUSPENDED", "admin_note": "Policy violation"},
        format="json",
    )
    assert suspend_salon_resp.status_code == status.HTTP_200_OK
    public_ids = [s["id"] for s in api_client.get("/api/salons/").data["results"]]
    assert fx["salon"].id not in public_ids
    assert (
        auth_client(fx["customer"])
        .post(
            "/api/appointments/",
            {
                "salon_id": fx["salon"].id,
                "service_ids": [fx["service"].id],
                "start_datetime": _baku_dt(future_day, 10, 0).isoformat(),
            },
            format="json",
        )
        .status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Admin users list & moderate (blocks self-suspension 400; suspended user loses JWT/login)
    users_resp = admin_client.get("/api/admin/users/")
    assert users_resp.status_code == status.HTTP_200_OK
    assert users_resp.data["count"] >= 6

    assert (
        admin_client.patch(
            f"/api/admin/users/{fx['admin'].id}/moderate/",
            {"is_active": False, "reason": "Self-lock"},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    cust_login = api_client.post(
        "/api/auth/login/",
        {"email": fx["customer"].email, "password": "Password123!"},
        format="json",
    )
    assert cust_login.status_code == status.HTTP_200_OK
    cust_access = cust_login.data["access"]

    mod_resp = admin_client.patch(
        f"/api/admin/users/{fx['customer'].id}/moderate/",
        {"is_active": False, "reason": "No-show abuse"},
        format="json",
    )
    assert mod_resp.status_code == status.HTTP_200_OK
    assert mod_resp.data["is_active"] is False

    # Suspended user's existing JWT and fresh login are immediately rejected with 401
    assert (
        api_client.get(
            "/api/auth/me/", HTTP_AUTHORIZATION=f"Bearer {cust_access}"
        ).status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert (
        api_client.post(
            "/api/auth/login/",
            {"email": fx["customer"].email, "password": "Password123!"},
            format="json",
        ).status_code
        == status.HTTP_401_UNAUTHORIZED
    )

    # Reactivate user via service contract
    reactivated = moderate_user(fx["admin"], fx["customer"].id, True, "Appeal accepted")
    assert reactivated.is_active is True

    # Audit logs listing
    logs_resp = admin_client.get("/api/admin/audit-logs/")
    assert logs_resp.status_code == status.HTTP_200_OK
    assert logs_resp.data["count"] >= 4

    # Admin category CRUD (including inactive category visibility & duplicate guard)
    cat_create = admin_client.post(
        "/api/admin/categories/",
        {"name": "Spa & Massage", "description": "Relaxation treatments", "is_active": True},
        format="json",
    )
    assert cat_create.status_code == status.HTTP_201_CREATED
    cat_id = cat_create.data["id"]

    assert (
        admin_client.post(
            "/api/admin/categories/", {"name": "spa & massage"}, format="json"
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    cat_patch = admin_client.patch(
        f"/api/admin/categories/{cat_id}/",
        {"is_active": False, "description": "Temporarily paused"},
        format="json",
    )
    assert cat_patch.status_code == status.HTTP_200_OK
    assert cat_patch.data["is_active"] is False

    # Admin sees inactive categories; public /api/categories/ hides them
    admin_cat_ids = {c["id"] for c in admin_client.get("/api/admin/categories/").data["results"]}
    public_cat_ids = {c["id"] for c in api_client.get("/api/categories/").data["results"]}
    assert cat_id in admin_cat_ids
    assert cat_id not in public_cat_ids

    assert admin_client.delete(f"/api/admin/categories/{cat_id}/").status_code == (
        status.HTTP_204_NO_CONTENT
    )
    assert not ServiceCategory.objects.filter(pk=cat_id).exists()

    # Delete on category referenced by Service soft-deactivates instead of 500 ProtectedError
    assert admin_client.delete(f"/api/admin/categories/{fx['category'].id}/").status_code == (
        status.HTTP_204_NO_CONTENT
    )
    fx["category"].refresh_from_db()
    assert fx["category"].is_active is False

    # Direct service invalid status guard check
    with pytest.raises(BusinessRuleError):
        review_salon(fx["admin"], pending_salon.id, "PENDING", "Invalid transition")


@pytest.mark.django_db
def test_reviews_notifications_moderation_edge_cases(
    api_client, auth_client, monkeypatch, settings
):
    fx = _setup_fixture("edg")
    past_day = timezone.now().astimezone(BAKU_TZ).date() - timedelta(days=2)
    future_day = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=2)
    appt_done = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-EDG001",
        start_dt=_baku_dt(past_day, 10, 0),
        appt_status=Appointment.Status.COMPLETED,
    )

    cust_client = auth_client(fx["customer"])
    admin_client = auth_client(fx["admin"])

    # Review 404, invalid photo_urls, oversized photo, IntegrityError race, and serializer fallback
    assert (
        cust_client.post(
            "/api/reviews/", {"appointment_id": 999999, "rating": 5}, format="json"
        ).status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert (
        cust_client.post(
            "/api/reviews/",
            {
                "appointment_id": appt_done.id,
                "rating": 5,
                "photo_urls": ["ftp://bad-scheme.example.com/p.jpg"],
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    oversized = SimpleUploadedFile(
        "huge.jpg", b"x" * (5 * 1024 * 1024 + 1), content_type="image/jpeg"
    )
    with pytest.raises(BusinessRuleError):
        create_review(fx["customer"], appt_done.id, 5, "Too big", [oversized])

    with patch("reviews.services.Review.objects.create", side_effect=IntegrityError("dup")):
        with pytest.raises(ConflictError):
            create_review(fx["customer"], appt_done.id, 5, "Race")

    rev = create_review(
        fx["customer"],
        appt_done.id,
        5,
        "Verified",
        photo_urls=["https://cdn.example.com/edg.jpg"],
    )
    raw_detail = SalonDetailSerializer(Salon.objects.get(pk=fx["salon"].id)).data
    assert raw_detail["review_count"] == 1
    assert raw_detail["reviews"][0]["id"] == rev.id
    assert raw_detail["reviews"][0]["photos"][0]["image_url"] == "https://cdn.example.com/edg.jpg"

    # Notifications edge cases: is_read filter, EXPO_ACCESS_TOKEN header, missing appt, scheduler
    Notification.objects.create(
        user=fx["customer"],
        appointment=appt_done,
        type=Notification.Type.STATUS_CHANGED,
        title="Done",
        body="Appointment completed",
        is_read=True,
    )
    Notification.objects.create(
        user=fx["customer"],
        appointment=appt_done,
        type=Notification.Type.BOOKING_CONFIRMED,
        title="Booked",
        body="Confirmed",
        is_read=False,
    )
    assert cust_client.get("/api/notifications/?is_read=true").data["count"] == 1
    assert cust_client.get("/api/notifications/?is_read=false").data["count"] == 1
    assert cust_client.get("/api/notifications/?is_read=invalid").status_code == (
        status.HTTP_400_BAD_REQUEST
    )

    monkeypatch.setenv("EXPO_ACCESS_TOKEN", "expo-secret-token")
    with patch("notifications.services.requests.post") as mock_post:
        mock_post.return_value.raise_for_status.return_value = None
        assert dispatch_expo_push(["ExponentPushToken[abc]"], "Hi", "There") is True
        assert mock_post.call_args.kwargs["headers"]["Authorization"] == "Bearer expo-secret-token"

    assert notify_appointment_event(999999, Notification.Type.STATUS_CHANGED) == []

    settings.ENABLE_REMINDER_SCHEDULER = True
    with patch("notifications.scheduler.BackgroundScheduler") as mock_sched_cls:
        mock_sched = mock_sched_cls.return_value
        mock_sched.running = True
        started = start_scheduler()
        assert started is mock_sched
        mock_sched.add_job.assert_called_once()
        mock_sched.start.assert_called_once()
        assert start_scheduler() is mock_sched
        stop_scheduler()
        mock_sched.shutdown.assert_called_once_with(wait=False)
    settings.ENABLE_REMINDER_SCHEDULER = False

    # Moderation filters, 404s, owner suspension hiding salon, audit log filters & category PATCH
    assert admin_client.get("/api/admin/salons/").data["count"] >= 1
    assert admin_client.get("/api/admin/salons/?status=INVALID").status_code == (
        status.HTTP_400_BAD_REQUEST
    )
    assert (
        admin_client.patch(
            "/api/admin/salons/999999/review/", {"status": "APPROVED"}, format="json"
        ).status_code
        == status.HTTP_404_NOT_FOUND
    )

    assert admin_client.get("/api/admin/users/?role=CUSTOMER&is_active=true&search=Customer").data[
        "count"
    ] >= 1
    assert admin_client.get("/api/admin/users/?role=BOGUS").status_code == (
        status.HTTP_400_BAD_REQUEST
    )
    assert admin_client.get("/api/admin/users/?is_active=maybe").status_code == (
        status.HTTP_400_BAD_REQUEST
    )
    assert (
        admin_client.patch(
            "/api/admin/users/999999/moderate/", {"is_active": False}, format="json"
        ).status_code
        == status.HTTP_404_NOT_FOUND
    )

    # Suspending salon owner hides their APPROVED salon from public discovery and blocks bookings
    assert (
        admin_client.patch(
            f"/api/admin/users/{fx['owner'].id}/moderate/",
            {"is_active": False, "reason": "Owner suspended"},
            format="json",
        ).status_code
        == status.HTTP_200_OK
    )
    assert fx["salon"].id not in [s["id"] for s in api_client.get("/api/salons/").data["results"]]
    assert (
        cust_client.post(
            "/api/appointments/",
            {
                "salon_id": fx["salon"].id,
                "service_ids": [fx["service"].id],
                "start_datetime": _baku_dt(future_day, 12, 0).isoformat(),
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    filtered_logs = admin_client.get(
        "/api/admin/audit-logs/?action=USER_SUSPENDED&target_type=USER"
    )
    assert filtered_logs.status_code == status.HTTP_200_OK
    assert filtered_logs.data["count"] >= 1

    cat_a = admin_client.post("/api/admin/categories/", {"name": "Cat A"}, format="json").data
    cat_b = admin_client.post("/api/admin/categories/", {"name": "Cat B"}, format="json").data
    assert admin_client.get(f"/api/admin/categories/{cat_a['id']}/").status_code == (
        status.HTTP_200_OK
    )
    assert admin_client.get("/api/admin/categories/999999/").status_code == (
        status.HTTP_404_NOT_FOUND
    )
    assert (
        admin_client.patch(
            f"/api/admin/categories/{cat_a['id']}/", {"name": ""}, format="json"
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        admin_client.patch(
            f"/api/admin/categories/{cat_a['id']}/", {"name": cat_b["name"]}, format="json"
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert admin_client.delete("/api/admin/categories/999999/").status_code == (
        status.HTTP_404_NOT_FOUND
    )


def test_notifications_app_ready_scheduler_runtime_gating(monkeypatch, settings):
    notif_config = apps.get_app_config("notifications")

    with patch("notifications.scheduler.start_scheduler") as mock_start:
        # 1. Disabled by default -> never starts
        settings.ENABLE_REMINDER_SCHEDULER = False
        notif_config.ready()
        mock_start.assert_not_called()

        # 2. Enabled, but running under pytest module -> never starts
        settings.ENABLE_REMINDER_SCHEDULER = True
        notif_config.ready()
        mock_start.assert_not_called()

        # Simulate non-pytest process by removing "pytest" from sys.modules during call
        monkeypatch.delitem(sys.modules, "pytest", raising=False)
        monkeypatch.delenv("RUN_MAIN", raising=False)

        # 3. Invoked via pytest CLI -> never starts
        monkeypatch.setattr(sys, "argv", ["pytest.exe", "-v"])
        notif_config.ready()
        mock_start.assert_not_called()

        # 4. Invoked via manage.py CLI management commands -> never starts
        for cmd in ("createsuperuser", "migrate", "dbshell", "seed_data", "send_due_reminders"):
            monkeypatch.setattr(sys, "argv", ["manage.py", cmd])
            notif_config.ready()
        mock_start.assert_not_called()

        # 5. Invoked via manage.py runserver reloader parent (no RUN_MAIN / --noreload) -> skipped
        monkeypatch.setattr(sys, "argv", ["/app/manage.py", "runserver"])
        notif_config.ready()
        mock_start.assert_not_called()

        # 6. Invoked via manage.py runserver worker (RUN_MAIN=true) -> starts once
        monkeypatch.setenv("RUN_MAIN", "true")
        notif_config.ready()
        assert mock_start.call_count == 1

        # 7. Invoked via manage.py runserver --noreload -> starts
        monkeypatch.delenv("RUN_MAIN", raising=False)
        monkeypatch.setattr(sys, "argv", ["manage.py", "runserver", "--noreload"])
        notif_config.ready()
        assert mock_start.call_count == 2

        # 8. Invoked via WSGI/ASGI server (e.g. gunicorn) -> starts
        monkeypatch.setattr(sys, "argv", ["/usr/local/bin/gunicorn", "config.wsgi:application"])
        notif_config.ready()
        assert mock_start.call_count == 3


@pytest.mark.django_db
def test_staff_owner_cancel_pending_appointment_emits_cancelled_notification_and_push(
    auth_client, django_capture_on_commit_callbacks
):
    fx = _setup_fixture("pcan")
    DeviceToken.objects.create(
        user=fx["customer"],
        expo_push_token="ExponentPushToken[pcan-cust]",
        platform=DeviceToken.Platform.IOS,
    )
    DeviceToken.objects.create(
        user=fx["staff_u1"],
        expo_push_token="ExponentPushToken[pcan-staff]",
        platform=DeviceToken.Platform.ANDROID,
    )

    future_day = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=3)
    pending_assigned = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-PCAN01",
        start_dt=_baku_dt(future_day, 10, 0),
        appt_status=Appointment.Status.PENDING,
    )
    pending_unassigned = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=None,
        service=fx["service"],
        code="BML-PCAN02",
        start_dt=_baku_dt(future_day, 11, 0),
        appt_status=Appointment.Status.PENDING,
    )

    owner_client = auth_client(fx["owner"])
    with (
        patch("notifications.services.requests.post") as mock_post,
        django_capture_on_commit_callbacks(execute=True),
    ):
        mock_post.return_value.status_code = 200
        mock_post.return_value.raise_for_status.return_value = None
        resp = owner_client.patch(
            f"/api/staff/appointments/{pending_assigned.id}/status/",
            {"status": Appointment.Status.CANCELLED},
            format="json",
        )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["status"] == Appointment.Status.CANCELLED
    pending_assigned.refresh_from_db()
    assert pending_assigned.cancelled_at is not None

    assert (
        Notification.objects.filter(
            appointment=pending_assigned,
            user=fx["customer"],
            type=Notification.Type.CANCELLED,
        ).count()
        == 1
    )
    assert (
        Notification.objects.filter(
            appointment=pending_assigned,
            user=fx["staff_u1"],
            type=Notification.Type.CANCELLED,
        ).count()
        == 1
    )
    assert not Notification.objects.filter(
        appointment=pending_assigned,
        type=Notification.Type.STATUS_CHANGED,
    ).exists()

    assert mock_post.call_count == 2
    dispatched_tokens = set()
    for call in mock_post.call_args_list:
        for msg in call.kwargs["json"]:
            assert msg["data"] == {
                "appointment_id": pending_assigned.id,
                "type": Notification.Type.CANCELLED,
                "confirmation_code": pending_assigned.confirmation_code,
            }
            dispatched_tokens.add(msg["to"])
    assert dispatched_tokens == {
        "ExponentPushToken[pcan-cust]",
        "ExponentPushToken[pcan-staff]",
    }

    # Unassigned PENDING appointment cancelled by staff -> CANCELLED only for customer
    with (
        patch("notifications.services.requests.post") as mock_post_unassigned,
        django_capture_on_commit_callbacks(execute=True),
    ):
        mock_post_unassigned.return_value.status_code = 200
        mock_post_unassigned.return_value.raise_for_status.return_value = None
        resp2 = auth_client(fx["staff_u1"]).patch(
            f"/api/staff/appointments/{pending_unassigned.id}/status/",
            {"status": Appointment.Status.CANCELLED},
            format="json",
        )

    assert resp2.status_code == status.HTTP_200_OK
    assert (
        Notification.objects.filter(
            appointment=pending_unassigned,
            user=fx["customer"],
            type=Notification.Type.CANCELLED,
        ).count()
        == 1
    )
    assert not Notification.objects.filter(
        appointment=pending_unassigned,
        user=fx["staff_u1"],
    ).exists()
    assert mock_post_unassigned.call_count == 1
    assert mock_post_unassigned.call_args.kwargs["json"][0]["data"]["type"] == (
        Notification.Type.CANCELLED
    )


@pytest.mark.django_db
def test_review_and_admin_category_accept_null_optional_text_fields(auth_client):
    fx = _setup_fixture("nulltxt")
    past_day = timezone.now().astimezone(BAKU_TZ).date() - timedelta(days=1)
    appt_done = _create_appt_direct(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["service"],
        code="BML-NULL01",
        start_dt=_baku_dt(past_day, 10, 0),
        appt_status=Appointment.Status.COMPLETED,
    )

    cust_client = auth_client(fx["customer"])
    rev_resp = cust_client.post(
        "/api/reviews/",
        {"appointment_id": appt_done.id, "rating": 5, "comment": None},
        format="json",
    )
    assert rev_resp.status_code == status.HTTP_201_CREATED
    assert rev_resp.data["comment"] == ""

    admin_client = auth_client(fx["admin"])
    cat_resp = admin_client.post(
        "/api/admin/categories/",
        {"name": "Null Description Cat", "description": None, "is_active": True},
        format="json",
    )
    assert cat_resp.status_code == status.HTTP_201_CREATED
    assert cat_resp.data["description"] == ""

    cat_patch = admin_client.patch(
        f"/api/admin/categories/{cat_resp.data['id']}/",
        {"description": None},
        format="json",
    )
    assert cat_patch.status_code == status.HTTP_200_OK
    assert cat_patch.data["description"] == ""

