from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsCustomer, IsOwner, IsStaffOrSalonOwner
from config.exceptions import BusinessRuleError
from salons.serializers import (
    FavoriteCreateSerializer,
    FavoriteSerializer,
    OperatingHoursBulkUpsertSerializer,
    OwnerSalonSerializer,
    OwnerSalonWriteSerializer,
    OwnerServiceWriteSerializer,
    OwnerStaffCreateSerializer,
    OwnerStaffProfileSerializer,
    OwnerStaffUpdateSerializer,
    PublicServiceSerializer,
    SalonAnalyticsSerializer,
    SalonDetailSerializer,
    SalonListSerializer,
    SalonOperatingHourSerializer,
    SalonPhotoDeleteSerializer,
    SalonPhotoSerializer,
    SalonPhotoUploadSerializer,
    ServiceCategorySerializer,
    StaffPortfolioPhotoCreateSerializer,
    StaffPortfolioPhotoSerializer,
    StaffShiftSerializer,
    StaffShiftWriteSerializer,
    StaffTimeOffCreateSerializer,
    StaffTimeOffSerializer,
)
from salons.services import (
    add_favorite,
    add_owner_staff,
    add_salon_photo,
    create_owner_salon,
    create_owner_service,
    create_staff_portfolio_photo,
    create_staff_shift,
    create_staff_time_off,
    delete_owner_service,
    delete_owner_staff,
    delete_salon_photo,
    delete_staff_portfolio_photo,
    delete_staff_shift,
    delete_staff_time_off,
    get_active_staff_profile_for_user,
    get_owned_salon,
    get_owner_service,
    get_owner_staff_profile,
    get_public_salon_detail,
    get_salon_analytics,
    list_active_categories,
    list_customer_favorites,
    list_owner_salons,
    list_owner_services,
    list_owner_staff,
    list_public_salons,
    list_salon_photos,
    list_staff_portfolio_photos,
    list_staff_shifts,
    list_staff_time_off,
    remove_favorite,
    update_owner_salon,
    update_owner_service,
    update_owner_staff,
    update_staff_shift,
    upsert_operating_hours,
)


@extend_schema(tags=["Discovery"])
class CategoryListView(ListAPIView):
    """List active service categories for public salon discovery."""

    permission_classes = (AllowAny,)
    serializer_class = ServiceCategorySerializer
    filter_backends = ()

    def get_queryset(self):
        return list_active_categories()


@extend_schema(
    tags=["Discovery"],
    parameters=[
        OpenApiParameter(name="search", type=str, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="city", type=str, location=OpenApiParameter.QUERY),
        OpenApiParameter(
            name="gender_type",
            type=str,
            enum=["MEN", "WOMEN", "UNISEX"],
            location=OpenApiParameter.QUERY,
        ),
        OpenApiParameter(name="category_id", type=int, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="min_rating", type=float, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="min_price", type=float, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="max_price", type=float, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="lat", type=float, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="lng", type=float, location=OpenApiParameter.QUERY),
        OpenApiParameter(name="radius_km", type=float, location=OpenApiParameter.QUERY),
    ],
)
class SalonListView(ListAPIView):
    """Discover approved salons with filtering and optional Haversine distance sorting."""

    permission_classes = (AllowAny,)
    serializer_class = SalonListSerializer
    filter_backends = ()

    def get_queryset(self):
        return list_public_salons(self.request.query_params)


@extend_schema(tags=["Discovery"], responses={200: SalonDetailSerializer})
class SalonDetailView(APIView):
    """Retrieve full public details for an approved salon."""

    permission_classes = (AllowAny,)

    def get(self, request, salon_id: int):
        salon = get_public_salon_detail(salon_id)
        return Response(SalonDetailSerializer(salon).data, status=status.HTTP_200_OK)


