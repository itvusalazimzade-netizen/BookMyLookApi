from django.urls import path

from bookings.views import (
    AppointmentCancelView,
    AppointmentDetailView,
    AppointmentListCreateView,
    AppointmentRescheduleView,
    AppointmentVoucherView,
    SalonSlotsView,
)

urlpatterns = [
    path("salons/<int:salon_id>/slots/", SalonSlotsView.as_view(), name="salon-slots"),
    path("appointments/", AppointmentListCreateView.as_view(), name="appointment-list-create"),
    path(
        "appointments/<int:appointment_id>/",
        AppointmentDetailView.as_view(),
        name="appointment-detail",
    ),
    path(
        "appointments/<int:appointment_id>/voucher/",
        AppointmentVoucherView.as_view(),
        name="appointment-voucher",
    ),
    path(
        "appointments/<int:appointment_id>/reschedule/",
        AppointmentRescheduleView.as_view(),
        name="appointment-reschedule",
    ),
    path(
        "appointments/<int:appointment_id>/cancel/",
        AppointmentCancelView.as_view(),
        name="appointment-cancel",
    ),
]
