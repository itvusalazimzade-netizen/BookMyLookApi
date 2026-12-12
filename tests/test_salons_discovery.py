from datetime import date, time, timedelta
from decimal import Decimal

import pytest
from django.contrib import admin
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status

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
    StaffShift,
    StaffTimeOff,
)
from salons.serializers import SalonDetailSerializer
from salons.services import (
    get_public_salon_detail,
    haversine_km,
    list_public_salons,
    toggle_favorite,
)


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
    name: str,
    tax_id: str,
    city: str = "Baku",
    gender_type: str = Salon.GenderType.UNISEX,
    latitude: str = "40.371200",
    longitude: str = "49.836400",
    salon_status: str = Salon.Status.APPROVED,
    avg_rating: str = "4.50",
    description: str = "Luxury salon in central Baku",
    address: str = "Nizami St 10",
) -> Salon:
    return Salon.objects.create(
        owner=owner,
        name=name,
        description=description,
        gender_type=gender_type,
        address=address,
        city=city,
        latitude=Decimal(latitude),
        longitude=Decimal(longitude),
        phone="+994124000000",
        email=f"{tax_id.lower()}@bookmylook.az",
        tax_id=tax_id,
        registration_certificate_url="https://cdn.example.com/cert.pdf",
        cover_photo_url="https://cdn.example.com/cover.jpg",
        status=salon_status,
        avg_rating=Decimal(avg_rating),
    )


@pytest.mark.django_db
def test_salons_models_tables_constraints_and_admin_registration(client):
    expected_tables = {
        ServiceCategory: "service_categories",
        Salon: "salons",
        SalonOperatingHour: "salon_operating_hours",
        SalonPhoto: "salon_photos",
        Service: "services",
        StaffProfile: "staff_profiles",
        StaffService: "staff_services",
        StaffPortfolioPhoto: "staff_portfolio_photos",
        StaffShift: "staff_shifts",
        StaffTimeOff: "staff_time_off",
        Favorite: "favorites",
    }
    for model_cls, table_name in expected_tables.items():
        assert model_cls._meta.db_table == table_name
        assert model_cls in admin.site._registry

    reviewed_by_field = Salon._meta.get_field("reviewed_by")
    assert reviewed_by_field.db_column == "reviewed_by"
    assert reviewed_by_field.null is True

    owner = _make_user(email="adm-own@bookmylook.az", phone="+994501110011", role=User.Role.OWNER)
    customer = _make_user(
        email="adm-cust@bookmylook.az", phone="+994501110012", role=User.Role.CUSTOMER
    )
    staff_user = _make_user(
        email="adm-stf@bookmylook.az", phone="+994501110013", role=User.Role.STAFF
    )
    salon = _make_salon(owner=owner, name="Admin Check Salon", tax_id="TAX-ADM-1")
    cat = ServiceCategory.objects.create(name="Haircuts", description="Hair", is_active=True)
    svc = Service.objects.create(
        salon=salon,
        category=cat,
        name="Classic Cut",
        description="Cut",
        gender_applicability=Service.GenderApplicability.ALL,
        price=Decimal("25.00"),
        duration_minutes=30,
        is_active=True,
    )
    staff = StaffProfile.objects.create(
        user=staff_user,
        salon=salon,
        specialization="Master Barber",
        bio="10 years",
        is_active=True,
        joined_at=date(2025, 1, 10),
    )

    SalonOperatingHour.objects.create(
        salon=salon,
        day_of_week=0,
        open_time=time(9, 0),
        close_time=time(19, 0),
        is_closed=False,
    )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            SalonOperatingHour.objects.create(
                salon=salon,
                day_of_week=0,
                open_time=time(10, 0),
                close_time=time(18, 0),
                is_closed=False,
            )

    StaffService.objects.create(staff=staff, service=svc)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            StaffService.objects.create(staff=staff, service=svc)

    Favorite.objects.create(customer=customer, salon=salon)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Favorite.objects.create(customer=customer, salon=salon)

    StaffShift.objects.create(
        staff=staff, day_of_week=0, start_time=time(9, 0), end_time=time(17, 0)
    )
    now = timezone.now()
    StaffTimeOff.objects.create(
        staff=staff,
        start_datetime=now + timedelta(hours=1),
        end_datetime=now + timedelta(hours=2),
        type=StaffTimeOff.Type.LUNCH,
        reason="Lunch",
    )

    admin_user = User.objects.create_superuser(
        email="salon-super@bookmylook.az",
        full_name="Super Admin",
        phone="+994501110099",
        password="Password123!",
    )
    client.force_login(admin_user)
    for model_cls in expected_tables:
        changelist_url = f"/admin/salons/{model_cls._meta.model_name}/"
        assert client.get(changelist_url).status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_categories_endpoint_returns_only_active_categories(api_client):
    active_hair = ServiceCategory.objects.create(
        name="Hair", description="Hair care", is_active=True
    )
    active_nails = ServiceCategory.objects.create(
        name="Nails", description="Nail care", is_active=True
    )
    ServiceCategory.objects.create(name="Deprecated", description="Hidden", is_active=False)

    response = api_client.get("/api/categories/")
    assert response.status_code == status.HTTP_200_OK
    names = [item["name"] for item in response.data["results"]]
    assert names == [active_hair.name, active_nails.name]
    assert "Deprecated" not in names


