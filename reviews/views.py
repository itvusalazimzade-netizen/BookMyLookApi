from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts.permissions import IsCustomer
from reviews.serializers import ReviewCreateSerializer, ReviewSerializer
from reviews.services import create_review, list_salon_reviews


@extend_schema(
    tags=["Reviews"],
    request=ReviewCreateSerializer,
    responses={201: ReviewSerializer},
)
class ReviewCreateView(GenericAPIView):
    """Submit a verified review (and optional photos) for a COMPLETED appointment."""

    permission_classes = (IsCustomer,)
    serializer_class = ReviewCreateSerializer

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uploaded_photos = (
            list(request.FILES.getlist("review_photos"))
            or list(request.FILES.getlist("photos"))
            or list(serializer.validated_data.get("review_photos") or [])
        )
        review = create_review(
            customer=request.user,
            appointment_id=serializer.validated_data["appointment_id"],
            rating=serializer.validated_data["rating"],
            comment=serializer.validated_data.get("comment") or "",
            photos=uploaded_photos,
            photo_urls=serializer.validated_data.get("photo_urls") or (),
        )
        return Response(ReviewSerializer(review).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["Reviews"], responses={200: ReviewSerializer(many=True)})
class SalonReviewListView(ListAPIView):
    """List paginated verified reviews with photos for an approved salon."""

    permission_classes = (AllowAny,)
    serializer_class = ReviewSerializer
    filter_backends = ()

    def get_queryset(self):
        return list_salon_reviews(self.kwargs["salon_id"])
