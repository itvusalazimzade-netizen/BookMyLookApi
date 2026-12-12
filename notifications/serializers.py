from rest_framework import serializers

from notifications.models import Notification


class NotificationSerializer(serializers.ModelSerializer):
    """Notification item returned for the authenticated user."""

    user_id = serializers.IntegerField(read_only=True)
    appointment_id = serializers.IntegerField(read_only=True, allow_null=True)

    class Meta:
        model = Notification
        fields = (
            "id",
            "user_id",
            "appointment_id",
            "type",
            "title",
            "body",
            "is_read",
            "sent_at",
        )
        read_only_fields = fields


class NotificationReadAllSerializer(serializers.Serializer):
    """Response payload for bulk-marking notifications as read."""

    updated_count = serializers.IntegerField()