@pytest.mark.django_db
def test_public_salons_returns_only_approved_with_active_owner(api_client):
    active_owner = _make_user(
        email="active-owner@bookmylook.az", phone="+994502000001", role=User.Role.OWNER
    )
    suspended_owner = _make_user(
        email="susp-owner@bookmylook.az",
        phone="+994502000002",
        role=User.Role.OWNER,
        is_active=False,
    )

    approved = _make_salon(
        owner=active_owner, name="Visible Approved", tax_id="TAX-VIS-1", salon_status="APPROVED"
    )
    _make_salon(
        owner=active_owner, name="Pending Salon", tax_id="TAX-PEN-1", salon_status="PENDING"
    )
    _make_salon(
        owner=active_owner, name="Rejected Salon", tax_id="TAX-REJ-1", salon_status="REJECTED"
    )
    _make_salon(
        owner=active_owner,
        name="Changes Salon",
        tax_id="TAX-CHG-1",
        salon_status="CHANGES_REQUESTED",
    )
    _make_salon(
        owner=active_owner, name="Suspended Salon", tax_id="TAX-SUS-1", salon_status="SUSPENDED"
    )
    _make_salon(
        owner=suspended_owner,
        name="Suspended Owner Salon",
        tax_id="TAX-OWN-SUS",
        salon_status="APPROVED",
    )

    response = api_client.get("/api/salons/")
    assert response.status_code == status.HTTP_200_OK
    returned_ids = [item["id"] for item in response.data["results"]]
    assert returned_ids == [approved.id]


