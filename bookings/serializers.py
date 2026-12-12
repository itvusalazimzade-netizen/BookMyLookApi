from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from bookings.models import Appointment, AppointmentService, InSalonPayment


class SlotSerializer(serializers.Serializer):
    """Available booking slot window and eligible staff IDs."""

    start_datetime = serializers.DateTimeField()
    end_datetime = serializers.DateTimeField()
    available_staff_ids = serializers.ListField(child=serializers.IntegerField())


class AppointmentServiceSerializer(serializers.ModelSerializer):
    """Itemized booked service snapshot."""

    service_id = serializers.IntegerField(read_only=True)
    service_name = serializers.CharField(source="service.name", read_only=True)

    class Meta:
        model = AppointmentService
        fields = (
            "id",
            "service_id",
            "service_name",
            "price_at_booking",
            "duration_at_booking",
        )
        read_only_fields = fields


class InSalonPaymentSerializer(serializers.ModelSerializer):
    """Pay-at-Salon settlement record attached to an appointment."""

    class Meta:
        model = InSalonPayment
        fields = ("id", "amount", "method", "status", "paid_at")
        read_only_fields = fields


class AppointmentSerializer(serializers.ModelSerializer):
    """Customer appointment summary and detail representation."""

    customer_id = serializers.IntegerField(read_only=True)
    salon_id = serializers.IntegerField(read_only=True)
    salon_name = serializers.CharField(source="salon.name", read_only=True)
    staff_id = serializers.IntegerField(read_only=True, allow_null=True)
    staff_name = serializers.SerializerMethodField()
    appointment_services = AppointmentServiceSerializer(many=True, read_only=True)
    payment = InSalonPaymentSerializer(read_only=True)

    class Meta:
        model = Appointment
        fields = (
            "id",
            "confirmation_code",
            "customer_id",
            "salon_id",
            "salon_name",
            "staff_id",
            "staff_name",
            "start_datetime",
            "end_datetime",
            "status",
            "any_staff_requested",
            "total_duration_minutes",
            "estimated_total_price",
            "customer_note",
            "cancellation_reason",
            "cancelled_at",
            "created_at",
            "updated_at",
            "appointment_services",
            "payment",
        )
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_staff_name(self, obj: Appointment) -> str | None:
        if obj.staff is None:
            return None
        return obj.staff.user.full_name


class AppointmentCreateSerializer(serializers.Serializer):
    """Input payload for creating a customer appointment."""

    salon_id = serializers.IntegerField(min_value=1)
    service_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
    )
    start_datetime = serializers.DateTimeField()
    staff_id = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)
    customer_note = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        default="",
    )


class AppointmentRescheduleSerializer(serializers.Serializer):
    """Input payload for rescheduling a customer appointment."""

    new_start_datetime = serializers.DateTimeField(required=False)
    start_datetime = serializers.DateTimeField(required=False, write_only=True)
    staff_id = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)

    def validate(self, attrs):
        dt = attrs.get("new_start_datetime") or attrs.get("start_datetime")
        if dt is None:
            raise serializers.ValidationError(
                {"new_start_datetime": "new_start_datetime is required."}
            )
        attrs["new_start_datetime"] = dt
        attrs.pop("start_datetime", None)
        return attrs


class AppointmentCancelSerializer(serializers.Serializer):
    """Input payload for cancelling a customer appointment."""

    cancellation_reason = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        allow_null=True,
        default="",
    )


class VoucherCustomerSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    phone = serializers.CharField()


class VoucherSalonSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    city = serializers.CharField()
    phone = serializers.CharField()


class VoucherStaffSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    specialization = serializers.CharField()


class VoucherServiceItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    service_id = serializers.IntegerField()
    service_name = serializers.CharField()
    price_at_booking = serializers.DecimalField(max_digits=10, decimal_places=2)
    duration_at_booking = serializers.IntegerField()


class VoucherPaymentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    method = serializers.CharField()
    status = serializers.CharField()
    paid_at = serializers.DateTimeField(allow_null=True)


class VoucherSerializer(serializers.Serializer):
    """Full itemized Pay-at-Salon booking voucher representation."""

    appointment_id = serializers.IntegerField()
    confirmation_code = serializers.CharField()
    status = serializers.CharField()
    any_staff_requested = serializers.BooleanField()
    start_datetime = serializers.DateTimeField()
    end_datetime = serializers.DateTimeField()
    total_duration_minutes = serializers.IntegerField()
    estimated_total_price = serializers.DecimalField(max_digits=10, decimal_places=2)
    customer_note = serializers.CharField()
    customer = VoucherCustomerSerializer()
    salon = VoucherSalonSerializer()
    staff = VoucherStaffSerializer(allow_null=True)
    appointment_services = VoucherServiceItemSerializer(many=True)
    payment = VoucherPaymentSerializer(allow_null=True)


class StaffScheduleAppointmentSerializer(AppointmentSerializer):
    """Appointment representation for staff schedules including customer details."""

    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    customer_phone = serializers.CharField(source="customer.phone", read_only=True)

    class Meta(AppointmentSerializer.Meta):
        fields = AppointmentSerializer.Meta.fields + ("customer_name", "customer_phone")
        read_only_fields = fields


class AppointmentStatusUpdateSerializer(serializers.Serializer):
    """Input payload for staff/owner appointment status transitions."""

    status = serializers.ChoiceField(choices=Appointment.Status.choices)


class InSalonPaymentSettleSerializer(serializers.Serializer):
    """Input payload for settling an in-salon payment (`UNPAID -> PAID`)."""

    method = serializers.ChoiceField(choices=InSalonPayment.Method.choices)
    status = serializers.ChoiceField(choices=InSalonPayment.Status.choices)


class InSalonPaymentDetailSerializer(InSalonPaymentSerializer):
    """Detailed payment response including `appointment_id`."""

    appointment_id = serializers.IntegerField(read_only=True)

    class Meta(InSalonPaymentSerializer.Meta):
        fields = ("id", "appointment_id", "amount", "method", "status", "paid_at")
        read_only_fields = fields
