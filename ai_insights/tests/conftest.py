"""
Test helpers. The AI is ALWAYS faked (mocked) in tests: no internet,
no API key, no cost, and the tests give the same result every time.

NOTE FOR THE BACKEND DEVELOPER: `make_review` builds a user, salon,
appointment and review using the field names from the project's ERD.
If a model has an extra required field (or a different name), adjust
the helper below -- or replace it with the project's own factories.
"""

from datetime import timedelta
from decimal import Decimal
from itertools import count

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from ai_insights import conf

APPOINTMENT_MODEL = "bookings.Appointment"
_seq = count(1)


@pytest.fixture(autouse=True)
def ai_test_settings(settings):
    settings.AI_INSIGHTS_RUN_IN_BACKGROUND = False
    settings.GEMINI_API_KEY = "test-key"
    settings.AI_INSIGHTS_AUTO_ANALYZE = True


@pytest.fixture
def make_user(db):
    def _make(role="CUSTOMER"):
        n = next(_seq)
        return get_user_model().objects.create_user(
            email=f"ai-test-{n}@example.com",
            password="Password123!",
            full_name=f"Test User {n}",
            phone=f"+99450{n:07d}",
            role=role,
        )

    return _make


@pytest.fixture
def make_salon(db, make_user):
    def _make(name="Test Salon"):
        n = next(_seq)
        Salon = apps.get_model(conf.SALON_MODEL)
        return Salon.objects.create(
            owner=make_user("OWNER"),
            name=name,
            description="",
            gender_type="UNISEX",
            address="Test street 1",
            city="Baku",
            latitude=Decimal("40.409300"),
            longitude=Decimal("49.867100"),
            phone=f"+99412{n:07d}",
            email=f"salon{n}@example.com",
            tax_id=f"TAX{n:07d}",
            registration_certificate_url="",
            cover_photo_url="",
            status="APPROVED",
        )

    return _make


@pytest.fixture
def make_review(db, make_user, make_salon):
    def _make(rating=5, comment="Great service", salon=None):
        n = next(_seq)
        salon = salon or make_salon()
        customer = make_user("CUSTOMER")
        Appointment = apps.get_model(APPOINTMENT_MODEL)
        Review = apps.get_model(conf.REVIEW_MODEL)
        start = timezone.now() - timedelta(days=2)
        appointment = Appointment.objects.create(
            customer=customer,
            salon=salon,
            staff=None,
            confirmation_code=f"BML-T{n:05d}",
            start_datetime=start,
            end_datetime=start + timedelta(hours=1),
            status="COMPLETED",
            any_staff_requested=True,
            total_duration_minutes=60,
            estimated_total_price=Decimal("30.00"),
            customer_note="",
        )
        return Review.objects.create(
            appointment=appointment,
            customer=customer,
            salon=salon,
            staff=None,
            rating=rating,
            comment=comment,
        )

    return _make


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def admin_client(make_user):
    client = APIClient()
    client.force_authenticate(user=make_user("ADMIN"))
    return client