@pytest.mark.django_db
def test_public_salons_filters_search_city_gender_category_rating_price(api_client):
    owner = _make_user(email="flt-own@bookmylook.az", phone="+994503000001", role=User.Role.OWNER)
    hair_cat = ServiceCategory.objects.create(name="Hair Styling", is_active=True)
    beard_cat = ServiceCategory.objects.create(name="Beard Grooming", is_active=True)

    s1 = _make_salon(
        owner=owner,
        name="Baku Gentlemen Club",
        description="Premium fades and shaves",
        city="Baku",
        address="Tarqovi 5",
        gender_type=Salon.GenderType.MEN,
        tax_id="TAX-FLT-1",
        avg_rating="4.80",
    )
    s2 = _make_salon(
        owner=owner,
        name="Nargiz Beauty Studio",
        description="Coloring and manicure",
        city="Baku",
        address="28 May 14",
        gender_type=Salon.GenderType.WOMEN,
        tax_id="TAX-FLT-2",
        avg_rating="4.20",
    )
    s3 = _make_salon(
        owner=owner,
        name="Ganja Unisex Loft",
        description="Modern cuts for everyone",
        city="Ganja",
        address="Ataturk Ave 2",
        gender_type=Salon.GenderType.UNISEX,
        tax_id="TAX-FLT-3",
        avg_rating="3.90",
    )

    # s1 has 15 AZN and 100 AZN active services (nothing in [30, 40])
    Service.objects.create(
        salon=s1,
        category=hair_cat,
        name="Express Trim",
        price=Decimal("15.00"),
        duration_minutes=20,
    )
    Service.objects.create(
        salon=s1,
        category=beard_cat,
        name="VIP Royal Shave",
        price=Decimal("100.00"),
        duration_minutes=60,
    )
    # inactive service in [30, 40] should be ignored
    Service.objects.create(
        salon=s1,
        category=hair_cat,
        name="Hidden Cut",
        price=Decimal("35.00"),
        duration_minutes=30,
        is_active=False,
    )
    # s2 has a 35 AZN active service
    Service.objects.create(
        salon=s2, category=hair_cat, name="Blowout", price=Decimal("35.00"), duration_minutes=45
    )
    # s3 has a 25 AZN active service
    Service.objects.create(
        salon=s3, category=hair_cat, name="Unisex Cut", price=Decimal("25.00"), duration_minutes=30
    )

    # search across salon fields and active service names (never duplicates, ignores inactive)
    assert [i["id"] for i in api_client.get("/api/salons/?search=Gentlemen").data["results"]] == [
        s1.id
    ]
    assert [i["id"] for i in api_client.get("/api/salons/?search=Blowout").data["results"]] == [
        s2.id
    ]
    assert api_client.get("/api/salons/?search=Hidden").data["results"] == []

    # city (case-insensitive)
    baku_ids = {i["id"] for i in api_client.get("/api/salons/?city=baku").data["results"]}
    assert baku_ids == {s1.id, s2.id}

    # gender_type
    assert [i["id"] for i in api_client.get("/api/salons/?gender_type=WOMEN").data["results"]] == [
        s2.id
    ]

    # category_id
    assert [
        i["id"] for i in api_client.get(f"/api/salons/?category_id={beard_cat.id}").data["results"]
    ] == [s1.id]

    # min_rating
    high_rated = {i["id"] for i in api_client.get("/api/salons/?min_rating=4.5").data["results"]}
    assert high_rated == {s1.id}

    # min_price + max_price on the SAME active service row (s1 has 15 and 100, NOT 30..40)
    price_range_ids = [
        i["id"] for i in api_client.get("/api/salons/?min_price=30&max_price=40").data["results"]
    ]
    assert price_range_ids == [s2.id]

    # Invalid filter inputs return 400
    for bad_query in [
        "gender_type=INVALID",
        "category_id=abc",
        "category_id=0",
        "min_rating=notanumber",
        "min_rating=5.5",
        "min_price=abc",
        "max_price=-10",
    ]:
        bad_resp = api_client.get(f"/api/salons/?{bad_query}")
        assert bad_resp.status_code == status.HTTP_400_BAD_REQUEST, bad_query

    # Without lat/lng, distance_km is None
    no_geo = api_client.get("/api/salons/")
    assert no_geo.status_code == status.HTTP_200_OK
    assert all(item["distance_km"] is None for item in no_geo.data["results"])


