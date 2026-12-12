from rest_framework import serializers

from accounts.models import DeviceToken, User
from accounts.services import update_user_profile


class UserSerializer(serializers.ModelSerializer):
    """Public representation of a BookMyLook user."""

    class Meta:
        model = User
        fields = (
            "id",
            "full_name",
            "email",
            "phone",
            "role",
            "is_active",
            "created_at",
            "last_login",
        )
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    """Input payload for self-registration (`CUSTOMER` or `OWNER`)."""

    full_name = serializers.CharField(max_length=100)
    email = serializers.EmailField(max_length=255)
    phone = serializers.CharField(max_length=20)
    password = serializers.CharField(write_only=True)
    role = serializers.ChoiceField(
        choices=User.Role.choices,
        default=User.Role.CUSTOMER,
        required=False,
    )


class MeUpdateSerializer(serializers.ModelSerializer):
    """Profile serializer allowing `full_name` and `phone` updates only."""

    class Meta:
        model = User
        fields = (
            "id",
            "full_name",
            "email",
            "phone",
            "role",
            "is_active",
            "created_at",
            "last_login",
        )
        read_only_fields = ("id", "email", "role", "is_active", "created_at", "last_login")

    def update(self, instance, validated_data):
        return update_user_profile(
            instance,
            full_name=validated_data.get("full_name"),
            phone=validated_data.get("phone"),
        )


class LoginResponseSerializer(serializers.Serializer):
    """Schema documentation for login token pair + user payload."""

    access = serializers.CharField()
    refresh = serializers.CharField()
    user = UserSerializer()


class DeviceTokenUpsertSerializer(serializers.Serializer):
    """Input payload for registering or reassigning an Expo push token."""

    expo_push_token = serializers.CharField(max_length=255)
    platform = serializers.ChoiceField(choices=DeviceToken.Platform.choices)


class DeviceTokenDeleteSerializer(serializers.Serializer):
    """Optional JSON body for deleting an Expo push token."""

    expo_push_token = serializers.CharField(max_length=255, required=False)


class DeviceTokenSerializer(serializers.ModelSerializer):
    """Output representation of a registered device token."""

    class Meta:
        model = DeviceToken
        fields = ("id", "expo_push_token", "platform", "created_at")
        read_only_fields = fields