class FavoriteListCreateView(GenericAPIView):
    """List customer favorites or idempotently favorite an approved salon."""

    permission_classes = (IsCustomer,)
    serializer_class = FavoriteSerializer
    filter_backends = ()

    @extend_schema(tags=["Favorites"], responses={200: FavoriteSerializer(many=True)})
    def get(self, request):
        queryset = list_customer_favorites(request.user)
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = FavoriteSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        return Response(FavoriteSerializer(queryset, many=True).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["Favorites"],
        request=FavoriteCreateSerializer,
        responses={200: FavoriteSerializer, 201: FavoriteSerializer},
    )
    def post(self, request):
        serializer = FavoriteCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        favorite, created = add_favorite(request.user, serializer.validated_data["salon_id"])
        return Response(
            FavoriteSerializer(favorite).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


@extend_schema(tags=["Favorites"], responses={204: None})
class FavoriteDeleteView(APIView):
    """Remove a salon from the authenticated customer's favorites."""

    permission_classes = (IsCustomer,)

    def delete(self, request, salon_id: int):
        remove_favorite(request.user, salon_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _paginated_response(view: GenericAPIView, queryset, serializer_cls):
    page = view.paginate_queryset(queryset)
    if page is not None:
        return view.get_paginated_response(serializer_cls(page, many=True).data)
    return Response(serializer_cls(queryset, many=True).data, status=status.HTTP_200_OK)


class _BaseStaffShiftListCreateView(GenericAPIView):
    serializer_class = StaffShiftSerializer
    filter_backends = ()

    def _resolve_staff(self, request, **kwargs):
        raise NotImplementedError

    def get(self, request, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        return _paginated_response(self, list_staff_shifts(staff), StaffShiftSerializer)

    def post(self, request, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        serializer = StaffShiftWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shift = create_staff_shift(staff, **serializer.validated_data)
        return Response(StaffShiftSerializer(shift).data, status=status.HTTP_201_CREATED)


class _BaseStaffShiftDetailView(GenericAPIView):
    serializer_class = StaffShiftWriteSerializer
    filter_backends = ()

    def _resolve_staff(self, request, **kwargs):
        raise NotImplementedError

    def patch(self, request, shift_id: int, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        serializer = StaffShiftWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        shift = update_staff_shift(staff, shift_id, **serializer.validated_data)
        return Response(StaffShiftSerializer(shift).data, status=status.HTTP_200_OK)

    def delete(self, request, shift_id: int, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        delete_staff_shift(staff, shift_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class _BaseStaffTimeOffListCreateView(GenericAPIView):
    serializer_class = StaffTimeOffSerializer
    filter_backends = ()

    def _resolve_staff(self, request, **kwargs):
        raise NotImplementedError

    def get(self, request, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        return _paginated_response(self, list_staff_time_off(staff), StaffTimeOffSerializer)

    def post(self, request, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        serializer = StaffTimeOffCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entry = create_staff_time_off(
            staff,
            start_datetime=serializer.validated_data["start_datetime"],
            end_datetime=serializer.validated_data["end_datetime"],
            off_type=serializer.validated_data["type"],
            reason=serializer.validated_data.get("reason") or "",
        )
        return Response(StaffTimeOffSerializer(entry).data, status=status.HTTP_201_CREATED)


class _BaseStaffTimeOffDetailView(APIView):
    def _resolve_staff(self, request, **kwargs):
        raise NotImplementedError

    def delete(self, request, time_off_id: int, **kwargs):
        staff = self._resolve_staff(request, **kwargs)
        delete_staff_time_off(staff, time_off_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class StaffShiftListCreateView(_BaseStaffShiftListCreateView):
    """List or create recurring shifts for the authenticated staff member."""

    permission_classes = (IsStaffOrSalonOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_active_staff_profile_for_user(request.user)

    @extend_schema(tags=["Staff Portal"], responses={200: StaffShiftSerializer(many=True)})
    def get(self, request, **kwargs):
        return super().get(request, **kwargs)

    @extend_schema(
        tags=["Staff Portal"],
        request=StaffShiftWriteSerializer,
        responses={201: StaffShiftSerializer},
    )
    def post(self, request, **kwargs):
        return super().post(request, **kwargs)


class StaffShiftDetailView(_BaseStaffShiftDetailView):
    """Update or delete a recurring shift owned by the authenticated staff member."""

    permission_classes = (IsStaffOrSalonOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_active_staff_profile_for_user(request.user)

    @extend_schema(
        tags=["Staff Portal"],
        request=StaffShiftWriteSerializer,
        responses={200: StaffShiftSerializer},
    )
    def patch(self, request, shift_id: int, **kwargs):
        return super().patch(request, shift_id=shift_id, **kwargs)

    @extend_schema(tags=["Staff Portal"], responses={204: None})
    def delete(self, request, shift_id: int, **kwargs):
        return super().delete(request, shift_id=shift_id, **kwargs)


class StaffTimeOffListCreateView(_BaseStaffTimeOffListCreateView):
    """List or create time-off intervals for the authenticated staff member."""

    permission_classes = (IsStaffOrSalonOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_active_staff_profile_for_user(request.user)

    @extend_schema(tags=["Staff Portal"], responses={200: StaffTimeOffSerializer(many=True)})
    def get(self, request, **kwargs):
        return super().get(request, **kwargs)

    @extend_schema(
        tags=["Staff Portal"],
        request=StaffTimeOffCreateSerializer,
        responses={201: StaffTimeOffSerializer},
    )
    def post(self, request, **kwargs):
        return super().post(request, **kwargs)


@extend_schema(tags=["Staff Portal"], responses={204: None})
class StaffTimeOffDetailView(_BaseStaffTimeOffDetailView):
    """Delete a time-off interval owned by the authenticated staff member."""

    permission_classes = (IsStaffOrSalonOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_active_staff_profile_for_user(request.user)


class StaffPortfolioPhotoListCreateView(GenericAPIView):
    """List or upload/link portfolio photos for the authenticated staff member."""

    permission_classes = (IsStaffOrSalonOwner,)
    serializer_class = StaffPortfolioPhotoSerializer
    filter_backends = ()

    @extend_schema(
        tags=["Staff Portal"],
        responses={200: StaffPortfolioPhotoSerializer(many=True)},
    )
    def get(self, request):
        staff = get_active_staff_profile_for_user(request.user)
        return _paginated_response(
            self, list_staff_portfolio_photos(staff), StaffPortfolioPhotoSerializer
        )

    @extend_schema(
        tags=["Staff Portal"],
        request=StaffPortfolioPhotoCreateSerializer,
        responses={201: StaffPortfolioPhotoSerializer},
    )
    def post(self, request):
        staff = get_active_staff_profile_for_user(request.user)
        serializer = StaffPortfolioPhotoCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded_file = (
            serializer.validated_data.get("image")
            or request.FILES.get("photo")
            or request.FILES.get("file")
        )
        photo = create_staff_portfolio_photo(
            staff,
            uploaded_file=uploaded_file,
            image_url=serializer.validated_data.get("image_url"),
            caption=serializer.validated_data.get("caption") or "",
        )
        return Response(StaffPortfolioPhotoSerializer(photo).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["Staff Portal"], responses={204: None})
class StaffPortfolioPhotoDetailView(APIView):
    """Delete a portfolio photo owned by the authenticated staff member."""

    permission_classes = (IsStaffOrSalonOwner,)

    def delete(self, request, photo_id: int):
        staff = get_active_staff_profile_for_user(request.user)
        delete_staff_portfolio_photo(staff, photo_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerSalonListCreateView(GenericAPIView):
    """List owned salons or submit a new salon for admin moderation (`PENDING`)."""

    permission_classes = (IsOwner,)
    serializer_class = OwnerSalonSerializer
    filter_backends = ()

    @extend_schema(tags=["Owner Portal"], responses={200: OwnerSalonSerializer(many=True)})
    def get(self, request):
        return _paginated_response(self, list_owner_salons(request.user), OwnerSalonSerializer)

    @extend_schema(
        tags=["Owner Portal"],
        request=OwnerSalonWriteSerializer,
        responses={201: OwnerSalonSerializer},
    )
    def post(self, request):
        serializer = OwnerSalonWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        salon = create_owner_salon(request.user, serializer.validated_data)
        return Response(OwnerSalonSerializer(salon).data, status=status.HTTP_201_CREATED)


class OwnerSalonDetailView(GenericAPIView):
    """Retrieve or update an owned salon (resets `CHANGES_REQUESTED` -> `PENDING`)."""

    permission_classes = (IsOwner,)
    serializer_class = OwnerSalonSerializer

    @extend_schema(tags=["Owner Portal"], responses={200: OwnerSalonSerializer})
    def get(self, request, salon_id: int):
        salon = get_owned_salon(request.user, salon_id)
        return Response(OwnerSalonSerializer(salon).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["Owner Portal"],
        request=OwnerSalonWriteSerializer,
        responses={200: OwnerSalonSerializer},
    )
    def patch(self, request, salon_id: int):
        serializer = OwnerSalonWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        salon = update_owner_salon(request.user, salon_id, serializer.validated_data)
        return Response(OwnerSalonSerializer(salon).data, status=status.HTTP_200_OK)


@extend_schema(
    tags=["Owner Portal"],
    request=OperatingHoursBulkUpsertSerializer,
    responses={200: SalonOperatingHourSerializer(many=True)},
)
class OwnerSalonOperatingHoursView(APIView):
    """Bulk upsert a salon's 7-day operating-hours schedule (`0 = Mon .. 6 = Sun`)."""

    permission_classes = (IsOwner,)

    def put(self, request, salon_id: int):
        raw_payload = (
            {"operating_hours": request.data}
            if isinstance(request.data, list)
            else request.data
        )
        serializer = OperatingHoursBulkUpsertSerializer(data=raw_payload)
        serializer.is_valid(raise_exception=True)
        hours = upsert_operating_hours(
            request.user,
            salon_id,
            serializer.validated_data["operating_hours"],
        )
        return Response(
            SalonOperatingHourSerializer(hours, many=True).data,
            status=status.HTTP_200_OK,
        )


class OwnerSalonPhotoListCreateView(GenericAPIView):
    """List, upload/link, or remove gallery photos for an owned salon."""

    permission_classes = (IsOwner,)
    serializer_class = SalonPhotoSerializer
    filter_backends = ()

    @extend_schema(tags=["Owner Portal"], responses={200: SalonPhotoSerializer(many=True)})
    def get(self, request, salon_id: int):
        return _paginated_response(
            self, list_salon_photos(request.user, salon_id), SalonPhotoSerializer
        )

    @extend_schema(
        tags=["Owner Portal"],
        request=SalonPhotoUploadSerializer,
        responses={201: SalonPhotoSerializer},
    )
    def post(self, request, salon_id: int):
        serializer = SalonPhotoUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded_file = (
            serializer.validated_data.get("image")
            or request.FILES.get("photo")
            or request.FILES.get("file")
        )
        photo = add_salon_photo(
            request.user,
            salon_id,
            uploaded_file=uploaded_file,
            image_url=serializer.validated_data.get("image_url"),
        )
        return Response(SalonPhotoSerializer(photo).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=["Owner Portal"],
        operation_id="owner_salons_photos_delete_by_query",
        parameters=[
            OpenApiParameter(
                name="photo_id",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Salon photo ID to delete (may alternatively be sent in JSON body).",
            ),
        ],
        request=SalonPhotoDeleteSerializer,
        responses={204: None},
    )
    def delete(self, request, salon_id: int):
        raw_photo_id = request.query_params.get("photo_id")
        if raw_photo_id is None and isinstance(request.data, dict):
            raw_photo_id = request.data.get("photo_id")
        try:
            photo_id = int(raw_photo_id)
        except (TypeError, ValueError) as exc:
            raise BusinessRuleError({"photo_id": "Valid photo_id is required."}) from exc
        if photo_id <= 0 or photo_id > 9223372036854775807:
            raise BusinessRuleError({"photo_id": "photo_id must be a valid positive integer."})
        delete_salon_photo(request.user, salon_id, photo_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=["Owner Portal"], responses={204: None})
class OwnerSalonPhotoDetailView(APIView):
    """Delete a specific gallery photo from an owned salon."""

    permission_classes = (IsOwner,)

    def delete(self, request, salon_id: int, photo_id: int):
        delete_salon_photo(request.user, salon_id, photo_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerSalonServiceListCreateView(GenericAPIView):
    """List or create services for an owned salon."""

    permission_classes = (IsOwner,)
    serializer_class = PublicServiceSerializer
    filter_backends = ()

    @extend_schema(tags=["Owner Portal"], responses={200: PublicServiceSerializer(many=True)})
    def get(self, request, salon_id: int):
        return _paginated_response(
            self, list_owner_services(request.user, salon_id), PublicServiceSerializer
        )

    @extend_schema(
        tags=["Owner Portal"],
        request=OwnerServiceWriteSerializer,
        responses={201: PublicServiceSerializer},
    )
    def post(self, request, salon_id: int):
        serializer = OwnerServiceWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        service = create_owner_service(request.user, salon_id, serializer.validated_data)
        return Response(PublicServiceSerializer(service).data, status=status.HTTP_201_CREATED)


class OwnerSalonServiceDetailView(GenericAPIView):
    """Retrieve, update, or delete (soft-deactivate if booked) an owned salon's service."""

    permission_classes = (IsOwner,)
    serializer_class = OwnerServiceWriteSerializer

    @extend_schema(tags=["Owner Portal"], responses={200: PublicServiceSerializer})
    def get(self, request, salon_id: int, service_id: int):
        service = get_owner_service(request.user, salon_id, service_id)
        return Response(PublicServiceSerializer(service).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["Owner Portal"],
        request=OwnerServiceWriteSerializer,
        responses={200: PublicServiceSerializer},
    )
    def patch(self, request, salon_id: int, service_id: int):
        serializer = OwnerServiceWriteSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        service = update_owner_service(
            request.user, salon_id, service_id, serializer.validated_data
        )
        return Response(PublicServiceSerializer(service).data, status=status.HTTP_200_OK)

    @extend_schema(tags=["Owner Portal"], responses={204: None})
    def delete(self, request, salon_id: int, service_id: int):
        delete_owner_service(request.user, salon_id, service_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerSalonStaffListCreateView(GenericAPIView):
    """List staff or provision/link a staff member (including owner self-assign)."""

    permission_classes = (IsOwner,)
    serializer_class = OwnerStaffProfileSerializer
    filter_backends = ()

    @extend_schema(
        tags=["Owner Portal"],
        responses={200: OwnerStaffProfileSerializer(many=True)},
    )
    def get(self, request, salon_id: int):
        return _paginated_response(
            self, list_owner_staff(request.user, salon_id), OwnerStaffProfileSerializer
        )

    @extend_schema(
        tags=["Owner Portal"],
        request=OwnerStaffCreateSerializer,
        responses={201: OwnerStaffProfileSerializer},
    )
    def post(self, request, salon_id: int):
        serializer = OwnerStaffCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        staff = add_owner_staff(request.user, salon_id, serializer.validated_data)
        return Response(
            OwnerStaffProfileSerializer(staff).data, status=status.HTTP_201_CREATED
        )


class OwnerSalonStaffDetailView(GenericAPIView):
    """Retrieve, update, or remove/deactivate a staff member on an owned salon."""

    permission_classes = (IsOwner,)
    serializer_class = OwnerStaffProfileSerializer

    @extend_schema(tags=["Owner Portal"], responses={200: OwnerStaffProfileSerializer})
    def get(self, request, salon_id: int, staff_id: int):
        staff = get_owner_staff_profile(request.user, salon_id, staff_id)
        return Response(OwnerStaffProfileSerializer(staff).data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["Owner Portal"],
        request=OwnerStaffUpdateSerializer,
        responses={200: OwnerStaffProfileSerializer},
    )
    def patch(self, request, salon_id: int, staff_id: int):
        serializer = OwnerStaffUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        staff = update_owner_staff(
            request.user, salon_id, staff_id, serializer.validated_data
        )
        return Response(OwnerStaffProfileSerializer(staff).data, status=status.HTTP_200_OK)

    @extend_schema(tags=["Owner Portal"], responses={204: None})
    def delete(self, request, salon_id: int, staff_id: int):
        delete_owner_staff(request.user, salon_id, staff_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerStaffShiftListCreateView(_BaseStaffShiftListCreateView):
    """Owner-managed shifts list/create for a specific salon staff member."""

    permission_classes = (IsOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_owner_staff_profile(request.user, kwargs["salon_id"], kwargs["staff_id"])

    @extend_schema(tags=["Owner Portal"], responses={200: StaffShiftSerializer(many=True)})
    def get(self, request, salon_id: int, staff_id: int):
        return super().get(request, salon_id=salon_id, staff_id=staff_id)

    @extend_schema(
        tags=["Owner Portal"],
        request=StaffShiftWriteSerializer,
        responses={201: StaffShiftSerializer},
    )
    def post(self, request, salon_id: int, staff_id: int):
        return super().post(request, salon_id=salon_id, staff_id=staff_id)


class OwnerStaffShiftDetailView(_BaseStaffShiftDetailView):
    """Owner-managed shift update/delete for a specific salon staff member."""

    permission_classes = (IsOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_owner_staff_profile(request.user, kwargs["salon_id"], kwargs["staff_id"])

    @extend_schema(
        tags=["Owner Portal"],
        request=StaffShiftWriteSerializer,
        responses={200: StaffShiftSerializer},
    )
    def patch(self, request, salon_id: int, staff_id: int, shift_id: int):
        return super().patch(request, shift_id=shift_id, salon_id=salon_id, staff_id=staff_id)

    @extend_schema(tags=["Owner Portal"], responses={204: None})
    def delete(self, request, salon_id: int, staff_id: int, shift_id: int):
        return super().delete(request, shift_id=shift_id, salon_id=salon_id, staff_id=staff_id)


class OwnerStaffTimeOffListCreateView(_BaseStaffTimeOffListCreateView):
    """Owner-managed time-off list/create for a specific salon staff member."""

    permission_classes = (IsOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_owner_staff_profile(request.user, kwargs["salon_id"], kwargs["staff_id"])

    @extend_schema(tags=["Owner Portal"], responses={200: StaffTimeOffSerializer(many=True)})
    def get(self, request, salon_id: int, staff_id: int):
        return super().get(request, salon_id=salon_id, staff_id=staff_id)

    @extend_schema(
        tags=["Owner Portal"],
        request=StaffTimeOffCreateSerializer,
        responses={201: StaffTimeOffSerializer},
    )
    def post(self, request, salon_id: int, staff_id: int):
        return super().post(request, salon_id=salon_id, staff_id=staff_id)


@extend_schema(tags=["Owner Portal"], responses={204: None})
class OwnerStaffTimeOffDetailView(_BaseStaffTimeOffDetailView):
    """Owner-managed time-off delete for a specific salon staff member."""

    permission_classes = (IsOwner,)

    def _resolve_staff(self, request, **kwargs):
        return get_owner_staff_profile(request.user, kwargs["salon_id"], kwargs["staff_id"])


@extend_schema(
    tags=["Owner Portal"],
    parameters=[
        OpenApiParameter(
            name="period",
            type=str,
            enum=["daily", "monthly"],
            location=OpenApiParameter.QUERY,
            required=False,
            description="Revenue series aggregation granularity ('daily' or 'monthly').",
        ),
    ],
    responses={200: SalonAnalyticsSerializer},
)
class OwnerSalonAnalyticsView(APIView):
    """Return owner revenue, appointment volume, peak hours, and top staff analytics."""

    permission_classes = (IsOwner,)

    def get(self, request, salon_id: int):
        period = request.query_params.get("period", "daily")
        analytics = get_salon_analytics(request.user, salon_id, period=period)
        return Response(SalonAnalyticsSerializer(analytics).data, status=status.HTTP_200_OK)
