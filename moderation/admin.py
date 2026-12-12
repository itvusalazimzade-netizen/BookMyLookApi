from django.contrib import admin

from moderation.models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("id", "actor", "action", "target_type", "target_id", "created_at")
    list_filter = ("action", "target_type")
    search_fields = ("actor__email", "action", "target_type")
    autocomplete_fields = ("actor",)
    readonly_fields = ("created_at",)
