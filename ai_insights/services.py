"""
Business logic of the AI feature (the project uses the pattern
View -> services.py -> Model, so all logic lives here).

Main functions:
  classify_review_text(comment, rating)  -> dict      (no database, easy to test)
  analyze_review(review)                 -> ReviewAnalysis
  summarize_salon(salon)                 -> SalonReviewSummary
  schedule_review_processing(review)     -> runs both in the background
  moderate_review(analysis, admin, status)
"""

import logging
import threading

from django.apps import apps
from django.db import close_old_connections, transaction
from django.utils import timezone

from reviews.services import recalculate_review_ratings

from . import conf
from .llm_client import LLMError, SafetyBlockedError, ask_llm_json, is_configured
from .models import ModerationStatus, ReviewAnalysis, SalonReviewSummary, Sentiment
from .prompts import (
    ANALYSIS_RESPONSE_SCHEMA,
    SUMMARY_RESPONSE_SCHEMA,
    build_analysis_prompt,
    build_summary_prompt,
)

logger = logging.getLogger(__name__)

VALID_SENTIMENTS = {s.value for s in Sentiment}


def _review_model():
    return apps.get_model(conf.REVIEW_MODEL)


def _salon_model():
    return apps.get_model(conf.SALON_MODEL)


# ---------------------------------------------------------------------------
# 1. Classifying one review (pure logic, no database)
# ---------------------------------------------------------------------------


def sentiment_from_rating(rating):
    if rating >= 4:
        return Sentiment.POSITIVE.value
    if rating == 3:
        return Sentiment.NEUTRAL.value
    return Sentiment.NEGATIVE.value


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("1", "true", "yes"):
            return True
        if normalized in ("", "0", "false", "no", "null", "none"):
            return False
        raise LLMError(f"Invalid boolean value from model: {value!r}")
    if isinstance(value, (int, float)):
        return bool(value)
    if value is None:
        return False
    raise LLMError(f"Invalid boolean type from model: {type(value).__name__}")


def normalize_analysis(raw, rating):
    """Check and clean the AI's answer. Never trust model output blindly."""
    sentiment = str(raw.get("sentiment", "")).strip().lower()
    if sentiment not in VALID_SENTIMENTS:
        raise LLMError(f"Invalid sentiment from model: {sentiment!r}")

    rating_mismatch = _as_bool(raw.get("rating_mismatch", False))
    # Safety net that does not depend on the AI: 4-5 stars with a negative
    # text, or 1-2 stars with a positive text, is always a mismatch.
    if (rating >= 4 and sentiment == "negative") or (rating <= 2 and sentiment == "positive"):
        rating_mismatch = True

    return {
        "sentiment": sentiment,
        "is_toxic": _as_bool(raw.get("is_toxic", False)),
        "is_spam": _as_bool(raw.get("is_spam", False)),
        "rating_mismatch": rating_mismatch,
        "reason": str(raw.get("reason", ""))[:255],
        "source": "llm",
    }


def classify_review_text(comment, rating):
    """Return the labels for one review.

    Reviews with no text are labelled from the stars only (no AI call, no cost).
    """
    comment = (comment or "").strip()
    if not comment:
        return {
            "sentiment": sentiment_from_rating(rating),
            "is_toxic": False,
            "is_spam": False,
            "rating_mismatch": False,
            "reason": "No text; sentiment taken from the star rating.",
            "source": "rating_only",
        }
    try:
        raw = ask_llm_json(
            build_analysis_prompt(comment, rating),
            response_schema=ANALYSIS_RESPONSE_SCHEMA,
            allow_harmful_input=True,
        )
    except SafetyBlockedError:
        return {
            "sentiment": Sentiment.NEGATIVE.value,
            "is_toxic": True,
            "is_spam": False,
            "rating_mismatch": rating >= 4,
            "reason": "Flagged automatically: review text triggered AI safety filters.",
            "source": "llm_safety_block",
        }
    return normalize_analysis(raw, rating)


def needs_admin_review(result):
    return result["is_toxic"] or result["is_spam"] or result["rating_mismatch"]


# ---------------------------------------------------------------------------
# 2. Saving the analysis of one review
# ---------------------------------------------------------------------------


def analyze_review(review):
    """Ask the AI about one review and save the result (create or update)."""
    result = classify_review_text(review.comment, review.rating)
    new_status = (
        ModerationStatus.PENDING_REVIEW if needs_admin_review(result) else ModerationStatus.OK
    )

    existing = ReviewAnalysis.objects.filter(review=review).first()
    if existing and existing.moderated_by_id:
        # An admin already decided about this review: keep their decision.
        new_status = existing.moderation_status

    analysis, _ = ReviewAnalysis.objects.update_or_create(
        review=review,
        defaults={**result, "moderation_status": new_status, "analyzed_at": timezone.now()},
    )
    return analysis


# ---------------------------------------------------------------------------
# 3. Summary for a salon
# ---------------------------------------------------------------------------


def _clean_list(value, limit=3):
    if not isinstance(value, list):
        return []
    return [str(item)[:120] for item in value if str(item).strip()][:limit]


