from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from reviews.models import Review, ReviewPhoto


class ReviewPhotoSerializer(serializers.ModelSerializer):
    """Photo attached to a review."""

    class Meta:
        model = ReviewPhoto
        fields = ("id", "image_url")
        read_only_fields = fields


class ReviewSerializer(serializers.ModelSerializer):
    """Public and post-creation representation of a verified salon review."""

    appointment_id = serializers.IntegerField(read_only=True)
    customer_id = serializers.IntegerField(read_only=True)
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    salon_id = serializers.IntegerField(read_only=True)
    staff_id = serializers.IntegerField(read_only=True, allow_null=True)
    staff_name = serializers.SerializerMethodField()
    photos = ReviewPhotoSerializer(many=True, read_only=True)

    class Meta:
        model = Review
        fields = (
            "id",
            "appointment_id",
            "customer_id",
            "customer_name",
            "salon_id",
            "staff_id",
            "staff_name",
            "rating",
            "comment",
            "photos",
            "created_at",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_staff_name(self, obj: Review) -> str | None:
        if obj.staff is None:
            return None
        return obj.staff.user.full_name


class ReviewCreateSerializer(serializers.Serializer):
    """Input payload for submitting a verified appointment review."""

    appointment_id = serializers.IntegerField(min_value=1)
    rating = serializers.IntegerField(min_value=1, max_value=5)
    comment = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    review_photos = serializers.ListField(
        child=serializers.FileField(),
        required=False,
        write_only=True,
    )
    photo_urls = serializers.ListField(
        child=serializers.CharField(max_length=500),
        required=False,
        write_only=True,
    )
