from django.urls import path

from reviews.views import ReviewCreateView, SalonReviewListView

urlpatterns = [
    path("reviews/", ReviewCreateView.as_view(), name="review-create"),
    path("salons/<int:salon_id>/reviews/", SalonReviewListView.as_view(), name="salon-reviews"),
]
