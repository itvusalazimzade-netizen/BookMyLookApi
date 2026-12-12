from django.contrib import admin
from django.contrib.auth.hashers import identify_hasher

from accounts.models import DeviceToken, User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "email",
        "full_name",
        "phone",
        "role",
        "is_active",
        "created_at",
        "last_login",
    )
    list_filter = ("role", "is_active")
    search_fields = ("email", "full_name", "phone")
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "last_login")

    def save_model(self, request, obj, form, change):
        if obj.password:
            try:
                identify_hasher(obj.password)
            except ValueError:
                obj.set_password(obj.password)
        super().save_model(request, obj, form, change)


@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "platform", "expo_push_token", "created_at")
    list_filter = ("platform",)
    search_fields = ("user__email", "expo_push_token")
    autocomplete_fields = ("user",)
    readonly_fields = ("created_at",)
