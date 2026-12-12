from django.contrib import admin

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


@admin.register(ServiceCategory)
class ServiceCategoryAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(Salon)
class SalonAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "city", "gender_type", "status", "avg_rating", "owner")
    list_filter = ("status", "gender_type", "city")
    search_fields = ("name", "city", "tax_id", "owner__email")
    autocomplete_fields = ("owner", "reviewed_by")
    readonly_fields = ("created_at",)


@admin.register(SalonOperatingHour)
class SalonOperatingHourAdmin(admin.ModelAdmin):
    list_display = ("id", "salon", "day_of_week", "open_time", "close_time", "is_closed")
    list_filter = ("day_of_week", "is_closed")
    autocomplete_fields = ("salon",)


@admin.register(SalonPhoto)
class SalonPhotoAdmin(admin.ModelAdmin):
    list_display = ("id", "salon", "image_url", "uploaded_at")
    autocomplete_fields = ("salon",)
    readonly_fields = ("uploaded_at",)


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "salon",
        "category",
        "gender_applicability",
        "price",
        "duration_minutes",
        "is_active",
    )
    list_filter = ("is_active", "gender_applicability", "category")
    search_fields = ("name", "salon__name")
    autocomplete_fields = ("salon", "category")


@admin.register(StaffProfile)
class StaffProfileAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "salon", "specialization", "avg_rating", "is_active", "joined_at")
    list_filter = ("is_active", "salon")
    search_fields = ("user__full_name", "user__email", "specialization", "salon__name")
    autocomplete_fields = ("user", "salon")


@admin.register(StaffService)
class StaffServiceAdmin(admin.ModelAdmin):
    list_display = ("id", "staff", "service")
    autocomplete_fields = ("staff", "service")


@admin.register(StaffPortfolioPhoto)
class StaffPortfolioPhotoAdmin(admin.ModelAdmin):
    list_display = ("id", "staff", "image_url", "caption")
    autocomplete_fields = ("staff",)


@admin.register(StaffShift)
class StaffShiftAdmin(admin.ModelAdmin):
    list_display = ("id", "staff", "day_of_week", "start_time", "end_time")
    list_filter = ("day_of_week",)
    autocomplete_fields = ("staff",)


@admin.register(StaffTimeOff)
class StaffTimeOffAdmin(admin.ModelAdmin):
    list_display = ("id", "staff", "type", "start_datetime", "end_datetime")
    list_filter = ("type",)
    autocomplete_fields = ("staff",)


@admin.register(Favorite)
class FavoriteAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "salon", "created_at")
    autocomplete_fields = ("customer", "salon")
    readonly_fields = ("created_at",)
