"""
Two NEW tables. We do not change any existing table of the project.

review_ai_analysis    -> one row per review: the AI's labels + admin decision
salon_review_summaries -> one row per salon: the AI-written summary
"""

from django.conf import settings
from django.db import models

from . import conf


class Sentiment(models.TextChoices):
    POSITIVE = "positive", "Positive"
    NEUTRAL = "neutral", "Neutral"
    NEGATIVE = "negative", "Negative"


class ModerationStatus(models.TextChoices):
    OK = "OK", "OK"  # visible, nothing suspicious (or admin approved)
    PENDING_REVIEW = "PENDING_REVIEW", "Pending admin review"  # AI flagged it
    HIDDEN = "HIDDEN", "Hidden by admin"


class ReviewAnalysis(models.Model):
    review = models.OneToOneField(
        conf.REVIEW_MODEL, on_delete=models.CASCADE, related_name="ai_analysis"
    )
    sentiment = models.CharField(max_length=10, choices=Sentiment.choices)
    is_toxic = models.BooleanField(default=False)
    is_spam = models.BooleanField(default=False)
    rating_mismatch = models.BooleanField(default=False)
    reason = models.CharField(max_length=255, blank=True, default="")
    # "llm" = labelled by the AI; "rating_only" = review had no text,
    # so sentiment comes from the stars alone (no AI call needed).
    source = models.CharField(max_length=20, default="llm")

    moderation_status = models.CharField(
        max_length=20, choices=ModerationStatus.choices, default=ModerationStatus.OK
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    moderated_at = models.DateTimeField(null=True, blank=True)
    analyzed_at = models.DateTimeField()

    class Meta:
        db_table = "review_ai_analysis"
        indexes = (models.Index(fields=["moderation_status"]),)

    @property
    def is_flagged(self):
        return self.is_toxic or self.is_spam or self.rating_mismatch

    def __str__(self):
        return f"Review {self.review_id}: {self.sentiment} ({self.moderation_status})"


class SalonReviewSummary(models.Model):
    salon = models.OneToOneField(
        conf.SALON_MODEL, on_delete=models.CASCADE, related_name="ai_review_summary"
    )
    summary_text = models.TextField(null=True, blank=True)
    top_positives = models.JSONField(default=list, blank=True)
    top_complaints = models.JSONField(default=list, blank=True)
    positive_percent = models.PositiveSmallIntegerField(null=True, blank=True)
    review_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "salon_review_summaries"

    def __str__(self):
        return f"Summary for salon {self.salon_id}"
