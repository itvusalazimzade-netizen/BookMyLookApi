from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, permissions
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ModerationStatus, ReviewAnalysis, SalonReviewSummary
from .serializers import (
    FlaggedReviewSerializer,
    ModerateReviewSerializer,
    SalonReviewSummarySerializer,
)
from .services import _salon_model, moderate_review


class IsPlatformAdmin(permissions.BasePermission):
    """Only users with role ADMIN (same rule as the rest of the project)."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and getattr(user, "role", None) == "ADMIN")


class SalonReviewSummaryView(APIView):
    """GET /api/ai/salons/{salon_id}/review-summary/  (public, for the mobile app)"""

    permission_classes = (permissions.AllowAny,)
    serializer_class = SalonReviewSummarySerializer

    @extend_schema(
        tags=["AI insights"],
        summary="AI summary of a salon's reviews",
        responses=SalonReviewSummarySerializer,
    )
    def get(self, request, salon_id):
        salon = get_object_or_404(
            _salon_model(),
            pk=salon_id,
            status="APPROVED",
            owner__is_active=True,
        )
        summary = SalonReviewSummary.objects.filter(salon=salon).first()
        if summary is None:
            # Not generated yet: return an empty but valid object,
            # so the mobile app can simply hide the card.
            return Response(
                {
                    "salon_id": salon.pk,
                    "summary_text": None,
                    "top_positives": [],
                    "top_complaints": [],
                    "positive_percent": None,
                    "review_count": 0,
                    "updated_at": None,
                }
            )
        return Response(SalonReviewSummarySerializer(summary).data)


class FlaggedReviewListView(generics.ListAPIView):
    """GET /api/ai/admin/flagged-reviews/?status=PENDING_REVIEW|OK|HIDDEN|ALL"""

    permission_classes = (IsPlatformAdmin,)
    serializer_class = FlaggedReviewSerializer
    filter_backends = ()  # filtering is done by the `status` query parameter below
    VALID_STATUSES = {
        ModerationStatus.PENDING_REVIEW,
        ModerationStatus.OK,
        ModerationStatus.HIDDEN,
        "ALL",
    }

    @extend_schema(
        tags=["AI insights"],
        summary="Reviews flagged by the AI (admin only)",
        parameters=[
            OpenApiParameter(
                "status",
                OpenApiTypes.STR,
                enum=["PENDING_REVIEW", "OK", "HIDDEN", "ALL"],
                description="Moderation status to show (default PENDING_REVIEW)",
            )
        ],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ReviewAnalysis.objects.none()
        qs = ReviewAnalysis.objects.select_related("review", "review__salon").filter(
            Q(is_toxic=True) | Q(is_spam=True) | Q(rating_mismatch=True)
        )
        raw_status = self.request.query_params.get("status")
        status_param = (
            raw_status.strip().upper()
            if raw_status is not None and raw_status.strip()
            else ModerationStatus.PENDING_REVIEW
        )
        if status_param not in self.VALID_STATUSES:
            raise ValidationError(
                {"status": "status must be PENDING_REVIEW, OK, HIDDEN, or ALL."}
            )
        if status_param != "ALL":
            qs = qs.filter(moderation_status=status_param)
        return qs.order_by("-analyzed_at")


class ModerateReviewView(APIView):
    """PATCH /api/ai/admin/flagged-reviews/{review_id}/
    body: {"moderation_status": "OK" | "HIDDEN", "note": "optional"}"""

    permission_classes = (IsPlatformAdmin,)
    serializer_class = ModerateReviewSerializer

    @extend_schema(
        tags=["AI insights"],
        summary="Approve or hide a flagged review (admin only)",
        request=ModerateReviewSerializer,
        responses=FlaggedReviewSerializer,
    )
    def patch(self, request, review_id):
        analysis = get_object_or_404(
            ReviewAnalysis.objects.select_related("review", "review__salon"),
            review_id=review_id,
        )
        serializer = ModerateReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        moderate_review(
            analysis,
            request.user,
            serializer.validated_data["moderation_status"],
            serializer.validated_data.get("note", ""),
        )
        return Response(FlaggedReviewSerializer(analysis).data)
