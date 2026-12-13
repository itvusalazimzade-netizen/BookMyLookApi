from django.urls import path

from .views import FlaggedReviewListView, ModerateReviewView, SalonReviewSummaryView

# Included in the project's urls.py under "api/ai/"
urlpatterns = [
    path(
        "salons/<int:salon_id>/review-summary/",
        SalonReviewSummaryView.as_view(),
        name="ai-salon-review-summary",
    ),
    path(
        "admin/flagged-reviews/",
        FlaggedReviewListView.as_view(),
        name="ai-flagged-reviews",
    ),
    path(
        "admin/flagged-reviews/<int:review_id>/",
        ModerateReviewView.as_view(),
        name="ai-moderate-review",
    ),
]
