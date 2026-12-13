from io import StringIO
from unittest import mock

import pytest
from django.core.management import CommandError, call_command

from ai_insights import services
from ai_insights.models import ModerationStatus, ReviewAnalysis, SalonReviewSummary

TOXIC = {
    "sentiment": "negative",
    "is_toxic": True,
    "is_spam": False,
    "rating_mismatch": False,
    "reason": "Insults",
}
POSITIVE = {
    "sentiment": "positive",
    "is_toxic": False,
    "is_spam": False,
    "rating_mismatch": False,
    "reason": "Happy",
}
SUMMARY = {
    "summary": "Friendly staff and clean salon.",
    "top_positives": ["friendly"],
    "top_complaints": [],
}


@pytest.fixture(autouse=True)
def no_auto(settings):
    settings.AI_INSIGHTS_AUTO_ANALYZE = False


def summary_url(salon_id):
    return f"/api/ai/salons/{salon_id}/review-summary/"


FLAGGED_URL = "/api/ai/admin/flagged-reviews/"


def test_summary_empty_when_not_generated(api_client, make_salon):
    salon = make_salon()
    response = api_client.get(summary_url(salon.pk))
    assert response.status_code == 200
    assert response.data["summary_text"] is None
    assert response.data["review_count"] == 0


def test_summary_404_for_unknown_salon(api_client, db):
    assert api_client.get(summary_url(999999)).status_code == 404


@mock.patch("ai_insights.services.ask_llm_json")
def test_summary_returned_publicly(ask, api_client, make_salon, make_review):
    salon = make_salon()
    ask.return_value = POSITIVE
    services.analyze_review(make_review(salon=salon))
    ask.return_value = SUMMARY
    services.summarize_salon(salon)

    response = api_client.get(summary_url(salon.pk))
    assert response.status_code == 200
    assert response.data["summary_text"] == "Friendly staff and clean salon."
    assert response.data["positive_percent"] == 100


def test_flagged_list_requires_login(api_client, db):
    assert api_client.get(FLAGGED_URL).status_code == 401


def test_flagged_list_forbidden_for_non_admin(api_client, make_user):
    api_client.force_authenticate(user=make_user("OWNER"))
    assert api_client.get(FLAGGED_URL).status_code == 403


@mock.patch("ai_insights.services.ask_llm_json")
def test_admin_sees_only_flagged_pending(ask, admin_client, make_review):
    ask.return_value = TOXIC
    bad = services.analyze_review(make_review(rating=1, comment="rude"))
    ask.return_value = POSITIVE
    services.analyze_review(make_review(rating=5, comment="nice"))

    response = admin_client.get(FLAGGED_URL)
    assert response.status_code == 200
    items = response.data["results"] if isinstance(response.data, dict) else response.data
    assert [item["review_id"] for item in items] == [bad.review_id]
    assert items[0]["is_toxic"] is True


@mock.patch("ai_insights.services.ask_llm_json", return_value=TOXIC)
def test_admin_can_hide_review(ask, admin_client, make_review):
    analysis = services.analyze_review(make_review(rating=1, comment="rude"))
    response = admin_client.patch(
        f"{FLAGGED_URL}{analysis.review_id}/",
        {"moderation_status": "HIDDEN", "note": "Insults staff"},
        format="json",
    )
    assert response.status_code == 200
    analysis.refresh_from_db()
    assert analysis.moderation_status == ModerationStatus.HIDDEN
    assert analysis.moderated_by is not None

    hidden = admin_client.get(FLAGGED_URL + "?status=HIDDEN")
    items = hidden.data["results"] if isinstance(hidden.data, dict) else hidden.data
    assert len(items) == 1


@mock.patch("ai_insights.services.ask_llm_json", return_value=TOXIC)
def test_moderation_rejects_invalid_status(ask, admin_client, make_review):
    analysis = services.analyze_review(make_review(rating=1, comment="rude"))
    response = admin_client.patch(
        f"{FLAGGED_URL}{analysis.review_id}/", {"moderation_status": "DELETED"}, format="json"
    )
    assert response.status_code == 400


# ---- management command ----------------------------------------------------