def summarize_salon(salon):
    """Recompute the salon's summary from its visible reviews."""
    Review = _review_model()
    visible_reviews = (
        Review.objects.filter(salon=salon)
        .exclude(ai_analysis__moderation_status=ModerationStatus.HIDDEN)
        .order_by("-created_at")
    )
    review_count = visible_reviews.count()

    # Percentage of positive reviews is computed by plain code, not by the AI,
    # so this number is always exact.
    analyses = ReviewAnalysis.objects.filter(review__salon=salon).exclude(
        moderation_status=ModerationStatus.HIDDEN
    )
    analysed = analyses.count()
    positives = analyses.filter(sentiment=Sentiment.POSITIVE).count()
    positive_percent = round(100 * positives / analysed) if analysed else None

    texts = []
    for r_rating, r_comment in visible_reviews.exclude(comment="").values_list(
        "rating", "comment"
    ):
        if (r_comment or "").strip():
            texts.append((r_rating, r_comment))
            if len(texts) >= conf.MAX_REVIEWS_IN_SUMMARY:
                break

    defaults = {"review_count": review_count, "positive_percent": positive_percent}
    if texts:
        raw = ask_llm_json(
            build_summary_prompt(salon.name, texts, conf.summary_language()),
            response_schema=SUMMARY_RESPONSE_SCHEMA,
        )
        summary = str(raw.get("summary", "")).strip()
        if not summary:
            raise LLMError("Model returned an empty summary")
        defaults.update(
            summary_text=summary,
            top_positives=_clean_list(raw.get("top_positives")),
            top_complaints=_clean_list(raw.get("top_complaints")),
        )
    else:
        defaults.update(summary_text=None, top_positives=[], top_complaints=[])

    summary_obj, _ = SalonReviewSummary.objects.update_or_create(salon=salon, defaults=defaults)
    return summary_obj


# ---------------------------------------------------------------------------
# 4. Running the AI work without slowing down the user
# ---------------------------------------------------------------------------


def _run_safely(func, *args):
    """Run a job and log errors instead of crashing. The AI is an extra
    feature: if it fails, the review is still saved and the nightly
    `analyze_reviews` command will retry."""
    try:
        func(*args)
    except LLMError as exc:
        logger.warning("AI insights skipped: %s", exc)
    except Exception:  # never let the AI feature break the main app
        logger.exception("AI insights job failed")


def _in_background(func, *args):
    def target():
        close_old_connections()
        try:
            _run_safely(func, *args)
        finally:
            close_old_connections()

    if conf.run_in_background():
        threading.Thread(target=target, daemon=True).start()
    else:
        _run_safely(func, *args)


def process_new_review(review_id):
    Review = _review_model()
    review = Review.objects.select_related("salon").get(pk=review_id)
    analyze_review(review)
    summarize_salon(review.salon)


def refresh_salon_summary(salon_id):
    summarize_salon(_salon_model().objects.get(pk=salon_id))


def schedule_review_processing(review):
    """Called automatically when a new review is saved (see signals.py).
    Waits until the database transaction is committed, then runs the AI
    work so the customer's request returns immediately."""
    if not is_configured():
        logger.info("GEMINI_API_KEY not set; review %s not analyzed", review.pk)
        return
    transaction.on_commit(lambda: _in_background(process_new_review, review.pk))


def _has_visible_text_reviews(salon_id):
    Review = _review_model()
    comments = (
        Review.objects.filter(salon_id=salon_id)
        .exclude(ai_analysis__moderation_status=ModerationStatus.HIDDEN)
        .values_list("comment", flat=True)
    )
    return any((comment or "").strip() for comment in comments)


def schedule_salon_summary(salon_id):
    if not is_configured() and _has_visible_text_reviews(salon_id):
        return
    transaction.on_commit(lambda: _in_background(refresh_salon_summary, salon_id))


# ---------------------------------------------------------------------------
# 5. Admin decision on a flagged review
# ---------------------------------------------------------------------------


def _write_audit_log(actor, analysis, old_status, new_status, note):
    """Record the admin action in the project's audit_logs table, if it exists."""
    try:
        AuditLog = apps.get_model(conf.AUDIT_LOG_MODEL)
    except (LookupError, ValueError):
        return
    try:
        with transaction.atomic():
            AuditLog.objects.create(
                actor=actor,
                action="REVIEW_MODERATED",
                target_type="REVIEW",
                target_id=analysis.review_id,
                details={
                    "from": old_status,
                    "to": new_status,
                    "note": note,
                    "ai_reason": analysis.reason,
                },
            )
    except Exception:
        logger.exception("Could not write audit log for review moderation")


@transaction.atomic
def moderate_review(analysis, admin_user, new_status, note=""):
    if new_status not in (ModerationStatus.OK, ModerationStatus.HIDDEN):
        raise ValueError("moderation_status must be OK or HIDDEN")
    old_status = analysis.moderation_status
    analysis.moderation_status = new_status
    analysis.moderated_by = admin_user
    analysis.moderated_at = timezone.now()
    analysis.save(update_fields=["moderation_status", "moderated_by", "moderated_at"])
    _write_audit_log(admin_user, analysis, old_status, new_status, note)
    recalculate_review_ratings(analysis.review.salon_id, analysis.review.staff_id)
    # Hiding/unhiding changes which reviews count, so refresh the summary.
    schedule_salon_summary(analysis.review.salon_id)
    return analysis
