from django.contrib import admin

from .models import ReviewAnalysis, SalonReviewSummary


@admin.register(ReviewAnalysis)
class ReviewAnalysisAdmin(admin.ModelAdmin):
    list_display = (
        "review",
        "sentiment",
        "is_toxic",
        "is_spam",
        "rating_mismatch",
        "moderation_status",
        "analyzed_at",
    )
    list_filter = ("sentiment", "moderation_status", "is_toxic", "is_spam", "rating_mismatch")
    search_fields = ("reason",)
    raw_id_fields = ("review", "moderated_by")


@admin.register(SalonReviewSummary)
class SalonReviewSummaryAdmin(admin.ModelAdmin):
    list_display = ("salon", "positive_percent", "review_count", "updated_at")
    raw_id_fields = ("salon",)
