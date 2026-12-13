"""
All settings for the ai_insights app in one place.

Every value has a safe default, so the app works without touching
settings.py. To change a value, add it to settings.py or to the
environment (.env locally, "Environment" tab on Render).
"""

import os

from django.conf import settings


def get(name, default=None):
    """Read a setting from settings.py first, then from the environment."""
    if hasattr(settings, name):
        return getattr(settings, name)
    return os.environ.get(name, default)


# --- Which models of the main project we connect to -----------------------
# Change these ONLY if the project's apps/models have different names.
REVIEW_MODEL = get("AI_INSIGHTS_REVIEW_MODEL", "reviews.Review")
SALON_MODEL = get("AI_INSIGHTS_SALON_MODEL", "salons.Salon")
AUDIT_LOG_MODEL = get("AI_INSIGHTS_AUDIT_LOG_MODEL", "moderation.AuditLog")


def gemini_api_key():
    return get("GEMINI_API_KEY", "") or ""


def gemini_model():
    # "gemini-flash-latest" always points to Google's current Flash model.
    return get("GEMINI_MODEL", "gemini-flash-latest")


def summary_language():
    return get("AI_INSIGHTS_SUMMARY_LANGUAGE", "English")


def run_in_background():
    """True on the server (the user never waits for the AI).
    Tests set this to False so everything runs step by step."""
    value = get("AI_INSIGHTS_RUN_IN_BACKGROUND", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no")
    return bool(value)


def auto_analyze_new_reviews():
    """Analyze every new review automatically right after it is saved."""
    value = get("AI_INSIGHTS_AUTO_ANALYZE", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no")
    return bool(value)


# How many of the newest reviews are sent to the AI to write a salon summary.
MAX_REVIEWS_IN_SUMMARY = 40
