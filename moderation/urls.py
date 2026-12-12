from django.urls import path

from moderation.views import (
    AdminAuditLogListView,
    AdminCategoryDetailView,
    AdminCategoryListCreateView,
    AdminSalonListView,
    AdminSalonReviewView,
    AdminUserListView,
    AdminUserModerateView,
)

urlpatterns = [
    path("admin/salons/", AdminSalonListView.as_view(), name="admin-salon-list"),
    path(
        "admin/salons/<int:salon_id>/review/",
        AdminSalonReviewView.as_view(),
        name="admin-salon-review",
    ),
    path("admin/users/", AdminUserListView.as_view(), name="admin-user-list"),
    path(
        "admin/users/<int:user_id>/moderate/",
        AdminUserModerateView.as_view(),
        name="admin-user-moderate",
    ),
    path("admin/audit-logs/", AdminAuditLogListView.as_view(), name="admin-audit-log-list"),
    path(
        "admin/categories/",
        AdminCategoryListCreateView.as_view(),
        name="admin-category-list-create",
    ),
    path(
        "admin/categories/<int:category_id>/",
        AdminCategoryDetailView.as_view(),
        name="admin-category-detail",
    ),
]
