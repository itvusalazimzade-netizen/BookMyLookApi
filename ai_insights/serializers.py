from rest_framework import serializers

from .models import ModerationStatus, ReviewAnalysis, SalonReviewSummary


class SalonReviewSummarySerializer(serializers.ModelSerializer):
    salon_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = SalonReviewSummary
        fields = (
            "salon_id",
            "summary_text",
            "top_positives",
            "top_complaints",
            "positive_percent",
            "review_count",
            "updated_at",
        )


class FlaggedReviewSerializer(serializers.ModelSerializer):
    review_id = serializers.IntegerField(read_only=True)
    rating = serializers.IntegerField(source="review.rating", read_only=True)
    comment = serializers.CharField(source="review.comment", read_only=True)
    salon_id = serializers.IntegerField(source="review.salon_id", read_only=True)
    salon_name = serializers.CharField(source="review.salon.name", read_only=True)
    created_at = serializers.DateTimeField(source="review.created_at", read_only=True)
    is_flagged = serializers.BooleanField(read_only=True)

    class Meta:
        model = ReviewAnalysis
        fields = (
            "review_id",
            "rating",
            "comment",
            "salon_id",
            "salon_name",
            "created_at",
            "sentiment",
            "is_toxic",
            "is_spam",
            "rating_mismatch",
            "is_flagged",
            "reason",
            "moderation_status",
            "moderated_at",
            "analyzed_at",
        )


class ModerateReviewSerializer(serializers.Serializer):
    moderation_status = serializers.ChoiceField(
        choices=[ModerationStatus.OK, ModerationStatus.HIDDEN]
    )
    note = serializers.CharField(required=False, allow_blank=True, max_length=255)
