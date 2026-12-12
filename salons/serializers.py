from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from reviews.models import ReviewPhoto
from reviews.serializers import ReviewSerializer
from salons.models import (
    Favorite,
    Salon,
    SalonOperatingHour,
    SalonPhoto,
    Service,
    ServiceCategory,
    StaffPortfolioPhoto,
    StaffProfile,
    StaffShift,
    StaffTimeOff,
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
                obj.staff_profiles.filter(is_active=True, user__is_active=True)
                .select_related("user")
                .prefetch_related("portfolio_photos", "staff_services__service")
                .order_by("id")
            )
        return PublicStaffProfileSerializer(staff, many=True).data

    @extend_schema_field(ReviewSerializer(many=True))
    def get_reviews(self, obj: Salon) -> list[dict]:
        ordered = getattr(obj, "ordered_reviews", None)
        if ordered is None:
            ordered = (
                obj.reviews.select_related("customer", "staff__user")
                .prefetch_related(Prefetch("photos", queryset=ReviewPhoto.objects.order_by("id")))
                .order_by("-created_at", "-id")[:10]
            )
        else:
            ordered = ordered[:10]
        return ReviewSerializer(ordered, many=True).data

    @extend_schema_field(serializers.IntegerField())
    def get_review_count(self, obj: Salon) -> int:
        ordered = getattr(obj, "ordered_reviews", None)
        if ordered is not None:
            return len(ordered)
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


class StaffShiftSerializer(serializers.ModelSerializer):
    """Recurring weekly shift window (`0 = Monday .. 6 = Sunday`)."""

    class Meta:
        model = StaffShift
        fields = ("id", "day_of_week", "start_time", "end_time")
        read_only_fields = fields


class StaffShiftWriteSerializer(serializers.Serializer):
    """Input payload for creating or updating a staff shift."""

    day_of_week = serializers.IntegerField(min_value=0, max_value=6)
    start_time = serializers.TimeField()
    end_time = serializers.TimeField()


class StaffTimeOffSerializer(serializers.ModelSerializer):
    """Scheduled time-off entry for a staff member."""

    class Meta:
        model = StaffTimeOff
        fields = ("id", "start_datetime", "end_datetime", "type", "reason")
        read_only_fields = fields


class StaffTimeOffCreateSerializer(serializers.Serializer):
    """Input payload for creating a staff time-off interval."""

    start_datetime = serializers.DateTimeField()
    end_datetime = serializers.DateTimeField()
    type = serializers.ChoiceField(choices=StaffTimeOff.Type.choices)
    reason = serializers.CharField(
        max_length=255, required=False, allow_blank=True, allow_null=True, default=""
    )


class StaffPortfolioPhotoCreateSerializer(serializers.Serializer):
    """Dual file/URL input payload for creating a staff portfolio photo."""

    image = serializers.FileField(required=False, write_only=True)
    image_url = serializers.CharField(
        max_length=500, required=False, allow_blank=True, allow_null=True
    )
    caption = serializers.CharField(
        max_length=255, required=False, allow_blank=True, allow_null=True, default=""
    )


class OwnerSalonSerializer(serializers.ModelSerializer):
    """Full salon representation for the owning salon manager."""

    owner_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Salon
        fields = (
            "id",
            "owner_id",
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
            "reviewed_at",
            "avg_rating",
            "created_at",
        )
        read_only_fields = fields


class OwnerSalonWriteSerializer(serializers.Serializer):
    """Input payload for onboarding or updating an owner's salon."""

    name = serializers.CharField(max_length=150)
    description = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    gender_type = serializers.ChoiceField(choices=Salon.GenderType.choices)
    address = serializers.CharField(max_length=255)
    city = serializers.CharField(max_length=100)
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6)
    phone = serializers.CharField(max_length=20)
    email = serializers.EmailField(max_length=255)
    tax_id = serializers.CharField(max_length=50)
    registration_certificate = serializers.FileField(required=False, write_only=True)
    registration_certificate_url = serializers.CharField(
        max_length=500, required=False, allow_blank=True, allow_null=True
    )
    cover_photo = serializers.FileField(required=False, write_only=True)
    cover_photo_url = serializers.CharField(
        max_length=500, required=False, allow_blank=True, allow_null=True
    )


class OperatingHourItemSerializer(serializers.Serializer):
    """Single day entry for bulk salon operating-hours upsert."""

    day_of_week = serializers.IntegerField()
    open_time = serializers.TimeField(required=False, allow_null=True)
    close_time = serializers.TimeField(required=False, allow_null=True)
    is_closed = serializers.BooleanField(required=False, default=False)


