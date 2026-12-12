from django.urls import path

from bookings.views import (
    AppointmentCancelView,
    AppointmentDetailView,
    AppointmentListCreateView,
    AppointmentRescheduleView,
    AppointmentVoucherView,
    SalonSlotsView,
    StaffAppointmentPaymentView,
    StaffAppointmentStatusView,
    StaffScheduleView,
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
    path("staff/schedule/", StaffScheduleView.as_view(), name="staff-schedule"),
    path(
        "staff/appointments/<int:appointment_id>/status/",
        StaffAppointmentStatusView.as_view(),
        name="staff-appointment-status",
    ),
    path(
        "staff/appointments/<int:appointment_id>/payment/",
        StaffAppointmentPaymentView.as_view(),
        name="staff-appointment-payment",
    ),
]
