import re
import threading
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib import admin
from django.db import IntegrityError, connections, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from bookings.models import Appointment, AppointmentService, InSalonPayment
from bookings.services import (
    cancel_appointment,
    compute_available_slots,
    create_appointment,
    get_voucher_data,
    reschedule_appointment,
)
from config.exceptions import BusinessRuleError, ConflictError, ForbiddenActionError
from salons.models import (
    Salon,
    SalonOperatingHour,
    Service,
    ServiceCategory,
    StaffProfile,
    StaffService,
    StaffShift,
    StaffTimeOff,
)

BAKU_TZ = ZoneInfo("Asia/Baku")


def _phone_digits(prefix: str) -> str:
    val = abs(hash(prefix)) % 90000 + 10000
    return str(val)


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
    name: str = "Baku Glow Studio",
    tax_id: str = "TAX-BKG-1",
    salon_status: str = Salon.Status.APPROVED,
) -> Salon:
    return Salon.objects.create(
        owner=owner,
        name=name,
        description="Premium salon",
        gender_type=Salon.GenderType.UNISEX,
        address="Nizami St 42",
        city="Baku",
        latitude=Decimal("40.371200"),
        longitude=Decimal("49.836400"),
        phone="+994124001122",
        email=f"{tax_id.lower()}@bookmylook.az",
        tax_id=tax_id,
        status=salon_status,
    )


def _future_date(days_ahead: int = 3) -> date:
    return timezone.now().astimezone(BAKU_TZ).date() + timedelta(days=days_ahead)


def _baku_dt(target_date: date, hour: int, minute: int = 0) -> datetime:
    return datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        hour,
        minute,
        tzinfo=BAKU_TZ,
    )


