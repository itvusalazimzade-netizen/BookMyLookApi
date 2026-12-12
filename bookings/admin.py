from django.contrib import admin

from bookings.models import Appointment, AppointmentService, InSalonPayment


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "confirmation_code",
        "salon",
        "customer",
        "staff",
        "status",
        "start_datetime",
        "end_datetime",
        "estimated_total_price",
    )
    list_filter = ("status", "any_staff_requested", "salon")
    search_fields = (
        "confirmation_code",
        "customer__email",
        "customer__full_name",
        "salon__name",
    )
    autocomplete_fields = ("customer", "salon", "staff")
    readonly_fields = ("created_at", "updated_at")


@admin.register(AppointmentService)
class AppointmentServiceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "appointment",
        "service",
        "price_at_booking",
        "duration_at_booking",
    )
    autocomplete_fields = ("appointment", "service")


@admin.register(InSalonPayment)
class InSalonPaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "appointment", "amount", "method", "status", "paid_at")
    list_filter = ("status", "method")
    autocomplete_fields = ("appointment",)
