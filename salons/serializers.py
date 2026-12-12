from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from salons.models import (
    Favorite,
    Salon,
    SalonOperatingHour,
    SalonPhoto,
    Service,
    ServiceCategory,
    StaffPortfolioPhoto,
    StaffProfile,
)


class ServiceCategorySerializer(serializers.ModelSerializer):
    """Public service category representation."""

    class Meta:
        model = ServiceCategory
        fields = ("id", "name", "description", "is_active")
        read_only_fields = fields


class SalonListSerializer(serializers.ModelSerializer):
    """Public salon discovery item including optional Haversine distance."""

    distance_km = serializers.FloatField(read_only=True, allow_null=True, default=None)

    class Meta:
        model = Salon
        fields = (
            "id",
            "name",
            "description",
            "gender_type",
            "address",
            "city",
            "latitude",
            "longitude",
            "phone",
            "email",
            "cover_photo_url",
            "status",
            "avg_rating",
            "distance_km",
            "created_at",
        )
        read_only_fields = fields


class SalonOperatingHourSerializer(serializers.ModelSerializer):
    """Operating hours for a single day of the week (`0=Mon..6=Sun`)."""

    class Meta:
        model = SalonOperatingHour
        fields = ("id", "day_of_week", "open_time", "close_time", "is_closed")
        read_only_fields = fields


class SalonPhotoSerializer(serializers.ModelSerializer):
    """Public gallery photo for a salon."""

    class Meta:
        model = SalonPhoto
        fields = ("id", "image_url", "uploaded_at")
        read_only_fields = fields


class PublicServiceSerializer(serializers.ModelSerializer):
    """Active service offered by a salon."""

    category_id = serializers.IntegerField(read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = Service
        fields = (
            "id",
            "category_id",
            "category_name",
            "name",
            "description",
            "gender_applicability",
            "price",
            "duration_minutes",
            "is_active",
        )
        read_only_fields = fields


class StaffPortfolioPhotoSerializer(serializers.ModelSerializer):
    """Portfolio photo belonging to a staff member."""

    class Meta:
        model = StaffPortfolioPhoto
        fields = ("id", "image_url", "caption")
        read_only_fields = fields


class PublicStaffProfileSerializer(serializers.ModelSerializer):
    """Active staff member profile with qualified service IDs and portfolio photos."""

    user_id = serializers.IntegerField(source="user.id", read_only=True)
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    service_ids = serializers.SerializerMethodField()
    portfolio_photos = StaffPortfolioPhotoSerializer(many=True, read_only=True)

    class Meta:
        model = StaffProfile
        fields = (
            "id",
            "user_id",
            "full_name",
            "specialization",
            "bio",
            "avg_rating",
            "joined_at",
            "service_ids",
            "portfolio_photos",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.IntegerField()))
    def get_service_ids(self, obj: StaffProfile) -> list[int]:
        return [
            ss.service_id
            for ss in obj.staff_services.all()
            if ss.service.is_active
        ]


class SalonDetailSerializer(serializers.ModelSerializer):
    """Full public salon profile with nested hours, photos, active services, staff, and reviews."""

    operating_hours = SalonOperatingHourSerializer(many=True, read_only=True)
    photos = SalonPhotoSerializer(many=True, read_only=True)
    services = serializers.SerializerMethodField()
    staff_profiles = serializers.SerializerMethodField()
    reviews = serializers.SerializerMethodField()
    review_count = serializers.SerializerMethodField()

    class Meta:
        model = Salon
        fields = (
            "id",
            "name",
            "description",
            "gender_type",
            "address",
            "city",
            "latitude",
            "longitude",
            "phone",
            "email",
            "cover_photo_url",
            "status",
            "avg_rating",
            "created_at",
            "operating_hours",
            "photos",
            "services",
            "staff_profiles",
            "reviews",
            "review_count",
        )
        read_only_fields = fields

    @extend_schema_field(PublicServiceSerializer(many=True))
    def get_services(self, obj: Salon) -> list[dict]:
        services = getattr(obj, "active_services", None)
        if services is None:
            services = obj.services.filter(is_active=True).select_related("category").order_by("id")
        return PublicServiceSerializer(services, many=True).data

    @extend_schema_field(PublicStaffProfileSerializer(many=True))
    def get_staff_profiles(self, obj: Salon) -> list[dict]:
        staff = getattr(obj, "active_staff_profiles", None)
        if staff is None:
            staff = (
                obj.staff_profiles.filter(is_active=True)
                .select_related("user")
                .prefetch_related("portfolio_photos", "staff_services__service")
                .order_by("id")
            )
        return PublicStaffProfileSerializer(staff, many=True).data

    @extend_schema_field(serializers.ListField(child=serializers.DictField()))
    def get_reviews(self, obj: Salon) -> list[dict]:
        if not hasattr(obj, "reviews"):
            return []
        return list(
            obj.reviews.order_by("-created_at").values(
                "id",
                "rating",
                "comment",
                "created_at",
                "customer_id",
                "staff_id",
            )[:10]
        )

    @extend_schema_field(serializers.IntegerField())
    def get_review_count(self, obj: Salon) -> int:
        if not hasattr(obj, "reviews"):
            return 0
        return obj.reviews.count()


class FavoriteCreateSerializer(serializers.Serializer):
    """Input payload for adding a salon to customer favorites."""

    salon_id = serializers.IntegerField(min_value=1)


class FavoriteSerializer(serializers.ModelSerializer):
    """Customer favorite entry with salon summary."""

    salon_id = serializers.IntegerField(read_only=True)
    salon = SalonListSerializer(read_only=True)

    class Meta:
        model = Favorite
        fields = ("id", "salon_id", "salon", "created_at")
        read_only_fields = fields
