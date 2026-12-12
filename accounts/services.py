from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework.exceptions import NotFound

from accounts.models import DeviceToken, User
from config.exceptions import BusinessRuleError

SELF_REGISTER_ROLES = (User.Role.CUSTOMER, User.Role.OWNER)


def _create_validated_user(
    *,
    full_name: str,
    email: str,
    phone: str,
    password: str,
    role: str,
) -> User:
    cleaned_name = (full_name or "").strip()
    cleaned_email = User.objects.normalize_user_email(email or "")
    cleaned_phone = (phone or "").strip()

    if not cleaned_name:
        raise BusinessRuleError({"full_name": "Full name is required."})
    if not cleaned_email:
        raise BusinessRuleError({"email": "Email is required."})
    if not cleaned_phone:
        raise BusinessRuleError({"phone": "Phone is required."})
    if not password:
        raise BusinessRuleError({"password": "Password is required."})

    if User.objects.filter(email__iexact=cleaned_email).exists():
        raise BusinessRuleError({"email": "A user with this email already exists."})
    if User.objects.filter(phone=cleaned_phone).exists():
        raise BusinessRuleError({"phone": "A user with this phone number already exists."})

    candidate = User(
        full_name=cleaned_name,
        email=cleaned_email,
        phone=cleaned_phone,
        role=role,
    )
    try:
        validate_password(password, user=candidate)
    except DjangoValidationError as exc:
        raise BusinessRuleError({"password": list(exc.messages)}) from exc

    try:
        with transaction.atomic():
            return User.objects.create_user(
                email=cleaned_email,
                full_name=cleaned_name,
                phone=cleaned_phone,
                password=password,
                role=role,
            )
    except IntegrityError as exc:
        raise BusinessRuleError("A user with this email or phone already exists.") from exc


def register_user(
    full_name: str,
    email: str,
    phone: str,
    password: str,
    role: str = User.Role.CUSTOMER,
) -> User:
    """Register a new CUSTOMER or OWNER user with validated BCrypt-12 credentials."""
    if role not in SELF_REGISTER_ROLES:
        raise BusinessRuleError(
            {"role": "Self-registration is only allowed for CUSTOMER or OWNER roles."}
        )
    return _create_validated_user(
        full_name=full_name,
        email=email,
        phone=phone,
        password=password,
        role=role,
    )


def create_staff_user(
    *,
    full_name: str,
    email: str,
    phone: str,
    password: str,
) -> User:
    """Create a validated STAFF user provisioned by a salon owner."""
    return _create_validated_user(
        full_name=full_name,
        email=email,
        phone=phone,
        password=password,
        role=User.Role.STAFF,
    )


def update_user_profile(
    user: User,
    *,
    full_name: str | None = None,
    phone: str | None = None,
) -> User:
    """Update editable profile attributes (`full_name`, `phone`) for `user`."""
    update_fields: list[str] = []

    if full_name is not None:
        cleaned_name = full_name.strip()
        if not cleaned_name:
            raise BusinessRuleError({"full_name": "Full name cannot be blank."})
        user.full_name = cleaned_name
        update_fields.append("full_name")

    if phone is not None:
        cleaned_phone = phone.strip()
        if not cleaned_phone:
            raise BusinessRuleError({"phone": "Phone cannot be blank."})
        if User.objects.exclude(pk=user.pk).filter(phone=cleaned_phone).exists():
            raise BusinessRuleError({"phone": "A user with this phone number already exists."})
        user.phone = cleaned_phone
        update_fields.append("phone")

    if update_fields:
        user.save(update_fields=update_fields)
    return user


def upsert_device_token(user: User, expo_push_token: str, platform: str) -> DeviceToken:
    """Create or reassign an Expo push token for the given user and platform."""
    cleaned_token = (expo_push_token or "").strip()
    if not cleaned_token:
        raise BusinessRuleError({"expo_push_token": "Expo push token is required."})
    if platform not in DeviceToken.Platform.values:
        raise BusinessRuleError({"platform": "Platform must be ANDROID or IOS."})

    device_token, _ = DeviceToken.objects.update_or_create(
        expo_push_token=cleaned_token,
        defaults={"user": user, "platform": platform},
    )
    return device_token


def delete_device_token(user: User, expo_push_token: str) -> None:
    """Delete a device token owned by `user`, raising 404 when not found."""
    cleaned_token = (expo_push_token or "").strip()
    if not cleaned_token:
        raise BusinessRuleError({"expo_push_token": "expo_push_token is required."})

    deleted_count, _ = DeviceToken.objects.filter(
        user=user,
        expo_push_token=cleaned_token,
    ).delete()
    if deleted_count == 0:
        raise NotFound("Device token not found.")