@mock.patch("ai_insights.management.commands.analyze_reviews.time.sleep")
@mock.patch("ai_insights.services.ask_llm_json")
def test_analyze_reviews_command(ask, sleep, make_salon, make_review):
    salon = make_salon()
    make_review(salon=salon, comment="Great")
    make_review(salon=salon, comment="Nice")
    ask.side_effect = [POSITIVE, POSITIVE, SUMMARY]

    out = StringIO()
    call_command("analyze_reviews", stdout=out)
    assert ReviewAnalysis.objects.count() == 2
    assert "Analyzed 2 reviews" in out.getvalue()


@mock.patch("ai_insights.management.commands.analyze_reviews.time.sleep")
@mock.patch("ai_insights.services.ask_llm_json")
def test_analyze_reviews_command_all_and_failures(ask, sleep, make_salon, make_review):
    salon = make_salon()
    make_review(salon=salon, comment="Great")
    ask.side_effect = [services.LLMError("quota"), SUMMARY]
    out, err = StringIO(), StringIO()
    call_command("analyze_reviews", "--all", stdout=out, stderr=err)
    assert "1 failed" in out.getvalue()
    assert "quota" in err.getvalue()


def test_analyze_reviews_command_needs_key(settings, db):
    settings.GEMINI_API_KEY = ""
    with pytest.raises(CommandError):
        call_command("analyze_reviews")


def test_summary_404_for_unapproved_salon(api_client, make_salon):
    salon = make_salon()
    salon.status = "PENDING"
    salon.save(update_fields=["status"])
    assert api_client.get(summary_url(salon.pk)).status_code == 404


def test_flagged_list_rejects_invalid_status(admin_client, db):
    assert admin_client.get(FLAGGED_URL + "?status=BOGUS").status_code == 400


@mock.patch("ai_insights.services.ask_llm_json")
def test_hidden_review_excluded_from_public_reviews_and_rating(
    ask, api_client, admin_client, make_salon, make_review
):
    salon = make_salon()
    ask.return_value = POSITIVE
    good = make_review(salon=salon, rating=5, comment="Great!")
    services.analyze_review(good)
    ask.return_value = TOXIC
    bad = make_review(salon=salon, rating=1, comment="rude staff")
    bad_analysis = services.analyze_review(bad)

    hide_resp = admin_client.patch(
        f"{FLAGGED_URL}{bad_analysis.review_id}/",
        {"moderation_status": "HIDDEN", "note": "Insults"},
        format="json",
    )
    assert hide_resp.status_code == 200

    salon.refresh_from_db()
    assert str(salon.avg_rating) == "5.00"

    reviews_resp = api_client.get(f"/api/salons/{salon.pk}/reviews/")
    assert reviews_resp.status_code == 200
    items = (
        reviews_resp.data["results"]
        if isinstance(reviews_resp.data, dict)
        else reviews_resp.data
    )
    assert [item["id"] for item in items] == [good.pk]

    restore_resp = admin_client.patch(
        f"{FLAGGED_URL}{bad_analysis.review_id}/",
        {"moderation_status": "OK", "note": "Restored"},
        format="json",
    )
    assert restore_resp.status_code == 200
    salon.refresh_from_db()
    assert str(salon.avg_rating) == "3.00"


@mock.patch("ai_insights.management.commands.analyze_reviews.time.sleep")
@mock.patch("ai_insights.services.ask_llm_json")
def test_analyze_reviews_refreshes_stale_salon_summary(ask, sleep, make_salon, make_review):
    salon = make_salon()
    ask.return_value = POSITIVE
    services.analyze_review(make_review(salon=salon, rating=5, comment="Great!"))
    ask.return_value = SUMMARY
    services.summarize_salon(salon)

    ask.return_value = {
        "sentiment": "negative",
        "is_toxic": False,
        "is_spam": False,
        "rating_mismatch": False,
        "reason": "Wait time complaint",
    }
    services.analyze_review(make_review(salon=salon, rating=2, comment="Slow service"))

    # Simulate failed background summary update after the second review was analyzed.
    assert SalonReviewSummary.objects.get(salon=salon).review_count == 1

    ask.return_value = {
        "summary": "Mixed feedback on speed.",
        "top_positives": ["great"],
        "top_complaints": ["slow service"],
    }
    out = StringIO()
    call_command("analyze_reviews", stdout=out)

    summary = SalonReviewSummary.objects.get(salon=salon)
    assert summary.review_count == 2
    assert summary.positive_percent == 50
    assert "refreshed 1 salon summaries" in out.getvalue()
