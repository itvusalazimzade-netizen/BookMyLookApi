from rest_framework import serializers

from accounts.models import User
from moderation.models import AuditLog
from salons.models import Salon


class AdminSalonSerializer(serializers.ModelSerializer):
    """Full salon moderation representation for platform admins."""

    owner_id = serializers.IntegerField(read_only=True)
    owner_email = serializers.EmailField(source="owner.email", read_only=True)
    reviewed_by_id = serializers.IntegerField(
        source="reviewed_by.id", read_only=True, allow_null=True
    )

    class Meta:
        model = Salon
        fields = (
            "id",
            "owner_id",
            "owner_email",
            "name",
            "description",
            "gender_type",
            "address",
            "city",
            "latitude",
            "longitude",
            "phone",
            "email",
            "tax_id",
            "registration_certificate_url",
            "cover_photo_url",
            "status",
            "admin_note",
            "reviewed_by_id",
            "reviewed_at",
            "avg_rating",
            "created_at",
        )
        read_only_fields = fields


class AdminSalonReviewSerializer(serializers.Serializer):
    """Input payload for approving, rejecting, requesting changes, or suspending a salon."""

    status = serializers.ChoiceField(
        choices=[
            Salon.Status.APPROVED,
            Salon.Status.REJECTED,
            Salon.Status.CHANGES_REQUESTED,
            Salon.Status.SUSPENDED,
        ]
    )
    admin_note = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class AdminUserSerializer(serializers.ModelSerializer):
    """User overview for admin moderation."""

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


class AdminUserModerateSerializer(serializers.Serializer):
    """Input payload for activating or suspending a user account."""

    is_active = serializers.BooleanField()
    reason = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )


class AuditLogSerializer(serializers.ModelSerializer):
    """Audit log entry with actor email and JSONB details."""

    actor_id = serializers.IntegerField(read_only=True)
    actor_email = serializers.EmailField(source="actor.email", read_only=True)

    class Meta:
        model = AuditLog
        fields = (
            "id",
            "actor_id",
            "actor_email",
            "action",
            "target_type",
            "target_id",
            "details",
            "created_at",
        )
        read_only_fields = fields


class AdminCategoryWriteSerializer(serializers.Serializer):
    """Input payload for creating or updating a service category."""

    name = serializers.CharField(max_length=100)
    description = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    is_active = serializers.BooleanField(required=False, default=True)
