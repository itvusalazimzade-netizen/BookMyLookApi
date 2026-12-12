from datetime import date, datetime

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsCustomer, IsStaffOrSalonOwner
from bookings.serializers import (
    AppointmentCancelSerializer,
    AppointmentCreateSerializer,
    AppointmentRescheduleSerializer,
    AppointmentSerializer,
    AppointmentStatusUpdateSerializer,
    InSalonPaymentDetailSerializer,
    InSalonPaymentSettleSerializer,
    SlotSerializer,
    StaffScheduleAppointmentSerializer,
    VoucherSerializer,
)
from bookings.services import (
    cancel_appointment,
    compute_available_slots,
    create_appointment,
    get_customer_appointment,
    get_staff_schedule,
    get_voucher_data,
    list_customer_appointments,
    reschedule_appointment,
    settle_in_salon_payment,
    update_appointment_status,
)
from config.exceptions import BusinessRuleError


def _parse_slot_query_params(query_params):
    raw_date = (query_params.get("date") or "").strip()
    if not raw_date:
        raise BusinessRuleError({"date": "date query parameter (YYYY-MM-DD) is required."})
    try:
        target_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise BusinessRuleError({"date": "Invalid date format. Expected YYYY-MM-DD."}) from exc

    raw_items = query_params.getlist("service_ids")
    if not raw_items:
        raise BusinessRuleError({"service_ids": "service_ids query parameter is required."})

    service_ids: list[int] = []
    for item in raw_items:
        for part in item.split(","):
            cleaned = part.strip()
            if not cleaned:
                raise BusinessRuleError({"service_ids": "service_ids contains an empty value."})
            try:
                val = int(cleaned)
            except ValueError as exc:
                raise BusinessRuleError(
                    {"service_ids": "service_ids must be positive integers."}
                ) from exc
            if val <= 0:
                raise BusinessRuleError({"service_ids": "service_ids must be positive integers."})
            service_ids.append(val)

    raw_staff = query_params.get("staff_id")
    staff_id: int | None = None
    if raw_staff is not None and raw_staff.strip() != "":
        try:
            staff_id = int(raw_staff.strip())
        except ValueError as exc:
            raise BusinessRuleError({"staff_id": "staff_id must be a positive integer."}) from exc
        if staff_id <= 0:
            raise BusinessRuleError({"staff_id": "staff_id must be a positive integer."})

    return target_date, service_ids, staff_id


@extend_schema(
    tags=["Bookings"],
    parameters=[
        OpenApiParameter(
            name="date",
            type=str,
            location=OpenApiParameter.QUERY,
            required=True,
            description="Target booking date in YYYY-MM-DD format (Asia/Baku).",
        ),
        OpenApiParameter(
            name="service_ids",
            type=str,
            location=OpenApiParameter.QUERY,
            required=True,
            description="Comma-separated list of active service IDs belonging to the salon.",
        ),
        OpenApiParameter(
            name="staff_id",
            type=int,
            location=OpenApiParameter.QUERY,
            required=False,
            description="Optional specific staff profile ID.",
        ),
    ],
    responses={200: SlotSerializer(many=True)},
)
class SalonSlotsView(APIView):
    """Compute real-time 15-minute bookable slot windows for an approved salon."""

    permission_classes = (AllowAny,)

    def get(self, request, salon_id: int):
        target_date, service_ids, staff_id = _parse_slot_query_params(request.query_params)
        slots = compute_available_slots(
            salon_id=salon_id,
            target_date=target_date,
            service_ids=service_ids,
            staff_id=staff_id,
        )
        return Response(SlotSerializer(slots, many=True).data, status=status.HTTP_200_OK)


class AppointmentListCreateView(GenericAPIView):
    """List authenticated customer appointments or create a new locked booking."""

    permission_classes = (IsCustomer,)
    serializer_class = AppointmentSerializer
    filter_backends = ()

    @extend_schema(
        tags=["Bookings"],
        parameters=[
            OpenApiParameter(
                name="status",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter appointments by status.",
            ),
        ],
        responses={200: AppointmentSerializer(many=True)},
    )
    def get(self, request):
        queryset = list_customer_appointments(
            request.user,
            status_filter=request.query_params.get("status"),
        )
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(AppointmentSerializer(page, many=True).data)
        return Response(
            AppointmentSerializer(queryset, many=True).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Bookings"],
        request=AppointmentCreateSerializer,
        responses={201: AppointmentSerializer},
    )
    def post(self, request):
        serializer = AppointmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        appointment = create_appointment(
            customer=request.user,
            **serializer.validated_data,
        )
        return Response(
            AppointmentSerializer(appointment).data,
            status=status.HTTP_201_CREATED,
        )


