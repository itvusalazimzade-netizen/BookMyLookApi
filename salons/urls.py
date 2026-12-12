from django.urls import path

from salons.views import (
    CategoryListView,
    FavoriteDeleteView,
    FavoriteListCreateView,
    SalonDetailView,
    SalonListView,
)

urlpatterns = [
    path("categories/", CategoryListView.as_view(), name="category-list"),
    path("salons/", SalonListView.as_view(), name="salon-list"),
    path("salons/<int:salon_id>/", SalonDetailView.as_view(), name="salon-detail"),
    path("favorites/", FavoriteListCreateView.as_view(), name="favorite-list-create"),
    path(
        "favorites/<int:salon_id>/",
        FavoriteDeleteView.as_view(),
        name="favorite-delete",
    ),
]
