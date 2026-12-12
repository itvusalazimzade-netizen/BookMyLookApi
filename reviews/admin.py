from django.contrib import admin

from reviews.models import Review, ReviewPhoto


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ("id", "appointment", "salon", "staff", "customer", "rating", "created_at")
    list_filter = ("rating", "salon")
    search_fields = ("customer__email", "customer__full_name", "salon__name", "comment")
    autocomplete_fields = ("appointment", "customer", "salon", "staff")
    readonly_fields = ("created_at",)


@admin.register(ReviewPhoto)
class ReviewPhotoAdmin(admin.ModelAdmin):
    list_display = ("id", "review", "image_url")
    autocomplete_fields = ("review",)
