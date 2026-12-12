from django.contrib import admin

from notifications.models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "appointment", "type", "title", "is_read", "sent_at")
    list_filter = ("type", "is_read")
    search_fields = ("user__email", "title", "body")
    autocomplete_fields = ("user", "appointment")
    readonly_fields = ("sent_at",)