@extend_schema(tags=["Bookings"], responses={200: AppointmentSerializer})
class AppointmentDetailView(APIView):
    """Retrieve a single appointment owned by the authenticated customer."""

    permission_classes = (IsCustomer,)

    def get(self, request, appointment_id: int):
        appointment = get_customer_appointment(request.user, appointment_id)
        return Response(AppointmentSerializer(appointment).data, status=status.HTTP_200_OK)


@extend_schema(tags=["Bookings"], responses={200: VoucherSerializer})
class AppointmentVoucherView(APIView):
    """Return the itemized Pay-at-Salon booking voucher for an appointment."""

    permission_classes = (IsCustomer,)

    def get(self, request, appointment_id: int):
        voucher = get_voucher_data(request.user, appointment_id)
        return Response(VoucherSerializer(voucher).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Bookings"],
    request=AppointmentRescheduleSerializer,
    responses={200: AppointmentSerializer},
)
class AppointmentRescheduleView(GenericAPIView):
    """Reschedule a customer's appointment >= 2 hours before its current start time."""

    permission_classes = (IsCustomer,)
    serializer_class = AppointmentRescheduleSerializer

    def post(self, request, appointment_id: int):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        appointment = reschedule_appointment(
            customer=request.user,
            appointment_id=appointment_id,
            new_start_datetime=serializer.validated_data["new_start_datetime"],
            staff_id=serializer.validated_data.get("staff_id"),
        )
        return Response(AppointmentSerializer(appointment).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Bookings"],
    request=AppointmentCancelSerializer,
    responses={200: AppointmentSerializer},
)
class AppointmentCancelView(GenericAPIView):
    """Cancel a customer's appointment >= 2 hours before its start time."""

    permission_classes = (IsCustomer,)
    serializer_class = AppointmentCancelSerializer

    def post(self, request, appointment_id: int):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        appointment = cancel_appointment(
            customer=request.user,
            appointment_id=appointment_id,
            cancellation_reason=serializer.validated_data.get("cancellation_reason") or "",
        )
        return Response(AppointmentSerializer(appointment).data, status=status.HTTP_200_OK)


def _parse_optional_date(raw_value: str | None, param_name: str) -> date | None:
    if raw_value is None or raw_value.strip() == "":
        return None
    try:
        return datetime.strptime(raw_value.strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise BusinessRuleError(
            {param_name: f"Invalid {param_name} format. Expected YYYY-MM-DD."}
        ) from exc


class StaffScheduleView(GenericAPIView):
    """List appointments assigned to the authenticated user's active staff profile."""

    permission_classes = (IsStaffOrSalonOwner,)
    serializer_class = StaffScheduleAppointmentSerializer
    filter_backends = ()

    @extend_schema(
        tags=["Staff Portal"],
        parameters=[
            OpenApiParameter(
                name="from",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Inclusive start date filter (YYYY-MM-DD, Asia/Baku).",
            ),
            OpenApiParameter(
                name="to",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Inclusive end date filter (YYYY-MM-DD, Asia/Baku).",
            ),
        ],
        responses={200: StaffScheduleAppointmentSerializer(many=True)},
    )
    def get(self, request):
        from_date = _parse_optional_date(request.query_params.get("from"), "from")
        to_date = _parse_optional_date(request.query_params.get("to"), "to")
        queryset = get_staff_schedule(request.user, from_date=from_date, to_date=to_date)
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(
                StaffScheduleAppointmentSerializer(page, many=True).data
            )
        return Response(
            StaffScheduleAppointmentSerializer(queryset, many=True).data,
            status=status.HTTP_200_OK,
        )


@extend_schema(
    tags=["Staff Portal"],
    request=AppointmentStatusUpdateSerializer,
    responses={200: AppointmentSerializer},
)
class StaffAppointmentStatusView(GenericAPIView):
    """Update an appointment's status (callable by salon STAFF or OWNER)."""

    permission_classes = (IsStaffOrSalonOwner,)
    serializer_class = AppointmentStatusUpdateSerializer

    def patch(self, request, appointment_id: int):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        appointment = update_appointment_status(
            request.user,
            appointment_id,
            serializer.validated_data["status"],
        )
        return Response(AppointmentSerializer(appointment).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Staff Portal"],
    request=InSalonPaymentSettleSerializer,
    responses={200: InSalonPaymentDetailSerializer},
)
class StaffAppointmentPaymentView(GenericAPIView):
    """Settle an appointment's Pay-at-Salon payment (`UNPAID -> PAID`)."""

    permission_classes = (IsStaffOrSalonOwner,)
    serializer_class = InSalonPaymentSettleSerializer

    def patch(self, request, appointment_id: int):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = settle_in_salon_payment(
            request.user,
            appointment_id,
            serializer.validated_data["method"],
            serializer.validated_data["status"],
        )
        return Response(InSalonPaymentDetailSerializer(payment).data, status=status.HTTP_200_OK)
