from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.response import Response

from accounts.permissions import IsAdmin
from moderation.serializers import (
    AdminCategoryWriteSerializer,
    AdminSalonReviewSerializer,
    AdminSalonSerializer,
    AdminUserModerateSerializer,
    AdminUserSerializer,
    AuditLogSerializer,
)
from moderation.services import (
    create_admin_category,
    delete_admin_category,
    get_admin_category,
    list_admin_categories,
    list_admin_salons,
    list_admin_users,
    list_audit_logs,
    moderate_user,
    review_salon,
    update_admin_category,
)
from salons.serializers import ServiceCategorySerializer


@extend_schema(
    tags=["Admin Portal"],
    parameters=[
        OpenApiParameter(
            name="status",
            type=str,
            location=OpenApiParameter.QUERY,
            required=False,
            enum=["PENDING", "APPROVED", "REJECTED", "CHANGES_REQUESTED", "SUSPENDED"],
        ),
    ],
    responses={200: AdminSalonSerializer(many=True)},
)
class AdminSalonListView(ListAPIView):
    """List salons for admin moderation, optionally filtered by status."""

    permission_classes = (IsAdmin,)
    serializer_class = AdminSalonSerializer
    filter_backends = ()

    def get_queryset(self):
        return list_admin_salons(status_filter=self.request.query_params.get("status"))


@extend_schema(
    tags=["Admin Portal"],
    request=AdminSalonReviewSerializer,
    responses={200: AdminSalonSerializer},
)
class AdminSalonReviewView(GenericAPIView):
    """Approve, reject, request changes, or suspend a salon and write an audit log."""

    permission_classes = (IsAdmin,)
    serializer_class = AdminSalonReviewSerializer

    def patch(self, request, salon_id: int):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        salon = review_salon(
            admin_user=request.user,
            salon_id=salon_id,
            new_status=serializer.validated_data["status"],
            admin_note=serializer.validated_data.get("admin_note") or "",
        )
        return Response(AdminSalonSerializer(salon).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Admin Portal"],
    parameters=[
        OpenApiParameter(
            name="role",
            type=str,
            location=OpenApiParameter.QUERY,
            required=False,
            enum=["CUSTOMER", "STAFF", "OWNER", "ADMIN"],
        ),
        OpenApiParameter(
            name="is_active",
            type=bool,
            location=OpenApiParameter.QUERY,
            required=False,
        ),
        OpenApiParameter(name="search", type=str, location=OpenApiParameter.QUERY, required=False),
    ],
    responses={200: AdminUserSerializer(many=True)},
)
class AdminUserListView(ListAPIView):
    """List platform users for admin oversight."""

    permission_classes = (IsAdmin,)
    serializer_class = AdminUserSerializer
    filter_backends = ()

    def get_queryset(self):
        return list_admin_users(
            role_filter=self.request.query_params.get("role"),
            is_active_filter=self.request.query_params.get("is_active"),
            search=self.request.query_params.get("search"),
        )


@extend_schema(
    tags=["Admin Portal"],
    request=AdminUserModerateSerializer,
    responses={200: AdminUserSerializer},
)
class AdminUserModerateView(GenericAPIView):
    """Activate or suspend a user account and record an audit log entry."""

    permission_classes = (IsAdmin,)
    serializer_class = AdminUserModerateSerializer

    def patch(self, request, user_id: int):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = moderate_user(
            admin_user=request.user,
            user_id=user_id,
            is_active=serializer.validated_data["is_active"],
            reason=serializer.validated_data.get("reason") or "",
        )
        return Response(AdminUserSerializer(user).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Admin Portal"],
    parameters=[
        OpenApiParameter(name="action", type=str, location=OpenApiParameter.QUERY, required=False),
        OpenApiParameter(
            name="target_type", type=str, location=OpenApiParameter.QUERY, required=False
        ),
    ],
    responses={200: AuditLogSerializer(many=True)},
)
class AdminAuditLogListView(ListAPIView):
    """List immutable admin governance audit logs."""

    permission_classes = (IsAdmin,)
    serializer_class = AuditLogSerializer
    filter_backends = ()

    def get_queryset(self):
        return list_audit_logs(
            action_filter=self.request.query_params.get("action"),
            target_type_filter=self.request.query_params.get("target_type"),
        )


class AdminCategoryListCreateView(GenericAPIView):
    """List all service categories or create a new service category."""

    permission_classes = (IsAdmin,)
    serializer_class = ServiceCategorySerializer
    filter_backends = ()

    @extend_schema(tags=["Admin Portal"], responses={200: ServiceCategorySerializer(many=True)})
    def get(self, request):
        queryset = list_admin_categories()
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(ServiceCategorySerializer(page, many=True).data)
        return Response(
            ServiceCategorySerializer(queryset, many=True).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Admin Portal"],
        request=AdminCategoryWriteSerializer,
        responses={201: ServiceCategorySerializer},
    )
    def post(self, request):
        serializer = AdminCategoryWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        category = create_admin_category(serializer.validated_data)
        return Response(ServiceCategorySerializer(category).data, status=status.HTTP_201_CREATED)


class AdminCategoryDetailView(GenericAPIView):
    """Retrieve, update, or delete (soft-deactivate if in use) a service category."""

    permission_classes = (IsAdmin,)
    serializer_class = AdminCategoryWriteSerializer

    @extend_schema(tags=["Admin Portal"], responses={200: ServiceCategorySerializer})
    def get(self, request, category_id: int):
        category = get_admin_category(category_id)
        return Response(ServiceCategorySerializer(category).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["Admin Portal"],
        request=AdminCategoryWriteSerializer,
        responses={200: ServiceCategorySerializer},
    )
    def patch(self, request, category_id: int):
        serializer = AdminCategoryWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        category = update_admin_category(category_id, serializer.validated_data)
        return Response(ServiceCategorySerializer(category).data, status=status.HTTP_200_OK)

    @extend_schema(tags=["Admin Portal"], responses={204: None})
    def delete(self, request, category_id: int):
        delete_admin_category(category_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