def _setup_booking_fixture(prefix: str = "fx"):
    digits = _phone_digits(prefix)
    owner = _make_user(
        email=f"{prefix}-owner@bookmylook.az",
        phone=f"+99450{digits}01",
        full_name="Owner User",
        role=User.Role.OWNER,
    )
    customer = _make_user(
        email=f"{prefix}-cust@bookmylook.az",
        phone=f"+99450{digits}02",
        full_name="Customer One",
        role=User.Role.CUSTOMER,
    )
    other_customer = _make_user(
        email=f"{prefix}-cust2@bookmylook.az",
        phone=f"+99450{digits}03",
        full_name="Customer Two",
        role=User.Role.CUSTOMER,
    )
    staff_u1 = _make_user(
        email=f"{prefix}-stf1@bookmylook.az",
        phone=f"+99450{digits}04",
        full_name="Aysel Stylist",
        role=User.Role.STAFF,
    )
    staff_u2 = _make_user(
        email=f"{prefix}-stf2@bookmylook.az",
        phone=f"+99450{digits}05",
        full_name="Murad Barber",
        role=User.Role.STAFF,
    )
    salon = _make_salon(owner=owner, name=f"Salon {prefix}", tax_id=f"TAX-{prefix.upper()}")
    category = ServiceCategory.objects.create(name=f"Cat-{prefix}", is_active=True)

    svc_cut = Service.objects.create(
        salon=salon,
        category=category,
        name="Precision Haircut",
        price=Decimal("30.00"),
        duration_minutes=30,
        is_active=True,
    )
    svc_color = Service.objects.create(
        salon=salon,
        category=category,
        name="Color & Blowdry",
        price=Decimal("55.00"),
        duration_minutes=45,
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

    # staff1 can do both services; staff2 can only do svc_cut
    StaffService.objects.create(staff=staff1, service=svc_cut)
    StaffService.objects.create(staff=staff1, service=svc_color)
    StaffService.objects.create(staff=staff2, service=svc_cut)

    target_date = _future_date(3)
    dow = target_date.weekday()
    SalonOperatingHour.objects.create(
        salon=salon,
        day_of_week=dow,
        open_time=time(9, 0),
        close_time=time(18, 0),
        is_closed=False,
    )
    StaffShift.objects.create(
        staff=staff1,
        day_of_week=dow,
        start_time=time(9, 0),
        end_time=time(18, 0),
    )
    StaffShift.objects.create(
        staff=staff2,
        day_of_week=dow,
        start_time=time(9, 0),
        end_time=time(18, 0),
    )
    return {
        "owner": owner,
        "customer": customer,
        "other_customer": other_customer,
        "salon": salon,
        "category": category,
        "svc_cut": svc_cut,
        "svc_color": svc_color,
        "staff1": staff1,
        "staff2": staff2,
        "target_date": target_date,
    }


@pytest.mark.django_db
def test_bookings_models_tables_constraints_and_admin_registration(client):
    expected_tables = {
        Appointment: "appointments",
        AppointmentService: "appointment_services",
        InSalonPayment: "in_salon_payments",
    }
    for model_cls, table_name in expected_tables.items():
        assert model_cls._meta.db_table == table_name
        assert model_cls in admin.site._registry

    data = _setup_booking_fixture("mod")
    start_dt = _baku_dt(data["target_date"], 10, 0)
    end_dt = start_dt + timedelta(minutes=30)

    appt = Appointment.objects.create(
        customer=data["customer"],
        salon=data["salon"],
        staff=data["staff1"],
        confirmation_code="BML-MOD001",
        start_datetime=start_dt,
        end_datetime=end_dt,
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    assert appt.cancellation_reason is None
    assert appt.cancelled_at is None

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Appointment.objects.create(
                customer=data["customer"],
                salon=data["salon"],
                staff=data["staff1"],
                confirmation_code="BML-MOD001",
                start_datetime=start_dt + timedelta(hours=1),
                end_datetime=end_dt + timedelta(hours=1),
                status=Appointment.Status.CONFIRMED,
                any_staff_requested=False,
                total_duration_minutes=30,
                estimated_total_price=Decimal("30.00"),
            )

    payment = InSalonPayment.objects.create(
        appointment=appt,
        amount=Decimal("30.00"),
    )
    assert payment.method == InSalonPayment.Method.CASH
    assert payment.status == InSalonPayment.Status.UNPAID
    assert payment.paid_at is None

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            InSalonPayment.objects.create(appointment=appt, amount=Decimal("30.00"))

    admin_user = User.objects.create_superuser(
        email="bkg-admin@bookmylook.az",
        full_name="Booking Admin",
        phone="+994509990011",
        password="Password123!",
    )
    client.force_login(admin_user)
    for model_cls in expected_tables:
        changelist_url = f"/admin/bookings/{model_cls._meta.model_name}/"
        assert client.get(changelist_url).status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_slots_closed_day_operating_bounds_and_multi_service_qualification(api_client):
    data = _setup_booking_fixture("slt1")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    svc_color = data["svc_color"]
    staff1 = data["staff1"]
    staff2 = data["staff2"]
    target_date = data["target_date"]

    # Closed weekday returns []
    closed_date = target_date + timedelta(days=1)
    SalonOperatingHour.objects.create(
        salon=salon,
        day_of_week=closed_date.weekday(),
        open_time=time(9, 0),
        close_time=time(18, 0),
        is_closed=True,
    )
    resp_closed = api_client.get(
        f"/api/salons/{salon.id}/slots/",
        {"date": closed_date.isoformat(), "service_ids": f"{svc_cut.id}"},
    )
    assert resp_closed.status_code == status.HTTP_200_OK
    assert resp_closed.data == []

    # Narrow operating hours to 09:00-11:30 for clean boundary assertions
    op = SalonOperatingHour.objects.get(salon=salon, day_of_week=target_date.weekday())
    op.open_time = time(9, 0)
    op.close_time = time(11, 30)
    op.save()

    # Single service (30 min): both staff1 and staff2 are qualified
    resp_single = api_client.get(
        f"/api/salons/{salon.id}/slots/",
        {"date": target_date.isoformat(), "service_ids": f"{svc_cut.id}"},
    )
    assert resp_single.status_code == status.HTTP_200_OK
    assert len(resp_single.data) == 9
    assert resp_single.data[0]["available_staff_ids"] == sorted([staff1.id, staff2.id])
    last_start = datetime.fromisoformat(resp_single.data[-1]["start_datetime"])
    assert last_start.astimezone(BAKU_TZ).time() == time(11, 0)

    # Multi-service (30 + 45 = 75 min): only staff1 qualified for BOTH
    resp_multi = api_client.get(
        f"/api/salons/{salon.id}/slots/",
        {"date": target_date.isoformat(), "service_ids": f"{svc_cut.id},{svc_color.id}"},
    )
    assert resp_multi.status_code == status.HTTP_200_OK
    starts = [
        datetime.fromisoformat(slot["start_datetime"]).astimezone(BAKU_TZ).time()
        for slot in resp_multi.data
    ]
    assert starts == [
        time(9, 0),
        time(9, 15),
        time(9, 30),
        time(9, 45),
        time(10, 0),
        time(10, 15),
    ]
    for slot in resp_multi.data:
        assert slot["available_staff_ids"] == [staff1.id]

    # Filtering by staff2 (unqualified for svc_color) returns []
    resp_unqual = api_client.get(
        f"/api/salons/{salon.id}/slots/",
        {
            "date": target_date.isoformat(),
            "service_ids": f"{svc_cut.id},{svc_color.id}",
            "staff_id": staff2.id,
        },
    )
    assert resp_unqual.status_code == status.HTTP_200_OK
    assert resp_unqual.data == []


@pytest.mark.django_db
def test_slots_subtracts_shifts_time_off_and_active_appointments_only(api_client):
    data = _setup_booking_fixture("slt2")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    staff1 = data["staff1"]
    staff2 = data["staff2"]
    target_date = data["target_date"]

    op = SalonOperatingHour.objects.get(salon=salon, day_of_week=target_date.weekday())
    op.open_time = time(9, 0)
    op.close_time = time(13, 0)
    op.save()

    shift1 = StaffShift.objects.get(staff=staff1, day_of_week=target_date.weekday())
    shift1.start_time = time(10, 0)
    shift1.end_time = time(13, 0)
    shift1.save()

    shift2 = StaffShift.objects.get(staff=staff2, day_of_week=target_date.weekday())
    shift2.start_time = time(9, 0)
    shift2.end_time = time(11, 0)
    shift2.save()

    StaffTimeOff.objects.create(
        staff=staff1,
        start_datetime=_baku_dt(target_date, 11, 0),
        end_datetime=_baku_dt(target_date, 12, 0),
        type=StaffTimeOff.Type.LUNCH,
    )
    StaffTimeOff.objects.create(
        staff=staff2,
        start_datetime=_baku_dt(target_date, 9, 30),
        end_datetime=_baku_dt(target_date, 10, 0),
        type=StaffTimeOff.Type.BREAK,
    )

    Appointment.objects.create(
        customer=data["customer"],
        salon=salon,
        staff=staff1,
        confirmation_code="BML-ACT001",
        start_datetime=_baku_dt(target_date, 12, 0),
        end_datetime=_baku_dt(target_date, 12, 30),
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    Appointment.objects.create(
        customer=data["customer"],
        salon=salon,
        staff=staff1,
        confirmation_code="BML-CAN001",
        start_datetime=_baku_dt(target_date, 10, 0),
        end_datetime=_baku_dt(target_date, 10, 30),
        status=Appointment.Status.CANCELLED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    Appointment.objects.create(
        customer=data["customer"],
        salon=salon,
        staff=staff1,
        confirmation_code="BML-NOS001",
        start_datetime=_baku_dt(target_date, 10, 0),
        end_datetime=_baku_dt(target_date, 10, 30),
        status=Appointment.Status.NO_SHOW,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )

    Appointment.objects.create(
        customer=data["customer"],
        salon=salon,
        staff=staff2,
        confirmation_code="BML-PEN001",
        start_datetime=_baku_dt(target_date, 10, 0),
        end_datetime=_baku_dt(target_date, 10, 30),
        status=Appointment.Status.PENDING,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    Appointment.objects.create(
        customer=data["customer"],
        salon=salon,
        staff=staff2,
        confirmation_code="BML-INP001",
        start_datetime=_baku_dt(target_date, 10, 30),
        end_datetime=_baku_dt(target_date, 11, 0),
        status=Appointment.Status.IN_PROGRESS,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )

    slots = compute_available_slots(salon.id, target_date, [svc_cut.id])
    slot_map = {
        slot["start_datetime"].astimezone(BAKU_TZ).time(): slot["available_staff_ids"]
        for slot in slots
    }

    assert slot_map[time(9, 0)] == [staff2.id]
    assert time(9, 15) not in slot_map
    assert time(9, 30) not in slot_map
    assert slot_map[time(10, 0)] == [staff1.id]
    assert slot_map[time(10, 30)] == [staff1.id]
    assert time(11, 0) not in slot_map
    assert time(11, 45) not in slot_map
    assert time(12, 0) not in slot_map
    assert slot_map[time(12, 30)] == [staff1.id]


@pytest.mark.django_db
def test_slots_validation_errors_and_salon_visibility(api_client):
    data = _setup_booking_fixture("slt3")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    target_date = data["target_date"]

    other_owner = _make_user(
        email="other-slt-own@bookmylook.az", phone="+994508880011", role=User.Role.OWNER
    )
    other_salon = _make_salon(
        owner=other_owner, name="Other Approved", tax_id="TAX-OTH-SLT1", salon_status="APPROVED"
    )
    other_svc = Service.objects.create(
        salon=other_salon,
        category=data["category"],
        name="Other Salon Service",
        price=Decimal("40.00"),
        duration_minutes=30,
        is_active=True,
    )
    inactive_svc = Service.objects.create(
        salon=salon,
        category=data["category"],
        name="Inactive Service",
        price=Decimal("20.00"),
        duration_minutes=30,
        is_active=False,
    )
    pending_salon = _make_salon(
        owner=other_owner, name="Pending Salon", tax_id="TAX-PEN-SLT", salon_status="PENDING"
    )

    assert (
        api_client.get(
            f"/api/salons/{pending_salon.id}/slots/",
            {"date": target_date.isoformat(), "service_ids": str(svc_cut.id)},
        ).status_code
        == status.HTTP_404_NOT_FOUND
    )

    yesterday = timezone.now().astimezone(BAKU_TZ).date() - timedelta(days=1)
    assert (
        api_client.get(
            f"/api/salons/{salon.id}/slots/",
            {"date": yesterday.isoformat(), "service_ids": str(svc_cut.id)},
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    assert (
        api_client.get(
            f"/api/salons/{salon.id}/slots/",
            {"date": "not-a-date", "service_ids": str(svc_cut.id)},
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    for bad_services in ["", "abc", "1,abc", "0", str(other_svc.id), str(inactive_svc.id)]:
        resp = api_client.get(
            f"/api/salons/{salon.id}/slots/",
            {"date": target_date.isoformat(), "service_ids": bad_services},
        )
        assert resp.status_code == status.HTTP_400_BAD_REQUEST

    assert (
        api_client.get(
            f"/api/salons/{salon.id}/slots/",
            {"date": target_date.isoformat(), "service_ids": str(svc_cut.id), "staff_id": "abc"},
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    today_baku = timezone.now().astimezone(BAKU_TZ).date()
    SalonOperatingHour.objects.update_or_create(
        salon=salon,
        day_of_week=today_baku.weekday(),
        defaults={"open_time": time(0, 0), "close_time": time(23, 59), "is_closed": False},
    )
    StaffShift.objects.get_or_create(
        staff=data["staff1"],
        day_of_week=today_baku.weekday(),
        defaults={"start_time": time(0, 0), "end_time": time(23, 59)},
    )
    today_slots = compute_available_slots(
        salon.id, today_baku, [svc_cut.id], staff_id=data["staff1"].id
    )
    now_utc = timezone.now()
    for slot in today_slots:
        assert slot["start_datetime"] > now_utc


@pytest.mark.django_db
def test_create_appointment_snapshots_payment_overlap_and_list_filter(api_client, auth_client):
    data = _setup_booking_fixture("crt")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    svc_color = data["svc_color"]
    staff1 = data["staff1"]
    customer = data["customer"]
    target_date = data["target_date"]
    start_dt = _baku_dt(target_date, 10, 0)

    assert api_client.get("/api/appointments/").status_code == status.HTTP_401_UNAUTHORIZED
    assert (
        api_client.post(
            "/api/appointments/",
            {
                "salon_id": salon.id,
                "service_ids": [svc_cut.id],
                "start_datetime": start_dt.isoformat(),
            },
            format="json",
        ).status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert (
        auth_client(data["owner"]).get("/api/appointments/").status_code
        == status.HTTP_403_FORBIDDEN
    )

    cust_client = auth_client(customer)
    resp = cust_client.post(
        "/api/appointments/",
        {
            "salon_id": salon.id,
            "service_ids": [svc_cut.id, svc_color.id],
            "start_datetime": start_dt.isoformat(),
            "customer_note": "Please keep fringe light",
        },
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED
    body = resp.data
    assert body["status"] == Appointment.Status.CONFIRMED
    assert re.match(r"^BML-[A-Z0-9]{6}$", body["confirmation_code"])
    assert body["any_staff_requested"] is True
    assert body["staff_id"] == staff1.id
    assert body["total_duration_minutes"] == 75
    assert Decimal(body["estimated_total_price"]) == Decimal("85.00")
    assert body["payment"]["amount"] == "85.00"
    assert body["payment"]["method"] == InSalonPayment.Method.CASH
    assert body["payment"]["status"] == InSalonPayment.Status.UNPAID
    assert body["payment"]["paid_at"] is None
    assert len(body["appointment_services"]) == 2

    # Mutate Service price & duration; snapshots MUST remain immutable
    svc_cut.price = Decimal("99.00")
    svc_cut.duration_minutes = 90
    svc_cut.save()

    appt = Appointment.objects.get(pk=body["id"])
    assert appt.estimated_total_price == Decimal("85.00")
    assert appt.total_duration_minutes == 75
    assert appt.payment.amount == Decimal("85.00")
    snap_cut = appt.appointment_services.get(service=svc_cut)
    assert snap_cut.price_at_booking == Decimal("30.00")
    assert snap_cut.duration_at_booking == 30

    # Overlapping slot -> 409 Conflict
    overlap_resp = cust_client.post(
        "/api/appointments/",
        {
            "salon_id": salon.id,
            "service_ids": [svc_cut.id, svc_color.id],
            "start_datetime": _baku_dt(target_date, 10, 30).isoformat(),
        },
        format="json",
    )
    assert overlap_resp.status_code == status.HTTP_409_CONFLICT

    # Unqualified explicit staff_id -> 400 Bad Request
    bad_staff_resp = cust_client.post(
        "/api/appointments/",
        {
            "salon_id": salon.id,
            "service_ids": [svc_cut.id, svc_color.id],
            "start_datetime": _baku_dt(target_date, 14, 0).isoformat(),
            "staff_id": data["staff2"].id,
        },
        format="json",
    )
    assert bad_staff_resp.status_code == status.HTTP_400_BAD_REQUEST

    # Past start_datetime -> 400 Bad Request
    past_resp = cust_client.post(
        "/api/appointments/",
        {
            "salon_id": salon.id,
            "service_ids": [svc_cut.id],
            "start_datetime": (timezone.now() - timedelta(hours=2)).isoformat(),
        },
        format="json",
    )
    assert past_resp.status_code == status.HTTP_400_BAD_REQUEST

    # Confirmation code collision retry succeeds
    with patch(
        "bookings.services._generate_confirmation_code",
        side_effect=[appt.confirmation_code, "BML-RETRY1"],
    ):
        retry_appt = create_appointment(
            customer=customer,
            salon_id=salon.id,
            service_ids=[svc_cut.id],
            start_datetime=_baku_dt(target_date, 15, 0),
            staff_id=data["staff2"].id,
        )
        assert retry_appt.confirmation_code == "BML-RETRY1"

    # List & filter by status + detail ownership
    list_resp = cust_client.get("/api/appointments/", {"status": "CONFIRMED"})
    assert list_resp.status_code == status.HTTP_200_OK
    assert len(list_resp.data["results"]) == 2

    empty_resp = cust_client.get("/api/appointments/", {"status": "CANCELLED"})
    assert empty_resp.status_code == status.HTTP_200_OK
    assert empty_resp.data["results"] == []

    bad_status_resp = cust_client.get("/api/appointments/", {"status": "NOT_A_STATUS"})
    assert bad_status_resp.status_code == status.HTTP_400_BAD_REQUEST

    detail_resp = cust_client.get(f"/api/appointments/{appt.id}/")
    assert detail_resp.status_code == status.HTTP_200_OK
    assert detail_resp.data["confirmation_code"] == appt.confirmation_code
    assert (
        auth_client(data["other_customer"]).get(f"/api/appointments/{appt.id}/").status_code
        == status.HTTP_403_FORBIDDEN
    )


@pytest.mark.django_db(transaction=True)
def test_concurrent_fixed_staff_booking_prevents_double_booking():
    data = _setup_booking_fixture("conc1")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    staff1 = data["staff1"]
    target_date = data["target_date"]
    slot_start = _baku_dt(target_date, 11, 0)

    users = [data["customer"], data["other_customer"]]
    barrier = threading.Barrier(2)
    results: list[int] = []
    lock = threading.Lock()

    def _book(user: User):
        try:
            client = APIClient()
            client.force_authenticate(user=user)
            barrier.wait(timeout=10)
            resp = client.post(
                "/api/appointments/",
                {
                    "salon_id": salon.id,
                    "service_ids": [svc_cut.id],
                    "start_datetime": slot_start.isoformat(),
                    "staff_id": staff1.id,
                },
                format="json",
            )
            with lock:
                results.append(resp.status_code)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=_book, args=(u,)) for u in users]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert sorted(results) == [status.HTTP_201_CREATED, status.HTTP_409_CONFLICT]
    assert (
        Appointment.objects.filter(
            salon=salon,
            staff=staff1,
            start_datetime=slot_start,
            status=Appointment.Status.CONFIRMED,
        ).count()
        == 1
    )
    assert InSalonPayment.objects.filter(appointment__salon=salon).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_any_staff_requested_deterministic_lock_single_and_multi_staff():
    data = _setup_booking_fixture("conc2")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    svc_color = data["svc_color"]
    staff1 = data["staff1"]
    staff2 = data["staff2"]
    target_date = data["target_date"]

    def _book_any(
        user: User,
        start_dt: datetime,
        svc_ids: list[int],
        barrier: threading.Barrier,
        out: list,
        lock: threading.Lock,
    ):
        try:
            client = APIClient()
            client.force_authenticate(user=user)
            barrier.wait(timeout=10)
            resp = client.post(
                "/api/appointments/",
                {
                    "salon_id": salon.id,
                    "service_ids": svc_ids,
                    "start_datetime": start_dt.isoformat(),
                },
                format="json",
            )
            with lock:
                out.append((resp.status_code, resp.data.get("staff_id")))
        finally:
            connections.close_all()

    # Scenario A: 1 qualified stylist (staff1 only for svc_cut + svc_color)
    slot_single_staff = _baku_dt(target_date, 13, 0)
    barrier_a = threading.Barrier(2)
    lock_a = threading.Lock()
    pairs_a: list[tuple[int, int | None]] = []
    threads_a = [
        threading.Thread(
            target=_book_any,
            args=(u, slot_single_staff, [svc_cut.id, svc_color.id], barrier_a, pairs_a, lock_a),
        )
        for u in (data["customer"], data["other_customer"])
    ]
    for t in threads_a:
        t.start()
    for t in threads_a:
        t.join(timeout=15)

    assert sorted(code for code, _ in pairs_a) == [
        status.HTTP_201_CREATED,
        status.HTTP_409_CONFLICT,
    ]
    assert (
        Appointment.objects.filter(
            salon=salon,
            start_datetime=slot_single_staff,
            status=Appointment.Status.CONFIRMED,
        ).count()
        == 1
    )

    # Scenario B: 2 qualified stylists (both staff1 and staff2 qualified for svc_cut)
    slot_two_staff = _baku_dt(target_date, 15, 0)
    barrier_b = threading.Barrier(2)
    lock_b = threading.Lock()
    pairs_b: list[tuple[int, int | None]] = []
    threads_b = [
        threading.Thread(
            target=_book_any,
            args=(u, slot_two_staff, [svc_cut.id], barrier_b, pairs_b, lock_b),
        )
        for u in (data["customer"], data["other_customer"])
    ]
    for t in threads_b:
        t.start()
    for t in threads_b:
        t.join(timeout=15)

    assert sorted(code for code, _ in pairs_b) == [
        status.HTTP_201_CREATED,
        status.HTTP_201_CREATED,
    ]
    assigned_staff_ids = sorted(sid for _, sid in pairs_b if sid is not None)
    assert assigned_staff_ids == sorted([staff1.id, staff2.id])


@pytest.mark.django_db
def test_voucher_endpoint_returns_itemized_voucher_and_enforces_ownership(auth_client):
    data = _setup_booking_fixture("vch")
    start_dt = _baku_dt(data["target_date"], 10, 0)
    appt = create_appointment(
        customer=data["customer"],
        salon_id=data["salon"].id,
        service_ids=[data["svc_cut"].id, data["svc_color"].id],
        start_datetime=start_dt,
        customer_note="Window seat if possible",
    )

    resp = auth_client(data["customer"]).get(f"/api/appointments/{appt.id}/voucher/")
    assert resp.status_code == status.HTTP_200_OK
    v = resp.data
    assert v["appointment_id"] == appt.id
    assert v["confirmation_code"] == appt.confirmation_code
    assert v["status"] == Appointment.Status.CONFIRMED
    assert v["total_duration_minutes"] == 75
    assert Decimal(v["estimated_total_price"]) == Decimal("85.00")
    assert v["salon"]["id"] == data["salon"].id
    assert v["salon"]["name"] == data["salon"].name
    assert v["staff"]["id"] == data["staff1"].id
    assert len(v["appointment_services"]) == 2
    assert v["payment"]["amount"] == "85.00"
    assert v["payment"]["method"] == InSalonPayment.Method.CASH
    assert v["payment"]["status"] == InSalonPayment.Status.UNPAID
    assert v["payment"]["paid_at"] is None

    voucher_dict = get_voucher_data(data["customer"], appt.id)
    assert voucher_dict["confirmation_code"] == appt.confirmation_code

    forbidden = auth_client(data["other_customer"]).get(f"/api/appointments/{appt.id}/voucher/")
    assert forbidden.status_code == status.HTTP_403_FORBIDDEN

    with pytest.raises(ForbiddenActionError):
        get_voucher_data(data["other_customer"], appt.id)


@pytest.mark.django_db
def test_reschedule_and_cancel_policies_cutoffs_and_reassignment(auth_client):
    data = _setup_booking_fixture("rsc")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    staff1 = data["staff1"]
    staff2 = data["staff2"]
    customer = data["customer"]
    target_date = data["target_date"]

    appt = create_appointment(
        customer=customer,
        salon_id=salon.id,
        service_ids=[svc_cut.id],
        start_datetime=_baku_dt(target_date, 10, 0),
    )
    assert appt.any_staff_requested is True
    assert appt.staff_id == staff1.id

    # Mutate catalog price/duration after booking
    svc_cut.price = Decimal("60.00")
    svc_cut.duration_minutes = 60
    svc_cut.save()

    # Block staff1 at 14:00 so reschedule must reassign to staff2
    Appointment.objects.create(
        customer=data["other_customer"],
        salon=salon,
        staff=staff1,
        confirmation_code="BML-BLK140",
        start_datetime=_baku_dt(target_date, 14, 0),
        end_datetime=_baku_dt(target_date, 14, 30),
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )

    cust_client = auth_client(customer)
    new_start = _baku_dt(target_date, 14, 0)
    res_resp = cust_client.post(
        f"/api/appointments/{appt.id}/reschedule/",
        {"new_start_datetime": new_start.isoformat()},
        format="json",
    )
    assert res_resp.status_code == status.HTTP_200_OK
    assert res_resp.data["staff_id"] == staff2.id
    assert res_resp.data["total_duration_minutes"] == 30
    assert Decimal(res_resp.data["estimated_total_price"]) == Decimal("30.00")
    assert res_resp.data["payment"]["amount"] == "30.00"
    appt.refresh_from_db()
    assert appt.end_datetime == new_start + timedelta(minutes=30)
    assert appt.appointment_services.get(service=svc_cut).price_at_booking == Decimal("30.00")

    # Reschedule when all qualified stylists are busy -> 409 Conflict
    Appointment.objects.create(
        customer=data["other_customer"],
        salon=salon,
        staff=staff1,
        confirmation_code="BML-BLK170",
        start_datetime=_baku_dt(target_date, 17, 0),
        end_datetime=_baku_dt(target_date, 17, 30),
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    Appointment.objects.create(
        customer=data["other_customer"],
        salon=salon,
        staff=staff2,
        confirmation_code="BML-BLK171",
        start_datetime=_baku_dt(target_date, 17, 0),
        end_datetime=_baku_dt(target_date, 17, 30),
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    with pytest.raises(ConflictError):
        reschedule_appointment(customer, appt.id, _baku_dt(target_date, 17, 0))

    # Another customer cannot reschedule or cancel -> 403
    other_client = auth_client(data["other_customer"])
    assert (
        other_client.post(
            f"/api/appointments/{appt.id}/reschedule/",
            {"new_start_datetime": _baku_dt(target_date, 16, 0).isoformat()},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        other_client.post(
            f"/api/appointments/{appt.id}/cancel/",
            {"cancellation_reason": "Hijack"},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )

    # Cancel appointment >= 2h before start
    cancel_resp = cust_client.post(
        f"/api/appointments/{appt.id}/cancel/",
        {"cancellation_reason": "Plans changed"},
        format="json",
    )
    assert cancel_resp.status_code == status.HTTP_200_OK
    appt.refresh_from_db()
    assert appt.status == Appointment.Status.CANCELLED
    assert appt.cancellation_reason == "Plans changed"
    assert appt.cancelled_at is not None

    # Cancelled slot is now free again for staff2
    rebooked = create_appointment(
        customer=data["other_customer"],
        salon_id=salon.id,
        service_ids=[svc_cut.id],
        start_datetime=new_start,
        staff_id=staff2.id,
    )
    assert rebooked.staff_id == staff2.id

    # Reschedule/cancel rejected (< 2h cutoff)
    soon_start = timezone.now() + timedelta(minutes=90)
    soon_appt = Appointment.objects.create(
        customer=customer,
        salon=salon,
        staff=staff1,
        confirmation_code="BML-SOON01",
        start_datetime=soon_start,
        end_datetime=soon_start + timedelta(minutes=30),
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    assert (
        cust_client.post(
            f"/api/appointments/{soon_appt.id}/cancel/",
            {"cancellation_reason": "Too late"},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        cust_client.post(
            f"/api/appointments/{soon_appt.id}/reschedule/",
            {"new_start_datetime": _baku_dt(target_date, 16, 0).isoformat()},
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Non-editable statuses cannot be rescheduled or cancelled -> 400
    for idx, bad_status in enumerate(
        [
            Appointment.Status.IN_PROGRESS,
            Appointment.Status.COMPLETED,
            Appointment.Status.CANCELLED,
            Appointment.Status.NO_SHOW,
        ]
    ):
        blocked_appt = Appointment.objects.create(
            customer=customer,
            salon=salon,
            staff=staff1,
            confirmation_code=f"BML-BAD00{idx}",
            start_datetime=_baku_dt(target_date, 15, 0),
            end_datetime=_baku_dt(target_date, 15, 30),
            status=bad_status,
            any_staff_requested=False,
            total_duration_minutes=30,
            estimated_total_price=Decimal("30.00"),
        )
        assert (
            cust_client.post(
                f"/api/appointments/{blocked_appt.id}/cancel/",
                {"cancellation_reason": "Cannot cancel"},
                format="json",
            ).status_code
            == status.HTTP_400_BAD_REQUEST
        )
        assert (
            cust_client.post(
                f"/api/appointments/{blocked_appt.id}/reschedule/",
                {"new_start_datetime": _baku_dt(target_date, 16, 0).isoformat()},
                format="json",
            ).status_code
            == status.HTTP_400_BAD_REQUEST
        )
        with pytest.raises(BusinessRuleError):
            cancel_appointment(customer, blocked_appt.id, "Cannot cancel")
        with pytest.raises(BusinessRuleError):
            reschedule_appointment(customer, blocked_appt.id, _baku_dt(target_date, 16, 0))


@pytest.mark.django_db
def test_bookings_edge_cases_fixed_staff_reschedule_and_404s(api_client, auth_client):
    data = _setup_booking_fixture("edg")
    salon = data["salon"]
    svc_cut = data["svc_cut"]
    staff1 = data["staff1"]
    staff2 = data["staff2"]
    customer = data["customer"]
    target_date = data["target_date"]
    cust_client = auth_client(customer)

    # Missing query params / non-positive staff_id on slots -> 400
    assert (
        api_client.get(f"/api/salons/{salon.id}/slots/").status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        api_client.get(
            f"/api/salons/{salon.id}/slots/",
            {"date": target_date.isoformat()},
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        api_client.get(
            f"/api/salons/{salon.id}/slots/",
            {"date": target_date.isoformat(), "service_ids": str(svc_cut.id), "staff_id": "0"},
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Nonexistent salon & suspended salon on booking -> 404 / 400
    assert (
        cust_client.post(
            "/api/appointments/",
            {
                "salon_id": 999999,
                "service_ids": [svc_cut.id],
                "start_datetime": _baku_dt(target_date, 10, 0).isoformat(),
            },
            format="json",
        ).status_code
        == status.HTTP_404_NOT_FOUND
    )
    suspended_salon = _make_salon(
        owner=data["owner"],
        name="Suspended Studio",
        tax_id="TAX-EDG-SUS",
        salon_status=Salon.Status.SUSPENDED,
    )
    suspended_svc = Service.objects.create(
        salon=suspended_salon,
        category=data["category"],
        name="Suspended Cut",
        price=Decimal("20.00"),
        duration_minutes=30,
        is_active=True,
    )
    assert (
        cust_client.post(
            "/api/appointments/",
            {
                "salon_id": suspended_salon.id,
                "service_ids": [suspended_svc.id],
                "start_datetime": _baku_dt(target_date, 10, 0).isoformat(),
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Closed weekday & outside operating hours -> 400
    closed_date = target_date + timedelta(days=2)
    assert (
        cust_client.post(
            "/api/appointments/",
            {
                "salon_id": salon.id,
                "service_ids": [svc_cut.id],
                "start_datetime": _baku_dt(closed_date, 10, 0).isoformat(),
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )
    assert (
        cust_client.post(
            "/api/appointments/",
            {
                "salon_id": salon.id,
                "service_ids": [svc_cut.id],
                "start_datetime": _baku_dt(target_date, 20, 0).isoformat(),
            },
            format="json",
        ).status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Fixed staff appointment reschedule: keeps fixed staff, conflicts if busy, switches on request
    fixed_appt = create_appointment(
        customer=customer,
        salon_id=salon.id,
        service_ids=[svc_cut.id],
        start_datetime=datetime(
            target_date.year, target_date.month, target_date.day, 10, 0
        ),
        staff_id=staff1.id,
    )
    assert fixed_appt.any_staff_requested is False
    rescheduled_same = reschedule_appointment(
        customer, fixed_appt.id, _baku_dt(target_date, 11, 0)
    )
    assert rescheduled_same.staff_id == staff1.id

    Appointment.objects.create(
        customer=data["other_customer"],
        salon=salon,
        staff=staff1,
        confirmation_code="BML-EDG120",
        start_datetime=_baku_dt(target_date, 12, 0),
        end_datetime=_baku_dt(target_date, 12, 30),
        status=Appointment.Status.CONFIRMED,
        any_staff_requested=False,
        total_duration_minutes=30,
        estimated_total_price=Decimal("30.00"),
    )
    with pytest.raises(ConflictError):
        reschedule_appointment(customer, fixed_appt.id, _baku_dt(target_date, 12, 0))

    switched = cust_client.post(
        f"/api/appointments/{fixed_appt.id}/reschedule/",
        {
            "start_datetime": _baku_dt(target_date, 12, 0).isoformat(),
            "staff_id": staff2.id,
        },
        format="json",
    )
    assert switched.status_code == status.HTTP_200_OK
    assert switched.data["staff_id"] == staff2.id
    assert switched.data["any_staff_requested"] is False

    # Missing appointment IDs -> 404 across detail, voucher, reschedule, cancel
    for path, method in [
        ("/api/appointments/999999/", "get"),
        ("/api/appointments/999999/voucher/", "get"),
        ("/api/appointments/999999/reschedule/", "post"),
        ("/api/appointments/999999/cancel/", "post"),
    ]:
        if method == "get":
            assert cust_client.get(path).status_code == status.HTTP_404_NOT_FOUND
        else:
            payload = (
                {"new_start_datetime": _baku_dt(target_date, 16, 0).isoformat()}
                if "reschedule" in path
                else {"cancellation_reason": "Missing"}
            )
            assert (
                cust_client.post(path, payload, format="json").status_code
                == status.HTTP_404_NOT_FOUND
            )

