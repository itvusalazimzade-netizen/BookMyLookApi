import pytest
from django.contrib import admin
from django.db import connection
from django.test import override_settings
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from accounts.hashers import BookMyLookBCryptHasher
from accounts.models import DeviceToken, User
from accounts.permissions import (
    IsAdmin,
    IsCustomer,
    IsOwner,
    IsStaff,
    IsStaffOrSalonOwner,
)
from accounts.services import delete_device_token, register_user, upsert_device_token
from config.exceptions import BusinessRuleError


def _make_user(
    *,
    email="user@bookmylook.az",
    phone="+994501112233",
    full_name="Test User",
    password="Password123!",
    role=User.Role.CUSTOMER,
    is_active=True,
):
    return User.objects.create_user(
        email=email,
        full_name=full_name,
        phone=phone,
        password=password,
        role=role,
        is_active=is_active,
    )


@pytest.mark.django_db
def test_models_db_tables_columns_and_admin_registration():
    assert User._meta.db_table == "users"
    assert User._meta.get_field("password").db_column == "password_hash"
    assert DeviceToken._meta.db_table == "device_tokens"
    assert BookMyLookBCryptHasher.rounds == 12
    assert User in admin.site._registry
    assert DeviceToken in admin.site._registry


@pytest.mark.django_db
def test_user_admin_properties_and_create_superuser():
    customer = _make_user(
        email="cust@bookmylook.az", phone="+994501000001", role=User.Role.CUSTOMER
    )
    assert customer.is_staff is False
    assert customer.is_superuser is False
    assert customer.has_perm("accounts.view_user") is False
    assert customer.has_module_perms("accounts") is False

    admin_user = User.objects.create_superuser(
        email="admin@bookmylook.az",
        full_name="Platform Admin",
        phone="+994501000002",
        password="Password123!",
    )
    assert admin_user.role == User.Role.ADMIN
    assert admin_user.is_staff is True
    assert admin_user.is_superuser is True
    assert admin_user.has_perm("accounts.view_user") is True
    assert admin_user.has_module_perms("accounts") is True

    admin_user.is_active = False
    admin_user.save(update_fields=["is_active"])
    assert admin_user.has_perm("accounts.view_user") is False
    assert admin_user.has_module_perms("accounts") is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("payload_role", "expected_role"),
    [
        (None, User.Role.CUSTOMER),
        ("CUSTOMER", User.Role.CUSTOMER),
        ("OWNER", User.Role.OWNER),
    ],
)
def test_register_succeeds_for_customer_and_owner_with_bcrypt12(
    api_client, payload_role, expected_role
):
    payload = {
        "full_name": "Aysel Aliyeva",
        "email": "aysel@bookmylook.az",
        "phone": "+994502223344",
        "password": "Password123!",
    }
    if payload_role is not None:
        payload["role"] = payload_role

    response = api_client.post("/api/auth/register/", payload, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert response.data["role"] == expected_role
    assert response.data["email"] == "aysel@bookmylook.az"
    assert response.data["full_name"] == "Aysel Aliyeva"
    assert "password" not in response.data
    assert "password_hash" not in response.data

    user = User.objects.get(email="aysel@bookmylook.az")
    assert user.role == expected_role
    assert user.check_password("Password123!") is True
    assert "$2b$12$" in user.password

    with connection.cursor() as cursor:
        cursor.execute("SELECT password_hash FROM users WHERE id = %s", [user.id])
        row = cursor.fetchone()
    assert row is not None
    assert "$2b$12$" in row[0]


@pytest.mark.django_db
@pytest.mark.parametrize("disallowed_role", ["ADMIN", "STAFF", "SUPERUSER"])
def test_register_rejects_privileged_and_invalid_roles(api_client, disallowed_role):
    response = api_client.post(
        "/api/auth/register/",
        {
            "full_name": "Attempt Escalation",
            "email": "escalate@bookmylook.az",
            "phone": "+994503334455",
            "password": "Password123!",
            "role": disallowed_role,
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert User.objects.filter(email="escalate@bookmylook.az").exists() is False


@pytest.mark.django_db
def test_register_rejects_duplicate_email_or_phone(api_client):
    _make_user(email="dup@bookmylook.az", phone="+994504445566")

    dup_email = api_client.post(
        "/api/auth/register/",
        {
            "full_name": "Another Name",
            "email": "DUP@bookmylook.az",
            "phone": "+994509998877",
            "password": "Password123!",
        },
        format="json",
    )
    assert dup_email.status_code == status.HTTP_400_BAD_REQUEST

    dup_phone = api_client.post(
        "/api/auth/register/",
        {
            "full_name": "Another Name",
            "email": "other@bookmylook.az",
            "phone": "+994504445566",
            "password": "Password123!",
        },
        format="json",
    )
    assert dup_phone.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "expected_claim"),
    [
        (User.Role.CUSTOMER, "ROLE_CUSTOMER"),
        (User.Role.STAFF, "ROLE_STAFF"),
        (User.Role.OWNER, "ROLE_OWNER"),
        (User.Role.ADMIN, "ROLE_ADMIN"),
    ],
)
def test_login_returns_tokens_user_and_custom_jwt_claims(api_client, role, expected_claim):
    user = _make_user(
        email=f"{role.lower()}@bookmylook.az",
        phone=f"+9945000000{list(User.Role).index(role)}",
        full_name=f"Demo {role}",
        role=role,
    )

    response = api_client.post(
        "/api/auth/login/",
        {"email": user.email, "password": "Password123!"},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert "access" in response.data
    assert "refresh" in response.data
    assert response.data["user"]["id"] == user.id
    assert response.data["user"]["email"] == user.email
    assert response.data["user"]["full_name"] == user.full_name
    assert response.data["user"]["role"] == role
    assert "password" not in response.data["user"]

    decoded = AccessToken(response.data["access"])
    assert decoded["role"] == expected_claim
    assert decoded["user_id"] == user.id
    assert decoded["full_name"] == user.full_name
    assert decoded["exp"] - decoded["iat"] == 24 * 60 * 60

    user.refresh_from_db()
    assert user.last_login is not None


@pytest.mark.django_db
def test_login_invalid_credentials_returns_401(api_client):
    _make_user(email="valid@bookmylook.az", phone="+994501234567")

    response = api_client.post(
        "/api/auth/login/",
        {"email": "valid@bookmylook.az", "password": "WrongPassword!"},
        format="json",
    )
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_refresh_rotates_tokens_and_preserves_custom_claims(api_client):
    user = _make_user(
        email="owner@bookmylook.az",
        phone="+994507778899",
        full_name="Salon Owner",
        role=User.Role.OWNER,
    )
    login_resp = api_client.post(
        "/api/auth/login/",
        {"email": user.email, "password": "Password123!"},
        format="json",
    )
    old_refresh = login_resp.data["refresh"]

    refresh_resp = api_client.post(
        "/api/auth/refresh/",
        {"refresh": old_refresh},
        format="json",
    )

    assert refresh_resp.status_code == status.HTTP_200_OK
    assert "access" in refresh_resp.data
    assert "refresh" in refresh_resp.data
    assert refresh_resp.data["refresh"] != old_refresh
    assert RefreshToken(refresh_resp.data["refresh"])["jti"] != RefreshToken(old_refresh)["jti"]

    new_access = AccessToken(refresh_resp.data["access"])
    assert new_access["role"] == "ROLE_OWNER"
    assert new_access["user_id"] == user.id
    assert new_access["full_name"] == "Salon Owner"


@pytest.mark.django_db
def test_inactive_user_gets_401_on_login_existing_token_and_refresh(api_client):
    inactive = _make_user(
        email="suspended@bookmylook.az",
        phone="+994506665544",
        is_active=False,
    )
    login_resp = api_client.post(
        "/api/auth/login/",
        {"email": inactive.email, "password": "Password123!"},
        format="json",
    )
    assert login_resp.status_code == status.HTTP_401_UNAUTHORIZED

    active = _make_user(
        email="deactivated@bookmylook.az",
        phone="+994506665545",
        is_active=True,
    )
    tokens = api_client.post(
        "/api/auth/login/",
        {"email": active.email, "password": "Password123!"},
        format="json",
    ).data

    active.is_active = False
    active.save(update_fields=["is_active"])

    me_resp = api_client.get(
        "/api/auth/me/",
        HTTP_AUTHORIZATION=f"Bearer {tokens['access']}",
    )
    assert me_resp.status_code == status.HTTP_401_UNAUTHORIZED

    refresh_resp = api_client.post(
        "/api/auth/refresh/",
        {"refresh": tokens["refresh"]},
        format="json",
    )
    assert refresh_resp.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_me_requires_auth_and_allows_profile_update_without_role_mutation(api_client):
    assert api_client.get("/api/auth/me/").status_code == status.HTTP_401_UNAUTHORIZED
    assert api_client.patch("/api/auth/me/", {"full_name": "X"}, format="json").status_code == (
        status.HTTP_401_UNAUTHORIZED
    )

    user = _make_user(
        email="me@bookmylook.az",
        phone="+994505551122",
        full_name="Original Name",
        role=User.Role.CUSTOMER,
    )
    other = _make_user(
        email="other@bookmylook.az",
        phone="+994505559999",
        full_name="Other User",
    )
    access = api_client.post(
        "/api/auth/login/",
        {"email": user.email, "password": "Password123!"},
        format="json",
    ).data["access"]
    headers = {"HTTP_AUTHORIZATION": f"Bearer {access}"}

    get_resp = api_client.get("/api/auth/me/", **headers)
    assert get_resp.status_code == status.HTTP_200_OK
    assert get_resp.data["email"] == "me@bookmylook.az"
    assert get_resp.data["full_name"] == "Original Name"
    assert "password" not in get_resp.data

    patch_resp = api_client.patch(
        "/api/auth/me/",
        {
            "full_name": "Updated Name",
            "phone": "+994505553344",
            "role": "ADMIN",
            "is_active": False,
        },
        format="json",
        **headers,
    )
    assert patch_resp.status_code == status.HTTP_200_OK
    user.refresh_from_db()
    assert user.role == User.Role.CUSTOMER
    assert user.is_active is True
    assert user.full_name == "Updated Name"
    assert user.phone == "+994505553344"

    dup_phone_resp = api_client.patch(
        "/api/auth/me/",
        {"phone": other.phone},
        format="json",
        **headers,
    )
    assert dup_phone_resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_device_tokens_upsert_and_scoped_delete(api_client, auth_client):
    assert (
        api_client.post(
            "/api/auth/device-tokens/",
            {"expo_push_token": "ExponentPushToken[unauth]", "platform": "IOS"},
            format="json",
        ).status_code
        == status.HTTP_401_UNAUTHORIZED
    )
    assert api_client.delete("/api/auth/device-tokens/?expo_push_token=x").status_code == (
        status.HTTP_401_UNAUTHORIZED
    )

    user1 = _make_user(email="u1@bookmylook.az", phone="+994501110001")
    user2 = _make_user(email="u2@bookmylook.az", phone="+994501110002")
    client1 = auth_client(user1)
    client2 = auth_client(user2)

    token_str = "ExponentPushToken[device-abc-123]"
    create_resp = client1.post(
        "/api/auth/device-tokens/",
        {"expo_push_token": token_str, "platform": "ANDROID"},
        format="json",
    )
    assert create_resp.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED)
    assert DeviceToken.objects.filter(expo_push_token=token_str, user=user1).count() == 1

    # Duplicate token from same user updates platform cleanly
    upsert_same = client1.post(
        "/api/auth/device-tokens/",
        {"expo_push_token": token_str, "platform": "IOS"},
        format="json",
    )
    assert upsert_same.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED)
    assert DeviceToken.objects.filter(expo_push_token=token_str).count() == 1
    assert DeviceToken.objects.get(expo_push_token=token_str).platform == DeviceToken.Platform.IOS

    # Same device token logged in under another user reassigns cleanly without IntegrityError
    upsert_other = client2.post(
        "/api/auth/device-tokens/",
        {"expo_push_token": token_str, "platform": "ANDROID"},
        format="json",
    )
    assert upsert_other.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED)
    assert DeviceToken.objects.filter(expo_push_token=token_str).count() == 1
    assert DeviceToken.objects.get(expo_push_token=token_str).user == user2

    # Invalid platform rejected
    bad_platform = client2.post(
        "/api/auth/device-tokens/",
        {"expo_push_token": "ExponentPushToken[bad]", "platform": "WEB"},
        format="json",
    )
    assert bad_platform.status_code == status.HTTP_400_BAD_REQUEST

    # Missing token on DELETE -> 400
    assert client2.delete("/api/auth/device-tokens/").status_code == status.HTTP_400_BAD_REQUEST

    # User1 cannot delete User2's token -> 404, token still exists
    cross_del = client1.delete(f"/api/auth/device-tokens/?expo_push_token={token_str}")
    assert cross_del.status_code == status.HTTP_404_NOT_FOUND
    assert DeviceToken.objects.filter(expo_push_token=token_str, user=user2).exists() is True

    # User2 deletes via query param -> 204
    del_query = client2.delete(f"/api/auth/device-tokens/?expo_push_token={token_str}")
    assert del_query.status_code == status.HTTP_204_NO_CONTENT
    assert DeviceToken.objects.filter(expo_push_token=token_str).exists() is False

    # Re-create and delete via JSON body -> 204
    token_body = "ExponentPushToken[device-body-456]"
    client1.post(
        "/api/auth/device-tokens/",
        {"expo_push_token": token_body, "platform": "IOS"},
        format="json",
    )
    del_body = client1.delete(
        "/api/auth/device-tokens/",
        {"expo_push_token": token_body},
        format="json",
    )
    assert del_body.status_code == status.HTTP_204_NO_CONTENT
    assert DeviceToken.objects.filter(expo_push_token=token_body).exists() is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("permission_cls", "allowed_roles"),
    [
        (IsCustomer, {User.Role.CUSTOMER}),
        (IsStaff, {User.Role.STAFF}),
        (IsOwner, {User.Role.OWNER}),
        (IsAdmin, {User.Role.ADMIN}),
        (IsStaffOrSalonOwner, {User.Role.STAFF, User.Role.OWNER}),
    ],
)
def test_role_permission_matrix(permission_cls, allowed_roles):
    class ProbeView(APIView):
        permission_classes = [permission_cls]

        def get(self, request):
            return Response({"ok": True})

    view = ProbeView.as_view()
    factory = APIRequestFactory()

    unauth_req = factory.get("/probe/")
    unauth_resp = view(unauth_req)
    assert unauth_resp.status_code == status.HTTP_401_UNAUTHORIZED

    users = {
        role: _make_user(
            email=f"matrix-{role.lower()}@bookmylook.az",
            phone=f"+99450999000{idx}",
            role=role,
        )
        for idx, role in enumerate(User.Role)
    }

    for role, user in users.items():
        access = str(RefreshToken.for_user(user).access_token)
        req = factory.get("/probe/", HTTP_AUTHORIZATION=f"Bearer {access}")
        resp = view(req)
        expected = status.HTTP_200_OK if role in allowed_roles else status.HTTP_403_FORBIDDEN
        assert resp.status_code == expected


