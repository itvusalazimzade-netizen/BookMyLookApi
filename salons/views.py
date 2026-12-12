from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsCustomer
from salons.serializers import (
    FavoriteCreateSerializer,
    FavoriteSerializer,
    SalonDetailSerializer,
    SalonListSerializer,
    ServiceCategorySerializer,
)
from salons.services import (
    add_favorite,
    get_public_salon_detail,
    list_active_categories,
    list_customer_favorites,
    list_public_salons,
    remove_favorite,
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