def test_haversine_km_handles_identical_and_antipodal_coords():
    # Identical coordinates can produce float cos_val > 1.0 without clamping
    assert haversine_km(40.409264, 49.867092, 40.409264, 49.867092) == 0.0
    assert haversine_km(Decimal("40.371200"), Decimal("49.836400"), 40.3712, 49.8364) == 0.0

    # Antipodal points -> ~pi * R (~20015 km) without domain error
    antipodal = haversine_km(0.0, 0.0, 0.0, 180.0)
    assert 20000.0 <= antipodal <= 20030.0

    # Fountain Square Baku to 28 May Baku (~1.4 km)
    baku_short = haversine_km(40.371200, 49.836400, 40.379800, 49.848700)
    assert 1.0 <= baku_short <= 2.0


@pytest.mark.django_db
def test_public_salons_haversine_sorting_radius_and_validation(api_client):
    owner = _make_user(email="geo-own@bookmylook.az", phone="+994504000001", role=User.Role.OWNER)
    # Reference point: Fountain Square (40.371200, 49.836400)
    exact = _make_salon(
        owner=owner,
        name="Exact Spot",
        tax_id="TAX-GEO-1",
        latitude="40.371200",
        longitude="49.836400",
    )
    nearby = _make_salon(
        owner=owner,
        name="Nearby 28 May",
        tax_id="TAX-GEO-2",
        latitude="40.379800",
        longitude="49.848700",
    )
    far = _make_salon(
        owner=owner,
        name="Far Ganja",
        tax_id="TAX-GEO-3",
        city="Ganja",
        latitude="40.682800",
        longitude="46.360600",
    )

    resp = api_client.get("/api/salons/?lat=40.371200&lng=49.836400&radius_km=5")
    assert resp.status_code == status.HTTP_200_OK
    results = resp.data["results"]
    assert [item["id"] for item in results] == [exact.id, nearby.id]
    assert results[0]["distance_km"] == 0.0
    assert 1.0 <= results[1]["distance_km"] <= 2.0
    assert results[0]["distance_km"] < results[1]["distance_km"]

    # Without radius_km, returns all sorted ascending by distance_km
    all_geo = api_client.get("/api/salons/?lat=40.371200&lng=49.836400")
    assert all_geo.status_code == status.HTTP_200_OK
    assert [item["id"] for item in all_geo.data["results"]] == [exact.id, nearby.id, far.id]

    # Validation errors -> 400 Bad Request
    for invalid_qs in [
        "lat=40.3712",
        "lng=49.8364",
        "radius_km=5",
        "lat=95&lng=49.8364",
        "lat=-91&lng=49.8364",
        "lat=40.3712&lng=181",
        "lat=40.3712&lng=-185",
        "lat=40.3712&lng=49.8364&radius_km=0",
        "lat=40.3712&lng=49.8364&radius_km=-2",
        "lat=abc&lng=49.8364",
        "lat=nan&lng=49.8364",
    ]:
        bad_resp = api_client.get(f"/api/salons/?{invalid_qs}")
        assert bad_resp.status_code == status.HTTP_400_BAD_REQUEST, invalid_qs

    with pytest.raises(BusinessRuleError):
        list_public_salons({"lat": "91", "lng": "49"})