@pytest.mark.django_db
def test_account_services_direct_contract():
    user = register_user(
        full_name="Service User",
        email="service@bookmylook.az",
        phone="+994508887766",
        password="Password123!",
        role=User.Role.OWNER,
    )
    assert user.role == User.Role.OWNER
    assert "$2b$12$" in user.password

    with pytest.raises(BusinessRuleError):
        register_user(
            full_name="Bad Role",
            email="badrole@bookmylook.az",
            phone="+994508887767",
            password="Password123!",
            role=User.Role.STAFF,
        )

    token = upsert_device_token(user, "ExponentPushToken[svc-1]", DeviceToken.Platform.IOS)
    assert token.user == user
    assert token.platform == DeviceToken.Platform.IOS

    delete_device_token(user, "ExponentPushToken[svc-1]")
    assert DeviceToken.objects.filter(expo_push_token="ExponentPushToken[svc-1]").exists() is False

    with pytest.raises(NotFound):
        delete_device_token(user, "ExponentPushToken[svc-1]")

    with pytest.raises(BusinessRuleError):
        delete_device_token(user, "")


@override_settings(ROOT_URLCONF="config.urls")
def test_auth_urls_mounted_under_api_auth(api_client):
    assert api_client.get("/api/auth/me/").status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_register_rejects_weak_password(api_client):
    response = api_client.post(
        "/api/auth/register/",
        {
            "full_name": "Weak Pass",
            "email": "weak@bookmylook.az",
            "phone": "+994501239999",
            "password": "123",
        },
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert User.objects.filter(email="weak@bookmylook.az").exists() is False


@pytest.mark.django_db
def test_admin_user_changelist_and_password_hashing(client):
    admin_user = User.objects.create_superuser(
        email="super@bookmylook.az",
        full_name="Super Admin",
        phone="+994500001111",
        password="Password123!",
    )
    client.force_login(admin_user)
    changelist = client.get("/admin/accounts/user/")
    assert changelist.status_code == status.HTTP_200_OK

    user_admin = admin.site._registry[User]
    new_user = User(
        email="createdinadmin@bookmylook.az",
        full_name="Admin Created",
        phone="+994500001112",
        role=User.Role.CUSTOMER,
        password="Password123!",
    )
    user_admin.save_model(changelist.wsgi_request, new_user, form=None, change=False)
    new_user.refresh_from_db()
    assert "$2b$12$" in new_user.password
    assert new_user.check_password("Password123!") is True