class OperatingHoursBulkUpsertSerializer(serializers.Serializer):
    """Bulk operating-hours schedule payload (`0 = Monday .. 6 = Sunday`)."""

    operating_hours = OperatingHourItemSerializer(many=True)


class SalonPhotoUploadSerializer(serializers.Serializer):
    """Dual file/URL input payload for adding a salon gallery photo."""

    image = serializers.FileField(required=False, write_only=True)
    image_url = serializers.CharField(
        max_length=500, required=False, allow_blank=True, allow_null=True
    )


BIGINT_MAX = 9223372036854775807


class SalonPhotoDeleteSerializer(serializers.Serializer):
    """Optional JSON body for deleting a salon photo by ID."""

    photo_id = serializers.IntegerField(min_value=1, max_value=BIGINT_MAX, required=False)


class OwnerServiceWriteSerializer(serializers.Serializer):
    """Input payload for creating or updating a salon service."""

    category_id = serializers.IntegerField(min_value=1, max_value=BIGINT_MAX)
    name = serializers.CharField(max_length=150)
    description = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    gender_applicability = serializers.ChoiceField(
        choices=Service.GenderApplicability.choices,
        required=False,
        default=Service.GenderApplicability.ALL,
    )
    price = serializers.DecimalField(max_digits=10, decimal_places=2)
    duration_minutes = serializers.IntegerField(min_value=1, max_value=2147483647)
    is_active = serializers.BooleanField(required=False, default=True)


class OwnerStaffProfileSerializer(serializers.ModelSerializer):
    """Owner-facing staff profile with user contact details and all linked service IDs."""

    user_id = serializers.IntegerField(source="user.id", read_only=True)
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    role = serializers.CharField(source="user.role", read_only=True)
    service_ids = serializers.SerializerMethodField()

    class Meta:
        model = StaffProfile
        fields = (
            "id",
            "user_id",
            "full_name",
            "email",
            "phone",
            "role",
            "specialization",
            "bio",
            "avg_rating",
            "is_active",
            "joined_at",
            "service_ids",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.IntegerField()))
    def get_service_ids(self, obj: StaffProfile) -> list[int]:
        return sorted(ss.service_id for ss in obj.staff_services.all())


class OwnerStaffCreateSerializer(serializers.Serializer):
    """Create a new STAFF user or link an existing user (`user_id`/`email`) to a salon."""

    user_id = serializers.IntegerField(
        min_value=1, max_value=BIGINT_MAX, required=False, allow_null=True
    )
    full_name = serializers.CharField(
        max_length=100, required=False, allow_blank=True, allow_null=True
    )
    email = serializers.EmailField(
        max_length=255, required=False, allow_blank=True, allow_null=True
    )
    phone = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True
    )
    password = serializers.CharField(
        write_only=True, required=False, allow_blank=True, allow_null=True
    )
    specialization = serializers.CharField(
        max_length=100, required=False, allow_blank=True, allow_null=True, default=""
    )
    bio = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, default=""
    )
    is_active = serializers.BooleanField(required=False, default=True)
    service_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=BIGINT_MAX), required=False
    )


class OwnerStaffUpdateSerializer(serializers.Serializer):
    """Update a salon staff member's profile, active status, and qualified services."""

    specialization = serializers.CharField(
        max_length=100, required=False, allow_blank=True, allow_null=True
    )
    bio = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    is_active = serializers.BooleanField(required=False)
    service_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=BIGINT_MAX), required=False
    )


class RevenueSeriesPointSerializer(serializers.Serializer):
    period = serializers.CharField()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    appointment_count = serializers.IntegerField()


class PeakHourPointSerializer(serializers.Serializer):
    hour = serializers.IntegerField()
    appointment_count = serializers.IntegerField()


class TopStaffPointSerializer(serializers.Serializer):
    staff_id = serializers.IntegerField()
    full_name = serializers.CharField()
    appointment_count = serializers.IntegerField()
    completed_count = serializers.IntegerField()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)


class SalonAnalyticsSerializer(serializers.Serializer):
    """Owner salon analytics summary (`daily` or `monthly`)."""

    period = serializers.CharField()
    total_revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    revenue_series = RevenueSeriesPointSerializer(many=True)
    volume_by_status = serializers.DictField(child=serializers.IntegerField())
    peak_hours = PeakHourPointSerializer(many=True)
    top_staff = TopStaffPointSerializer(many=True)
