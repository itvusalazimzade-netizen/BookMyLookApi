from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection
from django.utils import timezone
from rest_framework import status

from accounts.models import User
from bookings.models import Appointment, AppointmentService, InSalonPayment
from bookings.services import (
    get_staff_schedule,
    settle_in_salon_payment,
    update_appointment_status,
)
from config.storage import save_uploaded_media as real_save_uploaded_media
from salons.models import (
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
from salons.services import get_salon_analytics, upsert_operating_hours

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
    name: str = "Portal Glow Studio",
    tax_id: str = "TAX-PRT-1",
    salon_status: str = Salon.Status.APPROVED,
) -> Salon:
    return Salon.objects.create(
        owner=owner,
        name=name,
        description="Portal test salon",
        gender_type=Salon.GenderType.UNISEX,
        address="Nizami St 50",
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


def _setup_portal_fixture(prefix: str = "pt"):
    seed = sum(ord(ch) for ch in prefix) % 800 + 100
    owner = _make_user(
        email=f"{prefix}-own@bookmylook.az",
        phone=f"+99450{seed}0001",
        full_name="Salon Owner",
        role=User.Role.OWNER,
    )
    other_owner = _make_user(
        email=f"{prefix}-own2@bookmylook.az",
        phone=f"+99450{seed}0002",
        full_name="Other Owner",
        role=User.Role.OWNER,
    )
    customer = _make_user(
        email=f"{prefix}-cust@bookmylook.az",
        phone=f"+99450{seed}0003",
        full_name="Customer User",
        role=User.Role.CUSTOMER,
    )
    admin_u = _make_user(
        email=f"{prefix}-adm@bookmylook.az",
        phone=f"+99450{seed}0004",
        full_name="Admin User",
        role=User.Role.ADMIN,
    )
    staff_u1 = _make_user(
        email=f"{prefix}-stf1@bookmylook.az",
        phone=f"+99450{seed}0005",
        full_name="Aysel Stylist",
        role=User.Role.STAFF,
    )
    staff_u2 = _make_user(
        email=f"{prefix}-stf2@bookmylook.az",
        phone=f"+99450{seed}0006",
        full_name="Kamran Barber",
        role=User.Role.STAFF,
    )
    other_staff_u = _make_user(
        email=f"{prefix}-stf3@bookmylook.az",
        phone=f"+99450{seed}0007",
        full_name="Other Salon Staff",
        role=User.Role.STAFF,
    )

    salon = _make_salon(owner=owner, name=f"Salon {prefix}", tax_id=f"TAX-{prefix.upper()}-1")
    other_salon = _make_salon(
        owner=other_owner, name=f"Other {prefix}", tax_id=f"TAX-{prefix.upper()}-2"
    )

    category = ServiceCategory.objects.create(name=f"Hair-{prefix}", is_active=True)
    svc_cut = Service.objects.create(
        salon=salon,
        category=category,
        name="Haircut",
        price=Decimal("40.00"),
        duration_minutes=30,
        is_active=True,
    )
    svc_beard = Service.objects.create(
        salon=salon,
        category=category,
        name="Beard Trim",
        price=Decimal("25.00"),
        duration_minutes=20,
        is_active=True,
    )

    staff1 = StaffProfile.objects.create(
        user=staff_u1,
        salon=salon,
        specialization="Senior Stylist",
        is_active=True,
    )
    staff2 = StaffProfile.objects.create(
        user=staff_u2,
        salon=salon,
        specialization="Master Barber",
        is_active=True,
    )
    other_staff = StaffProfile.objects.create(
        user=other_staff_u,
        salon=other_salon,
        specialization="Colorist",
        is_active=True,
    )
    StaffService.objects.create(staff=staff1, service=svc_cut)
    StaffService.objects.create(staff=staff2, service=svc_beard)

    return {
        "owner": owner,
        "other_owner": other_owner,
        "customer": customer,
        "admin": admin_u,
        "staff_u1": staff_u1,
        "staff_u2": staff_u2,
        "other_staff_u": other_staff_u,
        "salon": salon,
        "other_salon": other_salon,
        "category": category,
        "svc_cut": svc_cut,
        "svc_beard": svc_beard,
        "staff1": staff1,
        "staff2": staff2,
        "other_staff": other_staff,
    }


def _create_appt(
    *,
    customer: User,
    salon: Salon,
    staff: StaffProfile | None,
    service: Service,
    code: str,
    start_dt: datetime,
    appt_status: str = Appointment.Status.CONFIRMED,
    pay_status: str = InSalonPayment.Status.UNPAID,
    pay_method: str = InSalonPayment.Method.CASH,
    paid_at: datetime | None = None,
) -> Appointment:
    appt = Appointment.objects.create(
        customer=customer,
        salon=salon,
        staff=staff,
        confirmation_code=code,
        start_datetime=start_dt,
        end_datetime=start_dt + timedelta(minutes=service.duration_minutes),
        status=appt_status,
        any_staff_requested=False,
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
        method=pay_method,
        status=pay_status,
        paid_at=paid_at,
    )
    return appt


@pytest.mark.django_db
def test_staff_schedule_scoped_filtered_and_rbac(api_client, auth_client):
    fx = _setup_portal_fixture("sch")
    today_baku = timezone.now().astimezone(BAKU_TZ).date()
    d1 = today_baku + timedelta(days=1)
    d2 = today_baku + timedelta(days=2)
    d5 = today_baku + timedelta(days=5)

    a1 = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-SCH001",
        start_dt=_baku_dt(d1, 10, 0),
    )
    a2 = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-SCH002",
        start_dt=_baku_dt(d2, 14, 0),
    )
    _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-SCH003",
        start_dt=_baku_dt(d5, 16, 0),
    )
    # Different staff member's appointment must never appear
    _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-SCH004",
        start_dt=_baku_dt(d1, 11, 0),
    )

    assert api_client.get("/api/staff/schedule/").status_code == status.HTTP_401_UNAUTHORIZED
    assert (
        auth_client(fx["customer"]).get("/api/staff/schedule/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["admin"]).get("/api/staff/schedule/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    # Owner without StaffProfile gets 403
    assert (
        auth_client(fx["owner"]).get("/api/staff/schedule/").status_code
        == status.HTTP_403_FORBIDDEN
    )

    staff_no_profile = _make_user(
        email="sch-noprof@bookmylook.az", phone="+994509010001", role=User.Role.STAFF
    )
    assert (
        auth_client(staff_no_profile).get("/api/staff/schedule/").status_code
        == status.HTTP_403_FORBIDDEN
    )

    s1_client = auth_client(fx["staff_u1"])
    resp = s1_client.get(
        "/api/staff/schedule/",
        {"from": d1.isoformat(), "to": d2.isoformat()},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert [item["id"] for item in resp.data["results"]] == [a1.id, a2.id]

    # Service contract check
    qs = get_staff_schedule(fx["staff_u1"], from_date=d1, to_date=d2)
    assert [item.id for item in qs] == [a1.id, a2.id]

    # Invalid date params -> 400
    assert (
        s1_client.get("/api/staff/schedule/", {"from": "bad-date"}).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        s1_client.get(
            "/api/staff/schedule/",
            {"from": d5.isoformat(), "to": d1.isoformat()},
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )


@pytest.mark.django_db
def test_staff_appointment_status_transitions_rbac_and_hook(
    api_client, auth_client, django_capture_on_commit_callbacks
):
    fx = _setup_portal_fixture("stt")
    d1 = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=2)

    appt_pending = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-STT001",
        start_dt=_baku_dt(d1, 10, 0),
        appt_status=Appointment.Status.PENDING,
    )
    appt_confirmed = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-STT002",
        start_dt=_baku_dt(d1, 11, 0),
        appt_status=Appointment.Status.CONFIRMED,
    )
    appt_cancel_flow = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-STT003",
        start_dt=_baku_dt(d1, 12, 0),
        appt_status=Appointment.Status.PENDING,
    )

    url_p = f"/api/staff/appointments/{appt_pending.id}/status/"
    url_c = f"/api/staff/appointments/{appt_confirmed.id}/status/"

    assert (
        api_client.patch(url_c, {"status": "IN_PROGRESS"}, format="json").status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert (
        auth_client(fx["customer"])
        .patch(url_c, {"status": "IN_PROGRESS"}, format="json")
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["other_staff_u"])
        .patch(url_c, {"status": "IN_PROGRESS"}, format="json")
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["other_owner"])
        .patch(url_c, {"status": "IN_PROGRESS"}, format="json")
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["staff_u1"])
        .patch("/api/staff/appointments/999999/status/", {"status": "IN_PROGRESS"}, format="json")
        .status_code
        == status.HTTP_404_NOT_FOUND
    )

    # PENDING -> CONFIRMED -> IN_PROGRESS -> COMPLETED (with _notify_status_changed hook)
    with (
        patch("bookings.services._notify_status_changed") as mock_notify,
        django_capture_on_commit_callbacks(execute=True),
    ):
        r1 = auth_client(fx["staff_u1"]).patch(url_p, {"status": "CONFIRMED"}, format="json")
        assert r1.status_code == status.HTTP_200_OK
        assert r1.data["status"] == Appointment.Status.CONFIRMED

        r2 = auth_client(fx["staff_u1"]).patch(url_c, {"status": "IN_PROGRESS"}, format="json")
        assert r2.status_code == status.HTTP_200_OK
        assert r2.data["status"] == Appointment.Status.IN_PROGRESS

        # Salon OWNER can also transition status
        r3 = auth_client(fx["owner"]).patch(url_c, {"status": "COMPLETED"}, format="json")
        assert r3.status_code == status.HTTP_200_OK
        assert r3.data["status"] == Appointment.Status.COMPLETED
    assert mock_notify.call_count == 3

    # Invalid transitions -> 400
    assert (
        auth_client(fx["staff_u1"]).patch(url_c, {"status": "CONFIRMED"}, format="json").status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        auth_client(fx["staff_u1"]).patch(url_c, {"status": "NO_SHOW"}, format="json").status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # PENDING -> CANCELLED, then CANCELLED -> IN_PROGRESS rejected with 400
    r_can = auth_client(fx["owner"]).patch(
        f"/api/staff/appointments/{appt_cancel_flow.id}/status/",
        {"status": "CANCELLED"},
        format="json",
    )
    assert r_can.status_code == status.HTTP_200_OK
    assert r_can.data["status"] == Appointment.Status.CANCELLED
    appt_cancel_flow.refresh_from_db()
    assert appt_cancel_flow.cancelled_at is not None

    assert (
        auth_client(fx["staff_u1"])
        .patch(
            f"/api/staff/appointments/{appt_cancel_flow.id}/status/",
            {"status": "IN_PROGRESS"},
            format="json",
        )
        .status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # CONFIRMED -> NO_SHOW via service helper
    appt_ns = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-STT004",
        start_dt=_baku_dt(d1, 13, 0),
        appt_status=Appointment.Status.CONFIRMED,
    )
    updated_ns = update_appointment_status(fx["staff_u2"], appt_ns.id, Appointment.Status.NO_SHOW)
    assert updated_ns.status == Appointment.Status.NO_SHOW


@pytest.mark.django_db
def test_staff_payment_settlement_rules_and_rbac(api_client, auth_client):
    fx = _setup_portal_fixture("pay")
    d1 = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=2)

    appt_conf = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-PAY001",
        start_dt=_baku_dt(d1, 10, 0),
        appt_status=Appointment.Status.CONFIRMED,
    )
    appt_comp = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-PAY002",
        start_dt=_baku_dt(d1, 11, 0),
        appt_status=Appointment.Status.COMPLETED,
    )
    appt_cancelled = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-PAY003",
        start_dt=_baku_dt(d1, 12, 0),
        appt_status=Appointment.Status.CANCELLED,
    )
    appt_noshow = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-PAY004",
        start_dt=_baku_dt(d1, 13, 0),
        appt_status=Appointment.Status.NO_SHOW,
    )

    assert (
        api_client.patch(
            f"/api/staff/appointments/{appt_conf.id}/payment/",
            {"method": "CASH", "status": "PAID"},
            format="json",
        ).status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert (
        auth_client(fx["customer"])
        .patch(
            f"/api/staff/appointments/{appt_conf.id}/payment/",
            {"method": "CASH", "status": "PAID"},
            format="json",
        )
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["other_owner"])
        .patch(
            f"/api/staff/appointments/{appt_conf.id}/payment/",
            {"method": "CASH", "status": "PAID"},
            format="json",
        )
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["other_staff_u"])
        .patch(
            f"/api/staff/appointments/{appt_conf.id}/payment/",
            {"method": "CASH", "status": "PAID"},
            format="json",
        )
        .status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        auth_client(fx["staff_u1"])
        .patch(
            "/api/staff/appointments/999999/payment/",
            {"method": "CASH", "status": "PAID"},
            format="json",
        )
        .status_code
        == status.HTTP_404_NOT_FOUND
    )

    # Staff settles CONFIRMED appointment via CASH
    r1 = auth_client(fx["staff_u1"]).patch(
        f"/api/staff/appointments/{appt_conf.id}/payment/",
        {"method": "CASH", "status": "PAID"},
        format="json",
    )
    assert r1.status_code == status.HTTP_200_OK
    assert r1.data["status"] == InSalonPayment.Status.PAID
    assert r1.data["method"] == InSalonPayment.Method.CASH
    assert r1.data["paid_at"] is not None

    # Already PAID -> 400
    assert (
        auth_client(fx["owner"])
        .patch(
            f"/api/staff/appointments/{appt_conf.id}/payment/",
            {"method": "CARD_AT_POS", "status": "PAID"},
            format="json",
        )
        .status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Salon OWNER settles COMPLETED appointment via CARD_AT_POS
    r2 = auth_client(fx["owner"]).patch(
        f"/api/staff/appointments/{appt_comp.id}/payment/",
        {"method": "CARD_AT_POS", "status": "PAID"},
        format="json",
    )
    assert r2.status_code == status.HTTP_200_OK
    assert r2.data["method"] == InSalonPayment.Method.CARD_AT_POS
    assert r2.data["status"] == InSalonPayment.Status.PAID

    # Reject CANCELLED & NO_SHOW & invalid method/status -> 400
    for bad_appt in (appt_cancelled, appt_noshow):
        assert (
            auth_client(fx["owner"])
            .patch(
                f"/api/staff/appointments/{bad_appt.id}/payment/",
                {"method": "CASH", "status": "PAID"},
                format="json",
            )
            .status_code
            == status.HTTP_400_BAD_REQUEST
        )

    appt_inprog = _create_appt(
        customer=fx["customer"],
        salon=fx["salon"],
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-PAY005",
        start_dt=_baku_dt(d1, 14, 0),
        appt_status=Appointment.Status.IN_PROGRESS,
    )
    assert (
        auth_client(fx["staff_u1"])
        .patch(
            f"/api/staff/appointments/{appt_inprog.id}/payment/",
            {"method": "CRYPTO", "status": "PAID"},
            format="json",
        )
        .status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        auth_client(fx["staff_u1"])
        .patch(
            f"/api/staff/appointments/{appt_inprog.id}/payment/",
            {"method": "CASH", "status": "UNPAID"},
            format="json",
        )
        .status_code
        == status.HTTP_400_BAD_REQUEST
    )
    settled = settle_in_salon_payment(
        fx["staff_u1"],
        appt_inprog.id,
        InSalonPayment.Method.CARD_AT_POS,
        InSalonPayment.Status.PAID,
    )
    assert settled.status == InSalonPayment.Status.PAID
    assert settled.paid_at is not None


@pytest.mark.django_db
def test_staff_shifts_time_off_and_portfolio_crud_and_uploads(
    api_client, auth_client, tmp_path, settings
):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_portal_fixture("sres")
    s1_client = auth_client(fx["staff_u1"])
    s2_client = auth_client(fx["staff_u2"])

    assert api_client.get("/api/staff/shifts/").status_code == status.HTTP_401_UNAUTHORIZED
    assert (
        auth_client(fx["customer"]).get("/api/staff/shifts/").status_code
        == status.HTTP_403_FORBIDDEN
    )

    # Shifts CRUD & bounds validation
    bad_shift_payloads = [
        {"day_of_week": -1, "start_time": "09:00", "end_time": "17:00"},
        {"day_of_week": 7, "start_time": "09:00", "end_time": "17:00"},
        {"day_of_week": 1, "start_time": "17:00", "end_time": "09:00"},
        {"day_of_week": 1, "start_time": "12:00", "end_time": "12:00"},
    ]
    for payload in bad_shift_payloads:
        assert (
            s1_client.post("/api/staff/shifts/", payload, format="json").status_code
            == status.HTTP_400_BAD_REQUEST
        )

    sh_create = s1_client.post(
        "/api/staff/shifts/",
        {"day_of_week": 0, "start_time": "09:00", "end_time": "18:00"},
        format="json",
    )
    assert sh_create.status_code == status.HTTP_201_CREATED
    shift_id = sh_create.data["id"]

    sh_list = s1_client.get("/api/staff/shifts/")
    assert sh_list.status_code == status.HTTP_200_OK
    assert [item["id"] for item in sh_list.data["results"]] == [shift_id]

    # Partial PATCH resulting in start_time >= end_time -> 400
    assert (
        s1_client.patch(
            f"/api/staff/shifts/{shift_id}/",
            {"start_time": "19:00"},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    # Cross-staff PATCH/DELETE -> 403
    assert (
        s2_client.patch(
            f"/api/staff/shifts/{shift_id}/",
            {"end_time": "17:00"},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        s2_client.delete(f"/api/staff/shifts/{shift_id}/").status_code
        == status.HTTP_403_FORBIDDEN
    )

    sh_patch = s1_client.patch(
        f"/api/staff/shifts/{shift_id}/",
        {"start_time": "10:00", "end_time": "17:00"},
        format="json",
    )
    assert sh_patch.status_code == status.HTTP_200_OK
    assert sh_patch.data["start_time"].startswith("10:00")
    assert (
        s1_client.delete(f"/api/staff/shifts/{shift_id}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert not StaffShift.objects.filter(pk=shift_id).exists()

    # Time-off CRUD & bounds validation
    d1 = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=3)
    assert (
        s1_client.post(
            "/api/staff/time-off/",
            {
                "start_datetime": _baku_dt(d1, 13, 0).isoformat(),
                "end_datetime": _baku_dt(d1, 12, 0).isoformat(),
                "type": "LUNCH",
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        s1_client.post(
            "/api/staff/time-off/",
            {
                "start_datetime": _baku_dt(d1, 12, 0).isoformat(),
                "end_datetime": _baku_dt(d1, 13, 0).isoformat(),
                "type": "INVALID_TYPE",
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    to_create = s1_client.post(
        "/api/staff/time-off/",
        {
            "start_datetime": _baku_dt(d1, 12, 0).isoformat(),
            "end_datetime": _baku_dt(d1, 13, 0).isoformat(),
            "type": "LUNCH",
            "reason": "Lunch break",
        },
        format="json",
    )
    assert to_create.status_code == status.HTTP_201_CREATED
    to_id = to_create.data["id"]
    assert s1_client.get("/api/staff/time-off/").data["results"][0]["id"] == to_id
    assert (
        s2_client.delete(f"/api/staff/time-off/{to_id}/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        s1_client.delete(f"/api/staff/time-off/{to_id}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert not StaffTimeOff.objects.filter(pk=to_id).exists()

    # Portfolio photos CRUD (multipart + URL + bad extension)
    bad_file = SimpleUploadedFile("bad.exe", b"MZ\x90", content_type="application/octet-stream")
    assert (
        s1_client.post(
            "/api/staff/portfolio-photos/",
            {"image": bad_file, "caption": "Oops"},
            format="multipart",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        s1_client.post("/api/staff/portfolio-photos/", {}, format="json").status_code
        == status.HTTP_400_BAD_REQUEST
    )

    good_img = SimpleUploadedFile("cut.jpg", b"\xff\xd8\xff\xe0img", content_type="image/jpeg")
    p_upload = s1_client.post(
        "/api/staff/portfolio-photos/",
        {"image": good_img, "caption": "Fade work"},
        format="multipart",
    )
    assert p_upload.status_code == status.HTTP_201_CREATED
    assert p_upload.data["image_url"].startswith("/media/")
    assert p_upload.data["caption"] == "Fade work"

    p_url = s1_client.post(
        "/api/staff/portfolio-photos/",
        {"image_url": "https://cdn.example.com/portfolio/style.png", "caption": "URL style"},
        format="json",
    )
    assert p_url.status_code == status.HTTP_201_CREATED
    assert p_url.data["image_url"] == "https://cdn.example.com/portfolio/style.png"

    assert len(s1_client.get("/api/staff/portfolio-photos/").data["results"]) == 2
    assert (
        s2_client.delete(f"/api/staff/portfolio-photos/{p_upload.data['id']}/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        s1_client.delete(f"/api/staff/portfolio-photos/{p_upload.data['id']}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert StaffPortfolioPhoto.objects.filter(staff=fx["staff1"]).count() == 1


@pytest.mark.django_db
def test_owner_salon_onboarding_uploads_status_transitions_and_isolation(
    api_client, auth_client, tmp_path, settings
):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_portal_fixture("own")
    own_client = auth_client(fx["owner"])
    other_client = auth_client(fx["other_owner"])

    assert api_client.get("/api/owner/salons/").status_code == status.HTTP_401_UNAUTHORIZED
    for bad_user in (fx["customer"], fx["staff_u1"], fx["admin"]):
        assert (
            auth_client(bad_user).get("/api/owner/salons/").status_code
            == status.HTTP_403_FORBIDDEN
        )

    # Multipart onboarding upload creates PENDING salon even if status=APPROVED passed
    cert = SimpleUploadedFile("license.pdf", b"%PDF-1.4 cert", content_type="application/pdf")
    cover = SimpleUploadedFile("cover.png", b"\x89PNG\r\n\x1a\n", content_type="image/png")
    created = own_client.post(
        "/api/owner/salons/",
        {
            "name": "Caspian Lounge",
            "description": "Luxury grooming",
            "gender_type": "UNISEX",
            "address": "Neftchilar Ave 12",
            "city": "Baku",
            "latitude": "40.369000",
            "longitude": "49.839000",
            "phone": "+994125551122",
            "email": "caspian@bookmylook.az",
            "tax_id": "TAX-CASPIAN-1",
            "registration_certificate": cert,
            "cover_photo": cover,
            "status": "APPROVED",
        },
        format="multipart",
    )
    assert created.status_code == status.HTTP_201_CREATED
    assert created.data["status"] == Salon.Status.PENDING
    assert created.data["registration_certificate_url"].startswith("/media/")
    assert created.data["cover_photo_url"].startswith("/media/")
    new_salon_id = created.data["id"]

    # Bad file extension rejected with 400
    bad_cover = SimpleUploadedFile("bad.exe", b"MZ", content_type="application/octet-stream")
    assert (
        own_client.post(
            "/api/owner/salons/",
            {
                "name": "Bad Media",
                "gender_type": "MEN",
                "address": "Addr",
                "city": "Baku",
                "latitude": "40.37",
                "longitude": "49.84",
                "phone": "+994125559999",
                "email": "badmedia@bookmylook.az",
                "tax_id": "TAX-BAD-MEDIA",
                "cover_photo": bad_cover,
            },
            format="multipart",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Duplicate tax_id -> 400
    assert (
        own_client.post(
            "/api/owner/salons/",
            {
                "name": "Dup Tax",
                "gender_type": "MEN",
                "address": "Addr",
                "city": "Baku",
                "latitude": "40.37",
                "longitude": "49.84",
                "phone": "+994125550000",
                "email": "dup@bookmylook.az",
                "tax_id": "TAX-CASPIAN-1",
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Scoped GET list & cross-owner isolation
    listed_ids = [s["id"] for s in own_client.get("/api/owner/salons/").data["results"]]
    assert set(listed_ids) == {fx["salon"].id, new_salon_id}
    assert (
        other_client.get(f"/api/owner/salons/{new_salon_id}/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        other_client.patch(
            f"/api/owner/salons/{new_salon_id}/",
            {"description": "Hijack"},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert own_client.get("/api/owner/salons/999999/").status_code == status.HTTP_404_NOT_FOUND

    # CHANGES_REQUESTED -> PATCH resets status to PENDING
    salon_obj = Salon.objects.get(pk=new_salon_id)
    salon_obj.status = Salon.Status.CHANGES_REQUESTED
    salon_obj.admin_note = "Please upload clearer certificate"
    salon_obj.save()

    patched = own_client.patch(
        f"/api/owner/salons/{new_salon_id}/",
        {
            "description": "Updated grooming details",
            "registration_certificate_url": "https://cdn.example.com/clear-cert.pdf",
        },
        format="json",
    )
    assert patched.status_code == status.HTTP_200_OK
    assert patched.data["status"] == Salon.Status.PENDING
    assert patched.data["registration_certificate_url"] == "https://cdn.example.com/clear-cert.pdf"

    # REJECTED or SUSPENDED -> PATCH returns 403
    for locked_status in (Salon.Status.REJECTED, Salon.Status.SUSPENDED):
        salon_obj.status = locked_status
        salon_obj.save()
        assert (
            own_client.patch(
                f"/api/owner/salons/{new_salon_id}/",
                {"description": "Try reinstate"},
                format="json",
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )


@pytest.mark.django_db
def test_owner_operating_hours_photos_and_services_soft_delete(
    auth_client, tmp_path, settings
):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_portal_fixture("ohps")
    salon = fx["salon"]
    own_client = auth_client(fx["owner"])
    other_client = auth_client(fx["other_owner"])

    # Operating hours bulk upsert validation
    bad_hours = [
        [{"day_of_week": 7, "open_time": "09:00", "close_time": "18:00", "is_closed": False}],
        [{"day_of_week": -1, "open_time": "09:00", "close_time": "18:00", "is_closed": False}],
        [
            {"day_of_week": 0, "open_time": "09:00", "close_time": "18:00", "is_closed": False},
            {"day_of_week": 0, "open_time": "10:00", "close_time": "19:00", "is_closed": False},
        ],
        [{"day_of_week": 1, "open_time": "18:00", "close_time": "09:00", "is_closed": False}],
        [{"day_of_week": 1, "open_time": "12:00", "close_time": "12:00", "is_closed": False}],
    ]
    for bad_payload in bad_hours:
        assert (
            own_client.put(
                f"/api/owner/salons/{salon.id}/operating-hours/",
                {"operating_hours": bad_payload},
                format="json",
            ).status_code
            == status.HTTP_400_BAD_REQUEST
        )

    assert (
        other_client.put(
            f"/api/owner/salons/{salon.id}/operating-hours/",
            {"operating_hours": [{"day_of_week": 0, "open_time": "09:00", "close_time": "18:00"}]},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )

    schedule = [
        {"day_of_week": d, "open_time": "09:00", "close_time": "20:00", "is_closed": False}
        for d in range(6)
    ] + [{"day_of_week": 6, "is_closed": True}]
    oh_resp = own_client.put(
        f"/api/owner/salons/{salon.id}/operating-hours/",
        {"operating_hours": schedule},
        format="json",
    )
    assert oh_resp.status_code == status.HTTP_200_OK
    assert len(oh_resp.data) == 7
    assert SalonOperatingHour.objects.filter(salon=salon).count() == 7
    assert SalonOperatingHour.objects.get(salon=salon, day_of_week=6).is_closed is True

    # Direct service upsert check
    upserted = upsert_operating_hours(
        fx["owner"],
        salon.id,
        [
            {
                "day_of_week": 0,
                "open_time": time(10, 0),
                "close_time": time(19, 0),
                "is_closed": False,
            }
        ],
    )
    assert any(h.day_of_week == 0 and h.open_time == time(10, 0) for h in upserted)

    # Salon photos multipart + URL + delete (both URL styles)
    img = SimpleUploadedFile("interior.jpg", b"\xff\xd8\xff\xe0int", content_type="image/jpeg")
    ph1 = own_client.post(
        f"/api/owner/salons/{salon.id}/photos/",
        {"image": img},
        format="multipart",
    )
    assert ph1.status_code == status.HTTP_201_CREATED
    assert ph1.data["image_url"].startswith("/media/")

    ph2 = own_client.post(
        f"/api/owner/salons/{salon.id}/photos/",
        {"image_url": "https://cdn.example.com/salon/room.jpg"},
        format="json",
    )
    assert ph2.status_code == status.HTTP_201_CREATED
    assert SalonPhoto.objects.filter(salon=salon).count() == 2

    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/photos/{ph1.data['id']}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert (
        own_client.delete(
            f"/api/owner/salons/{salon.id}/photos/",
            {"photo_id": ph2.data["id"]},
            format="json",
        ).status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert SalonPhoto.objects.filter(salon=salon).count() == 0

    # Services CRUD + soft-deactivate on booked service
    svc_create = own_client.post(
        f"/api/owner/salons/{salon.id}/services/",
        {
            "category_id": fx["category"].id,
            "name": "Keratin Treatment",
            "description": "Smooth shine",
            "gender_applicability": "WOMEN",
            "price": "120.00",
            "duration_minutes": 90,
        },
        format="json",
    )
    assert svc_create.status_code == status.HTTP_201_CREATED
    unbooked_id = svc_create.data["id"]

    svc_patch = own_client.patch(
        f"/api/owner/salons/{salon.id}/services/{unbooked_id}/",
        {"price": "130.00"},
        format="json",
    )
    assert svc_patch.status_code == status.HTTP_200_OK
    assert Decimal(svc_patch.data["price"]) == Decimal("130.00")

    # Unbooked service hard-deletes
    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/services/{unbooked_id}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert not Service.objects.filter(pk=unbooked_id).exists()

    # Booked service soft-deactivates instead of cascading AppointmentService!
    d1 = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=2)
    appt = _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-SVCDEL",
        start_dt=_baku_dt(d1, 10, 0),
    )
    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/services/{fx['svc_cut'].id}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    fx["svc_cut"].refresh_from_db()
    assert fx["svc_cut"].is_active is False
    assert AppointmentService.objects.filter(appointment=appt, service=fx["svc_cut"]).exists()


@pytest.mark.django_db
def test_owner_staff_management_create_link_owner_self_assign_and_schedules(auth_client):
    fx = _setup_portal_fixture("ostf")
    salon = fx["salon"]
    other_salon = fx["other_salon"]
    own_client = auth_client(fx["owner"])

    other_svc = Service.objects.create(
        salon=other_salon,
        category=fx["category"],
        name="Other Salon Cut",
        price=Decimal("20.00"),
        duration_minutes=30,
    )

    # 1. Create brand new STAFF user + StaffProfile + StaffService links
    create_new = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "full_name": "Nigar Stylist",
            "email": "nigar@bookmylook.az",
            "phone": "+994507778899",
            "password": "Password123!",
            "specialization": "Balayage",
            "bio": "10 years experience",
            "service_ids": [fx["svc_cut"].id, fx["svc_beard"].id],
        },
        format="json",
    )
    assert create_new.status_code == status.HTTP_201_CREATED
    nigar_staff_id = create_new.data["id"]
    nigar_user = User.objects.get(email="nigar@bookmylook.az")
    assert nigar_user.role == User.Role.STAFF
    assert "$2b$12$" in nigar_user.password
    assert StaffService.objects.filter(staff_id=nigar_staff_id).count() == 2

    # Cross-salon service_ids rejected -> 400
    assert (
        own_client.post(
            f"/api/owner/salons/{salon.id}/staff/",
            {
                "full_name": "Bad Svc Staff",
                "email": "badsvc@bookmylook.az",
                "phone": "+994507778800",
                "password": "Password123!",
                "service_ids": [other_svc.id],
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # 2. Link existing STAFF user without StaffProfile
    existing_staff_u = _make_user(
        email="free-staff@bookmylook.az",
        phone="+994507778811",
        full_name="Free Staff",
        role=User.Role.STAFF,
    )
    link_existing = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "user_id": existing_staff_u.id,
            "specialization": "Blowout",
            "service_ids": [fx["svc_cut"].id],
        },
        format="json",
    )
    assert link_existing.status_code == status.HTTP_201_CREATED
    assert link_existing.data["user_id"] == existing_staff_u.id

    # Duplicate StaffProfile rejected -> 400/409
    assert own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {"email": "free-staff@bookmylook.az"},
        format="json",
    ).status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT)

    # 3. Owner self-assigns as staff while retaining role="OWNER", then uses /api/staff/schedule/
    self_assign = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "user_id": fx["owner"].id,
            "specialization": "Founder & Master Stylist",
            "service_ids": [fx["svc_cut"].id],
        },
        format="json",
    )
    assert self_assign.status_code == status.HTTP_201_CREATED
    fx["owner"].refresh_from_db()
    assert fx["owner"].role == User.Role.OWNER
    assert own_client.get("/api/staff/schedule/").status_code == status.HTTP_200_OK

    # 4. PATCH staff service_ids & profile
    patched_staff = own_client.patch(
        f"/api/owner/salons/{salon.id}/staff/{nigar_staff_id}/",
        {"specialization": "Master Colorist", "service_ids": [fx["svc_cut"].id]},
        format="json",
    )
    assert patched_staff.status_code == status.HTTP_200_OK
    assert patched_staff.data["specialization"] == "Master Colorist"
    assert patched_staff.data["service_ids"] == [fx["svc_cut"].id]

    # 5. Owner manages staff shifts & time-off
    sh_resp = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/{nigar_staff_id}/shifts/",
        {"day_of_week": 2, "start_time": "10:00", "end_time": "18:00"},
        format="json",
    )
    assert sh_resp.status_code == status.HTTP_201_CREATED
    assert (
        own_client.patch(
            f"/api/owner/salons/{salon.id}/staff/{nigar_staff_id}/shifts/{sh_resp.data['id']}/",
            {"end_time": "19:00"},
            format="json",
        ).status_code
        == status.HTTP_200_OK
    )

    d1 = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=4)
    to_resp = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/{nigar_staff_id}/time-off/",
        {
            "start_datetime": _baku_dt(d1, 14, 0).isoformat(),
            "end_datetime": _baku_dt(d1, 15, 0).isoformat(),
            "type": "BREAK",
        },
        format="json",
    )
    assert to_resp.status_code == status.HTTP_201_CREATED
    assert (
        own_client.delete(
            f"/api/owner/salons/{salon.id}/staff/{nigar_staff_id}/time-off/{to_resp.data['id']}/"
        ).status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert (
        own_client.delete(
            f"/api/owner/salons/{salon.id}/staff/{nigar_staff_id}/shifts/{sh_resp.data['id']}/"
        ).status_code
        == status.HTTP_204_NO_CONTENT
    )

    # Unbooked staff delete removes StaffProfile; booked staff delete soft-deactivates
    assert (
        own_client.delete(
            f"/api/owner/salons/{salon.id}/staff/{link_existing.data['id']}/"
        ).status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert not StaffProfile.objects.filter(pk=link_existing.data["id"]).exists()

    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-STFDEL",
        start_dt=_baku_dt(d1, 10, 0),
    )
    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/staff/{fx['staff1'].id}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    fx["staff1"].refresh_from_db()
    assert fx["staff1"].is_active is False


@pytest.mark.django_db
def test_owner_analytics_daily_monthly_excludes_cancelled_no_show_and_unpaid(auth_client):
    fx = _setup_portal_fixture("anl")
    salon = fx["salon"]
    own_client = auth_client(fx["owner"])
    other_client = auth_client(fx["other_owner"])

    assert (
        other_client.get(f"/api/owner/salons/{salon.id}/analytics/").status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        own_client.get("/api/owner/salons/999999/analytics/").status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert (
        own_client.get(f"/api/owner/salons/{salon.id}/analytics/", {"period": "weekly"}).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    day_a = date(2026, 12, 15)
    day_b = date(2026, 12, 16)
    day_next_month = date(2027, 1, 10)

    # 1. COMPLETED + PAID (staff1, 40.00 AZN, 14:00 Baku) -> revenue, peak_hours, top_staff
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-ANL001",
        start_dt=_baku_dt(day_a, 14, 0),
        appt_status=Appointment.Status.COMPLETED,
        pay_status=InSalonPayment.Status.PAID,
        paid_at=_baku_dt(day_a, 14, 30),
    )
    # 2. COMPLETED + PAID (staff1, 40.00 AZN, 14:00 Baku next day)
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-ANL002",
        start_dt=_baku_dt(day_b, 14, 0),
        appt_status=Appointment.Status.COMPLETED,
        pay_status=InSalonPayment.Status.PAID,
        paid_at=_baku_dt(day_b, 14, 30),
    )
    # 3. COMPLETED + PAID (staff2, 25.00 AZN, Jan 10, 11:00 Baku)
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-ANL003",
        start_dt=_baku_dt(day_next_month, 11, 0),
        appt_status=Appointment.Status.COMPLETED,
        pay_status=InSalonPayment.Status.PAID,
        paid_at=_baku_dt(day_next_month, 11, 20),
    )
    # 4. COMPLETED + UNPAID -> excluded from revenue!
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-ANL004",
        start_dt=_baku_dt(day_b, 16, 0),
        appt_status=Appointment.Status.COMPLETED,
        pay_status=InSalonPayment.Status.UNPAID,
    )
    # 5. CONFIRMED + PAID -> excluded from revenue (not COMPLETED)!
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-ANL005",
        start_dt=_baku_dt(day_b, 17, 0),
        appt_status=Appointment.Status.CONFIRMED,
        pay_status=InSalonPayment.Status.PAID,
        paid_at=_baku_dt(day_b, 17, 0),
    )
    # 6. CANCELLED + NO_SHOW -> excluded from revenue, peak_hours, and top_staff
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff1"],
        service=fx["svc_cut"],
        code="BML-ANL006",
        start_dt=_baku_dt(day_a, 9, 0),
        appt_status=Appointment.Status.CANCELLED,
        pay_status=InSalonPayment.Status.PAID,
        paid_at=_baku_dt(day_a, 9, 0),
    )
    _create_appt(
        customer=fx["customer"],
        salon=salon,
        staff=fx["staff2"],
        service=fx["svc_beard"],
        code="BML-ANL007",
        start_dt=_baku_dt(day_a, 9, 0),
        appt_status=Appointment.Status.NO_SHOW,
        pay_status=InSalonPayment.Status.UNPAID,
    )

    daily = own_client.get(f"/api/owner/salons/{salon.id}/analytics/", {"period": "daily"})
    assert daily.status_code == status.HTTP_200_OK
    d_body = daily.data
    assert d_body["period"] == "daily"
    assert Decimal(d_body["total_revenue"]) == Decimal("105.00")
    assert d_body["revenue_series"] == [
        {"period": "2026-12-15", "revenue": "40.00", "appointment_count": 1},
        {"period": "2026-12-16", "revenue": "40.00", "appointment_count": 1},
        {"period": "2027-01-10", "revenue": "25.00", "appointment_count": 1},
    ]
    assert d_body["volume_by_status"] == {
        "PENDING": 0,
        "CONFIRMED": 1,
        "IN_PROGRESS": 0,
        "COMPLETED": 4,
        "CANCELLED": 1,
        "NO_SHOW": 1,
    }
    # Hour 9 (CANCELLED + NO_SHOW) must NOT appear in peak_hours; hour 14 has 2 appointments
    peak_hours_map = {item["hour"]: item["appointment_count"] for item in d_body["peak_hours"]}
    assert 9 not in peak_hours_map
    assert d_body["peak_hours"][0] == {"hour": 14, "appointment_count": 2}

    assert d_body["top_staff"] == [
        {
            "staff_id": fx["staff1"].id,
            "full_name": "Aysel Stylist",
            "appointment_count": 2,
            "completed_count": 2,
            "revenue": "80.00",
        },
        {
            "staff_id": fx["staff2"].id,
            "full_name": "Kamran Barber",
            "appointment_count": 3,
            "completed_count": 2,
            "revenue": "25.00",
        },
    ]

    monthly = own_client.get(f"/api/owner/salons/{salon.id}/analytics/", {"period": "monthly"})
    assert monthly.status_code == status.HTTP_200_OK
    m_body = monthly.data
    assert m_body["period"] == "monthly"
    assert Decimal(m_body["total_revenue"]) == Decimal("105.00")
    assert m_body["revenue_series"] == [
        {"period": "2026-12", "revenue": "80.00", "appointment_count": 2},
        {"period": "2027-01", "revenue": "25.00", "appointment_count": 1},
    ]

    direct = get_salon_analytics(fx["owner"], salon.id, period="monthly")
    assert direct["total_revenue"] == Decimal("105.00")


@pytest.mark.django_db
def test_portals_edge_cases_lists_validation_and_404s(auth_client, tmp_path, settings):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_portal_fixture("edg")
    salon = fx["salon"]
    own_client = auth_client(fx["owner"])
    s1_client = auth_client(fx["staff_u1"])

    # Owner GET detail, photos, services, service detail, staff, staff detail, shifts, time-off
    salon_detail = own_client.get(f"/api/owner/salons/{salon.id}/")
    assert salon_detail.status_code == status.HTTP_200_OK
    assert salon_detail.data["tax_id"] == salon.tax_id

    assert own_client.get(f"/api/owner/salons/{salon.id}/photos/").status_code == 200
    svc_list = own_client.get(f"/api/owner/salons/{salon.id}/services/")
    assert svc_list.status_code == 200
    assert len(svc_list.data["results"]) == 2
    assert (
        own_client.get(f"/api/owner/salons/{salon.id}/services/{fx['svc_cut'].id}/").status_code
        == 200
    )
    assert (
        own_client.get(f"/api/owner/salons/{salon.id}/services/999999/").status_code
        == status.HTTP_404_NOT_FOUND
    )

    staff_list = own_client.get(f"/api/owner/salons/{salon.id}/staff/")
    assert staff_list.status_code == 200
    assert len(staff_list.data["results"]) == 2
    assert (
        own_client.get(f"/api/owner/salons/{salon.id}/staff/{fx['staff1'].id}/").status_code
        == 200
    )
    assert (
        own_client.get(f"/api/owner/salons/{salon.id}/staff/999999/").status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert (
        own_client.get(
            f"/api/owner/salons/{salon.id}/staff/{fx['staff1'].id}/shifts/"
        ).status_code
        == 200
    )
    assert (
        own_client.get(
            f"/api/owner/salons/{salon.id}/staff/{fx['staff1'].id}/time-off/"
        ).status_code
        == 200
    )

    # Operating hours raw list payload + empty list + missing times -> 400
    raw_list_resp = own_client.put(
        f"/api/owner/salons/{salon.id}/operating-hours/",
        [{"day_of_week": 0, "open_time": "09:00", "close_time": "18:00", "is_closed": False}],
        format="json",
    )
    assert raw_list_resp.status_code == status.HTTP_200_OK
    assert (
        own_client.put(
            f"/api/owner/salons/{salon.id}/operating-hours/",
            {"operating_hours": []},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.put(
            f"/api/owner/salons/{salon.id}/operating-hours/",
            {"operating_hours": [{"day_of_week": 1, "is_closed": False}]},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Owner PATCH field updates + cover upload + validation errors
    new_cover = SimpleUploadedFile("new.jpg", b"\xff\xd8\xff\xe0cov", content_type="image/jpeg")
    patch_ok = own_client.patch(
        f"/api/owner/salons/{salon.id}/",
        {
            "name": "Updated Studio",
            "gender_type": "WOMEN",
            "latitude": "40.380000",
            "longitude": "49.850000",
            "tax_id": "TAX-EDG-UPDATED",
            "cover_photo": new_cover,
        },
        format="multipart",
    )
    assert patch_ok.status_code == status.HTTP_200_OK
    assert patch_ok.data["cover_photo_url"].startswith("/media/")

    assert (
        own_client.patch(
            f"/api/owner/salons/{salon.id}/",
            {"latitude": "95.0"},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.patch(
            f"/api/owner/salons/{salon.id}/",
            {"tax_id": fx["other_salon"].tax_id},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Photo delete validation & 404s
    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/photos/").status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/photos/?photo_id=0").status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.delete(f"/api/owner/salons/{salon.id}/photos/999999/").status_code
        == status.HTTP_404_NOT_FOUND
    )

    # Service validation errors (negative price, inactive category)
    inactive_cat = ServiceCategory.objects.create(name="Archived-Edg", is_active=False)
    assert (
        own_client.patch(
            f"/api/owner/salons/{salon.id}/services/{fx['svc_cut'].id}/",
            {"price": "-5.00"},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.patch(
            f"/api/owner/salons/{salon.id}/services/{fx['svc_cut'].id}/",
            {"category_id": inactive_cat.id},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Staff linking by email + invalid candidate rejections + 404s
    email_staff = _make_user(
        email="edg-link@bookmylook.az",
        phone="+994509988776",
        full_name="Link By Email",
        role=User.Role.STAFF,
    )
    linked = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {"email": "edg-link@bookmylook.az"},
        format="json",
    )
    assert linked.status_code == status.HTTP_201_CREATED
    assert linked.data["user_id"] == email_staff.id

    assert (
        own_client.post(
            f"/api/owner/salons/{salon.id}/staff/",
            {"user_id": fx["customer"].id},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.post(
            f"/api/owner/salons/{salon.id}/staff/",
            {"email": "missing-staff@bookmylook.az"},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        own_client.post(f"/api/owner/salons/{salon.id}/staff/", {}, format="json").status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Staff resource 404s
    assert (
        s1_client.patch(
            "/api/staff/shifts/999999/", {"end_time": "17:00"}, format="json"
        ).status_code
        == 404
    )
    assert s1_client.delete("/api/staff/shifts/999999/").status_code == 404
    assert s1_client.delete("/api/staff/time-off/999999/").status_code == 404
    assert s1_client.delete("/api/staff/portfolio-photos/999999/").status_code == 404


@pytest.mark.django_db
def test_add_owner_staff_integrity_error_race_returns_409(auth_client):
    fx = _setup_portal_fixture("stfrace")
    own_client = auth_client(fx["owner"])
    free_staff = _make_user(
        email="stfrace-free@bookmylook.az",
        phone="+994508881122",
        full_name="Concurrent Staff",
        role=User.Role.STAFF,
    )

    with patch.object(
        StaffProfile.objects,
        "create",
        side_effect=IntegrityError("duplicate key value violates unique constraint"),
    ):
        resp = own_client.post(
            f"/api/owner/salons/{fx['salon'].id}/staff/",
            {"user_id": free_staff.id, "specialization": "Stylist"},
            format="json",
        )

    assert resp.status_code == status.HTTP_409_CONFLICT
    assert resp.data["detail"] == "This user already has a staff profile."
    assert not StaffProfile.objects.filter(user=free_staff).exists()


@pytest.mark.django_db
def test_update_owner_salon_rejects_locked_status_and_uploads_before_lock(
    auth_client, tmp_path, settings
):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_portal_fixture("updlck")
    salon = fx["salon"]
    own_client = auth_client(fx["owner"])

    # REJECTED / SUSPENDED must return 403 without invoking save_uploaded_media
    for locked_status in (Salon.Status.REJECTED, Salon.Status.SUSPENDED):
        salon.status = locked_status
        salon.save(update_fields=["status"])
        cover = SimpleUploadedFile("cover.png", b"\x89PNG\r\n\x1a\n", content_type="image/png")
        cert = SimpleUploadedFile("cert.pdf", b"%PDF-1.4 cert", content_type="application/pdf")
        with patch("salons.services.save_uploaded_media") as mock_upload:
            resp = own_client.patch(
                f"/api/owner/salons/{salon.id}/",
                {"cover_photo": cover, "registration_certificate": cert},
                format="multipart",
            )
        assert resp.status_code == status.HTTP_403_FORBIDDEN
        mock_upload.assert_not_called()

    # Invalid tax_id / scalar validation must also reject before uploading media
    salon.status = Salon.Status.APPROVED
    salon.save(update_fields=["status"])
    bad_tax_cover = SimpleUploadedFile("cover2.png", b"\x89PNG\r\n\x1a\n", content_type="image/png")
    with patch("salons.services.save_uploaded_media") as mock_upload:
        resp_dup = own_client.patch(
            f"/api/owner/salons/{salon.id}/",
            {"tax_id": fx["other_salon"].tax_id, "cover_photo": bad_tax_cover},
            format="multipart",
        )
    assert resp_dup.status_code == status.HTTP_400_BAD_REQUEST
    mock_upload.assert_not_called()

    # Valid upload must execute save_uploaded_media outside/before select_for_update lock
    baseline_savepoints = len(connection.savepoint_ids)
    events: list[tuple[str, int]] = []
    orig_select_for_update = Salon.objects.select_for_update

    def tracked_upload(*args, **kwargs):
        events.append(("save_uploaded_media", len(connection.savepoint_ids)))
        return real_save_uploaded_media(*args, **kwargs)

    def tracked_select_for_update(*args, **kwargs):
        events.append(("select_for_update", len(connection.savepoint_ids)))
        return orig_select_for_update(*args, **kwargs)

    good_cover = SimpleUploadedFile("ok.png", b"\x89PNG\r\n\x1a\n", content_type="image/png")
    with (
        patch("salons.services.save_uploaded_media", side_effect=tracked_upload),
        patch.object(Salon.objects, "select_for_update", side_effect=tracked_select_for_update),
    ):
        resp_ok = own_client.patch(
            f"/api/owner/salons/{salon.id}/",
            {"name": "Unlocked Upload Salon", "cover_photo": good_cover},
            format="multipart",
        )

    assert resp_ok.status_code == status.HTTP_200_OK
    assert resp_ok.data["name"] == "Unlocked Upload Salon"
    assert resp_ok.data["cover_photo_url"].startswith("/media/")
    assert events == [
        ("save_uploaded_media", baseline_savepoints),
        ("select_for_update", baseline_savepoints + 1),
    ]


@pytest.mark.django_db
def test_owner_staff_link_by_email_with_blank_optional_user_fields(auth_client):
    fx = _setup_portal_fixture("lnkblk")
    salon = fx["salon"]
    own_client = auth_client(fx["owner"])

    existing_staff = _make_user(
        email="lnkblk-existing@bookmylook.az",
        phone="+994507710011",
        full_name="Existing Staff One",
        role=User.Role.STAFF,
    )
    resp = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "email": existing_staff.email,
            "full_name": "",
            "phone": "",
            "password": "",
            "specialization": "Barber",
        },
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.data["user_id"] == existing_staff.id
    assert resp.data["specialization"] == "Barber"

    # Whitespace-only or null create fields also fall through to email lookup
    existing_staff_2 = _make_user(
        email="lnkblk-existing2@bookmylook.az",
        phone="+994507710022",
        full_name="Existing Staff Two",
        role=User.Role.STAFF,
    )
    resp_ws = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "email": existing_staff_2.email,
            "full_name": "   ",
            "phone": "  ",
            "password": "",
            "specialization": "Stylist",
        },
        format="json",
    )
    assert resp_ws.status_code == status.HTTP_201_CREATED
    assert resp_ws.data["user_id"] == existing_staff_2.id

    existing_staff_3 = _make_user(
        email="lnkblk-existing3@bookmylook.az",
        phone="+994507710033",
        full_name="Existing Staff Three",
        role=User.Role.STAFF,
    )
    resp_null = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "email": existing_staff_3.email,
            "full_name": None,
            "phone": None,
            "password": None,
            "specialization": "Colorist",
        },
        format="json",
    )
    assert resp_null.status_code == status.HTTP_201_CREATED
    assert resp_null.data["user_id"] == existing_staff_3.id

    # Non-blank partial creation payload still validates missing fields with 400
    partial_resp = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "email": "lnkblk-partial@bookmylook.az",
            "full_name": "Partial Staff",
            "phone": "",
            "password": "",
        },
        format="json",
    )
    assert partial_resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_portal_optional_text_fields_accept_null_json_values(
    auth_client, tmp_path, settings
):
    settings.STORAGES = LOCAL_STORAGES
    settings.MEDIA_ROOT = tmp_path
    settings.MEDIA_URL = "/media/"

    fx = _setup_portal_fixture("nlprt")
    salon = fx["salon"]
    own_client = auth_client(fx["owner"])
    s1_client = auth_client(fx["staff_u1"])
    d1 = timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=3)

    # StaffTimeOffCreateSerializer.reason = null
    to_resp = s1_client.post(
        "/api/staff/time-off/",
        {
            "start_datetime": _baku_dt(d1, 12, 0).isoformat(),
            "end_datetime": _baku_dt(d1, 13, 0).isoformat(),
            "type": "LUNCH",
            "reason": None,
        },
        format="json",
    )
    assert to_resp.status_code == status.HTTP_201_CREATED
    assert to_resp.data["reason"] == ""

    # StaffPortfolioPhotoCreateSerializer.caption = null
    port_resp = s1_client.post(
        "/api/staff/portfolio-photos/",
        {
            "image_url": "https://cdn.example.com/portfolio/null-cap.jpg",
            "caption": None,
        },
        format="json",
    )
    assert port_resp.status_code == status.HTTP_201_CREATED
    assert port_resp.data["caption"] == ""

    # StaffPortfolioPhotoCreateSerializer with image_url = null and no image -> 400 error
    port_missing = s1_client.post(
        "/api/staff/portfolio-photos/",
        {"image_url": None, "caption": None},
        format="json",
    )
    assert port_missing.status_code == status.HTTP_400_BAD_REQUEST
    assert "image_url" in port_missing.data

    # OwnerSalonWriteSerializer optional text/URL fields = null on POST and PATCH
    new_salon = own_client.post(
        "/api/owner/salons/",
        {
            "name": "Null Field Salon",
            "description": None,
            "gender_type": "UNISEX",
            "address": "Nizami St 99",
            "city": "Baku",
            "latitude": "40.371200",
            "longitude": "49.836400",
            "phone": "+994124009988",
            "email": "nullsalon@bookmylook.az",
            "tax_id": "TAX-NLPRT-NEW",
            "registration_certificate_url": None,
            "cover_photo_url": None,
        },
        format="json",
    )
    assert new_salon.status_code == status.HTTP_201_CREATED
    assert new_salon.data["description"] == ""
    assert new_salon.data["registration_certificate_url"] == ""
    assert new_salon.data["cover_photo_url"] == ""

    patch_salon = own_client.patch(
        f"/api/owner/salons/{new_salon.data['id']}/",
        {
            "description": None,
            "registration_certificate_url": None,
            "cover_photo_url": None,
        },
        format="json",
    )
    assert patch_salon.status_code == status.HTTP_200_OK
    assert patch_salon.data["description"] == ""

    # SalonPhotoUploadSerializer.image_url = null (without image -> 400 BusinessRuleError)
    photo_missing = own_client.post(
        f"/api/owner/salons/{salon.id}/photos/",
        {"image_url": None},
        format="json",
    )
    assert photo_missing.status_code == status.HTTP_400_BAD_REQUEST
    assert "image_url" in photo_missing.data

    # OwnerServiceWriteSerializer.description = null on POST and PATCH
    svc_resp = own_client.post(
        f"/api/owner/salons/{salon.id}/services/",
        {
            "category_id": fx["category"].id,
            "name": "Null Desc Service",
            "description": None,
            "price": "50.00",
            "duration_minutes": 45,
        },
        format="json",
    )
    assert svc_resp.status_code == status.HTTP_201_CREATED
    assert svc_resp.data["description"] == ""

    svc_patch = own_client.patch(
        f"/api/owner/salons/{salon.id}/services/{svc_resp.data['id']}/",
        {"description": None},
        format="json",
    )
    assert svc_patch.status_code == status.HTTP_200_OK
    assert svc_patch.data["description"] == ""

    # OwnerStaffCreateSerializer & OwnerStaffUpdateSerializer specialization/bio = null
    staff_resp = own_client.post(
        f"/api/owner/salons/{salon.id}/staff/",
        {
            "full_name": "Null Bio Staff",
            "email": "nlprt-staff@bookmylook.az",
            "phone": "+994507720044",
            "password": "Password123!",
            "specialization": None,
            "bio": None,
        },
        format="json",
    )
    assert staff_resp.status_code == status.HTTP_201_CREATED
    assert staff_resp.data["specialization"] == ""
    assert staff_resp.data["bio"] == ""

    staff_patch = own_client.patch(
        f"/api/owner/salons/{salon.id}/staff/{staff_resp.data['id']}/",
        {"specialization": None, "bio": None},
        format="json",
    )
    assert staff_patch.status_code == status.HTTP_200_OK
    assert staff_patch.data["specialization"] == ""
    assert staff_patch.data["bio"] == ""

