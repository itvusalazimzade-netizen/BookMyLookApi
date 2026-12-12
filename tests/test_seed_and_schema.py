from io import StringIO

import pytest
from django.core.management import call_command
from rest_framework import status

from accounts.models import User
from bookings.models import Appointment, AppointmentService, InSalonPayment
from notifications.models import Notification
from reviews.models import Review
from salons.models import (
    Salon,
    SalonOperatingHour,
    SalonPhoto,
    Service,
    ServiceCategory,
    StaffProfile,
    StaffService,
    StaffShift,
)


@pytest.mark.django_db
def test_seed_data_is_idempotent_populates_all_entities_and_demo_logins_work(api_client):
    call_command("seed_data", stdout=StringIO())

    first_counts = {
        "users": User.objects.count(),
        "categories": ServiceCategory.objects.count(),
        "approved_salons": Salon.objects.filter(status=Salon.Status.APPROVED).count(),
        "pending_salons": Salon.objects.filter(status=Salon.Status.PENDING).count(),
        "hours": SalonOperatingHour.objects.count(),
        "photos": SalonPhoto.objects.count(),
        "services": Service.objects.count(),
        "staff_profiles": StaffProfile.objects.count(),
        "staff_services": StaffService.objects.count(),
        "staff_shifts": StaffShift.objects.count(),
        "appointments": Appointment.objects.count(),
        "appointment_services": AppointmentService.objects.count(),
        "payments": InSalonPayment.objects.count(),
        "reviews": Review.objects.count(),
        "notifications": Notification.objects.count(),
    }

    assert first_counts["users"] >= 4
    assert first_counts["categories"] == 6
    assert first_counts["approved_salons"] == 4
    assert first_counts["pending_salons"] == 1
    assert first_counts["hours"] >= 28
    assert first_counts["photos"] >= 4
    assert first_counts["services"] >= 4
    assert first_counts["staff_profiles"] >= 1
    assert first_counts["staff_services"] >= 1
    assert first_counts["staff_shifts"] >= 1
    assert first_counts["appointments"] >= 2
    assert first_counts["appointment_services"] >= 2
    assert first_counts["payments"] >= 2
    assert first_counts["reviews"] >= 1
    assert first_counts["notifications"] >= 1

    # Gender diversity across approved Baku salons (MEN, WOMEN, UNISEX)
    approved_genders = set(
        Salon.objects.filter(status=Salon.Status.APPROVED).values_list("gender_type", flat=True)
    )
    assert approved_genders == {
        Salon.GenderType.MEN,
        Salon.GenderType.WOMEN,
        Salon.GenderType.UNISEX,
    }

    # Re-running seed_data must be strictly idempotent
    call_command("seed_data", stdout=StringIO())
    second_counts = {
        "users": User.objects.count(),
        "categories": ServiceCategory.objects.count(),
        "approved_salons": Salon.objects.filter(status=Salon.Status.APPROVED).count(),
        "pending_salons": Salon.objects.filter(status=Salon.Status.PENDING).count(),
        "hours": SalonOperatingHour.objects.count(),
        "photos": SalonPhoto.objects.count(),
        "services": Service.objects.count(),
        "staff_profiles": StaffProfile.objects.count(),
        "staff_services": StaffService.objects.count(),
        "staff_shifts": StaffShift.objects.count(),
        "appointments": Appointment.objects.count(),
        "appointment_services": AppointmentService.objects.count(),
        "payments": InSalonPayment.objects.count(),
        "reviews": Review.objects.count(),
        "notifications": Notification.objects.count(),
    }
    assert second_counts == first_counts

    # All 4 required demo accounts authenticate via /api/auth/login/
    expected_demo_roles = {
        "customer@bookmylook.az": User.Role.CUSTOMER,
        "staff@bookmylook.az": User.Role.STAFF,
        "owner@bookmylook.az": User.Role.OWNER,
        "admin@bookmylook.az": User.Role.ADMIN,
    }
    for email, expected_role in expected_demo_roles.items():
        resp = api_client.post(
            "/api/auth/login/",
            {"email": email, "password": "Password123!"},
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK, email
        assert resp.data["user"]["role"] == expected_role
        assert "access" in resp.data


@pytest.mark.django_db
def test_spectacular_openapi_schema_validates_without_errors():
    buf = StringIO()
    call_command("spectacular", validate=True, fail_on_warn=True, stdout=buf)
    schema_text = buf.getvalue()
    assert "/api/reviews/" in schema_text
    assert "/api/notifications/" in schema_text
    assert "/api/admin/salons/" in schema_text