@pytest.mark.django_db
def test_public_salon_detail_404_and_nested_payload(api_client):
    active_owner = _make_user(
        email="det-own@bookmylook.az", phone="+994505000001", role=User.Role.OWNER
    )
    inactive_owner = _make_user(
        email="det-inact@bookmylook.az",
        phone="+994505000002",
        role=User.Role.OWNER,
        is_active=False,
    )
    staff_active_user = _make_user(
        email="det-stf1@bookmylook.az",
        phone="+994505000003",
        full_name="Rashad Barber",
        role=User.Role.STAFF,
    )
    staff_inactive_user = _make_user(
        email="det-stf2@bookmylook.az",
        phone="+994505000004",
        full_name="Inactive Stylist",
        role=User.Role.STAFF,
    )

    pending = _make_salon(
        owner=active_owner, name="Not Ready", tax_id="TAX-DET-PEN", salon_status="PENDING"
    )
    hidden_owner_salon = _make_salon(
        owner=inactive_owner,
        name="Inactive Owner Salon",
        tax_id="TAX-DET-INO",
        salon_status="APPROVED",
    )
    assert api_client.get(f"/api/salons/{pending.id}/").status_code == status.HTTP_404_NOT_FOUND
    assert (
        api_client.get(f"/api/salons/{hidden_owner_salon.id}/").status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert api_client.get("/api/salons/999999/").status_code == status.HTTP_404_NOT_FOUND

    approved = _make_salon(
        owner=active_owner, name="Elite Barber Baku", tax_id="TAX-DET-APP", salon_status="APPROVED"
    )
    SalonOperatingHour.objects.create(
        salon=approved,
        day_of_week=0,
        open_time=time(9, 0),
        close_time=time(20, 0),
        is_closed=False,
    )
    SalonOperatingHour.objects.create(
        salon=approved,
        day_of_week=6,
        open_time=time(0, 0),
        close_time=time(0, 0),
        is_closed=True,
    )
    SalonPhoto.objects.create(salon=approved, image_url="https://cdn.example.com/interior1.jpg")

    cat = ServiceCategory.objects.create(name="Beard", is_active=True)
    active_svc = Service.objects.create(
        salon=approved,
        category=cat,
        name="Hot Towel Shave",
        price=Decimal("20.00"),
        duration_minutes=30,
        is_active=True,
    )
    inactive_svc = Service.objects.create(
        salon=approved,
        category=cat,
        name="Archived Service",
        price=Decimal("50.00"),
        duration_minutes=60,
        is_active=False,
    )

    active_staff = StaffProfile.objects.create(
        user=staff_active_user,
        salon=approved,
        specialization="Fade Master",
        bio="8 years experience",
        avg_rating=Decimal("4.90"),
        is_active=True,
    )
    StaffProfile.objects.create(
        user=staff_inactive_user,
        salon=approved,
        specialization="Retired",
        is_active=False,
    )
    StaffService.objects.create(staff=active_staff, service=active_svc)
    StaffService.objects.create(staff=active_staff, service=inactive_svc)
    StaffPortfolioPhoto.objects.create(
        staff=active_staff,
        image_url="https://cdn.example.com/fade1.jpg",
        caption="Skin fade",
    )

    resp = api_client.get(f"/api/salons/{approved.id}/")
    assert resp.status_code == status.HTTP_200_OK
    data = resp.data
    assert data["id"] == approved.id
    assert data["name"] == "Elite Barber Baku"
    assert len(data["operating_hours"]) == 2
    assert data["operating_hours"][0]["day_of_week"] == 0
    assert data["operating_hours"][1]["is_closed"] is True
    assert len(data["photos"]) == 1
    assert [s["name"] for s in data["services"]] == ["Hot Towel Shave"]
    assert data["services"][0]["category_name"] == "Beard"
    assert len(data["staff_profiles"]) == 1
    assert data["staff_profiles"][0]["full_name"] == "Rashad Barber"
    assert data["staff_profiles"][0]["service_ids"] == [active_svc.id]
    assert len(data["staff_profiles"][0]["portfolio_photos"]) == 1
    assert data["reviews"] == []
    assert data["review_count"] == 0

    detail_obj = get_public_salon_detail(approved.id)
    assert detail_obj.id == approved.id

    # Direct serializer call without custom prefetch attributes still filters active records
    raw_salon = Salon.objects.get(pk=approved.id)
    raw_data = SalonDetailSerializer(raw_salon).data
    assert [s["name"] for s in raw_data["services"]] == ["Hot Towel Shave"]
    assert len(raw_data["staff_profiles"]) == 1


@pytest.mark.django_db
def test_favorites_auth_rbac_idempotent_add_scoped_list_and_delete(api_client, auth_client):
    customer1 = _make_user(
        email="fav-c1@bookmylook.az", phone="+994506000001", role=User.Role.CUSTOMER
    )
    customer2 = _make_user(
        email="fav-c2@bookmylook.az", phone="+994506000002", role=User.Role.CUSTOMER
    )
    owner = _make_user(email="fav-own@bookmylook.az", phone="+994506000003", role=User.Role.OWNER)
    staff = _make_user(email="fav-stf@bookmylook.az", phone="+994506000004", role=User.Role.STAFF)
    admin_u = _make_user(
        email="fav-adm@bookmylook.az", phone="+994506000005", role=User.Role.ADMIN
    )

    approved = _make_salon(
        owner=owner, name="Fav Salon", tax_id="TAX-FAV-1", salon_status="APPROVED"
    )
    pending = _make_salon(
        owner=owner, name="Pending Fav", tax_id="TAX-FAV-2", salon_status="PENDING"
    )

    # Unauthenticated -> 401
    assert api_client.get("/api/favorites/").status_code == status.HTTP_401_UNAUTHORIZED
    assert (
        api_client.post("/api/favorites/", {"salon_id": approved.id}, format="json").status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert (
        api_client.delete(f"/api/favorites/{approved.id}/").status_code
        == status.HTTP_401_UNAUTHORIZED
    )

    # Non-customers -> 403
    for non_cust in (owner, staff, admin_u):
        client = auth_client(non_cust)
        assert client.get("/api/favorites/").status_code == status.HTTP_403_FORBIDDEN
        assert (
            client.post("/api/favorites/", {"salon_id": approved.id}, format="json").status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            client.delete(f"/api/favorites/{approved.id}/").status_code
            == status.HTTP_403_FORBIDDEN
        )

    c1_client = auth_client(customer1)
    c2_client = auth_client(customer2)

    # Cannot favorite non-approved or missing salon -> 404
    assert (
        c1_client.post("/api/favorites/", {"salon_id": pending.id}, format="json").status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert (
        c1_client.post("/api/favorites/", {"salon_id": 999999}, format="json").status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert (
        c1_client.post("/api/favorites/", {}, format="json").status_code
        == status.HTTP_400_BAD_REQUEST
    )

    # Idempotent POST
    first = c1_client.post("/api/favorites/", {"salon_id": approved.id}, format="json")
    assert first.status_code == status.HTTP_201_CREATED
    assert first.data["salon_id"] == approved.id

    second = c1_client.post("/api/favorites/", {"salon_id": approved.id}, format="json")
    assert second.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED)
    assert Favorite.objects.filter(customer=customer1, salon=approved).count() == 1

    # Scoped GET
    c1_list = c1_client.get("/api/favorites/")
    assert c1_list.status_code == status.HTTP_200_OK
    assert [f["salon_id"] for f in c1_list.data["results"]] == [approved.id]

    c2_list = c2_client.get("/api/favorites/")
    assert c2_list.status_code == status.HTTP_200_OK
    assert c2_list.data["results"] == []

    # Customer 2 cannot delete Customer 1's favorite -> 404
    assert (
        c2_client.delete(f"/api/favorites/{approved.id}/").status_code
        == status.HTTP_404_NOT_FOUND
    )
    assert Favorite.objects.filter(customer=customer1, salon=approved).exists() is True

    # Customer 1 deletes -> 204; second delete -> 404
    assert (
        c1_client.delete(f"/api/favorites/{approved.id}/").status_code
        == status.HTTP_204_NO_CONTENT
    )
    assert Favorite.objects.filter(customer=customer1, salon=approved).exists() is False
    assert (
        c1_client.delete(f"/api/favorites/{approved.id}/").status_code
        == status.HTTP_404_NOT_FOUND
    )

    # toggle_favorite service contract
    fav_obj, created = toggle_favorite(customer1, approved.id)
    assert created is True
    assert fav_obj is not None
    removed_obj, created_again = toggle_favorite(customer1, approved.id)
    assert created_again is False
    assert removed_obj is None
