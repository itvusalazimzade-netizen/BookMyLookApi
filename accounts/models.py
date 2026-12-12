from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models


class UserManager(BaseUserManager):
    """Manager for email-authenticated BookMyLook users."""

    def normalize_user_email(self, email: str) -> str:
        return self.normalize_email(email.strip()).lower()

    def get_by_natural_key(self, username: str):
        return self.get(**{f"{self.model.USERNAME_FIELD}__iexact": username.strip()})

    def create_user(
        self,
        email: str,
        full_name: str,
        phone: str,
        password: str | None = None,
        role: str | None = None,
        **extra_fields,
    ):
        if not email or not email.strip():
            raise ValueError("Email address is required.")
        if not full_name or not full_name.strip():
            raise ValueError("Full name is required.")
        if not phone or not phone.strip():
            raise ValueError("Phone number is required.")

        user = self.model(
            email=self.normalize_user_email(email),
            full_name=full_name.strip(),
            phone=phone.strip(),
            role=role or User.Role.CUSTOMER,
            **extra_fields,
        )
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(
        self,
        email: str,
        full_name: str,
        phone: str,
        password: str | None = None,
        **extra_fields,
    ):
        extra_fields.setdefault("is_active", True)
        role = extra_fields.pop("role", User.Role.ADMIN)
        if role != User.Role.ADMIN:
            raise ValueError("Superuser must have role=ADMIN.")
        return self.create_user(
            email=email,
            full_name=full_name,
            phone=phone,
            password=password,
            role=User.Role.ADMIN,
            **extra_fields,
        )


class User(AbstractBaseUser):
    """Custom BookMyLook user backed by the `users` table."""

    class Role(models.TextChoices):
        CUSTOMER = "CUSTOMER", "Customer"
        STAFF = "STAFF", "Staff"
        OWNER = "OWNER", "Owner"
        ADMIN = "ADMIN", "Admin"

    full_name = models.CharField(max_length=100)
    email = models.EmailField(max_length=255, unique=True)
    phone = models.CharField(max_length=20, unique=True)
    password = models.CharField("password", max_length=255, db_column="password_hash")
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.CUSTOMER,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name", "phone"]

    class Meta:
        db_table = "users"

    @property
    def is_staff(self) -> bool:
        return self.role == self.Role.ADMIN

    @property
    def is_superuser(self) -> bool:
        return self.role == self.Role.ADMIN

    def has_perm(self, perm: str, obj=None) -> bool:
        return self.is_active and self.role == self.Role.ADMIN

    def has_module_perms(self, app_label: str) -> bool:
        return self.is_active and self.role == self.Role.ADMIN

    def get_full_name(self) -> str:
        return self.full_name

    def get_short_name(self) -> str:
        return self.full_name

    def __str__(self) -> str:
        return f"{self.full_name} ({self.email})"


class DeviceToken(models.Model):
    """Expo push notification token registered for a user device."""

    class Platform(models.TextChoices):
        ANDROID = "ANDROID", "Android"
        IOS = "IOS", "iOS"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="device_tokens",
    )
    expo_push_token = models.CharField(max_length=255, unique=True)
    platform = models.CharField(max_length=16, choices=Platform.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "device_tokens"

    def __str__(self) -> str:
        return f"{self.platform}:{self.expo_push_token}"
