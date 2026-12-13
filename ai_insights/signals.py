"""
Connects our feature to the existing project WITHOUT editing its code.

Django sends a "post_save" signal every time a Review is saved. We listen
for it and, when the review is new, start the AI analysis.
"""

from django.apps import apps
from django.db.models.signals import post_save

from . import conf


def on_review_saved(sender, instance, created, **kwargs):
    if not created or kwargs.get("raw"):  # raw=True when loading fixtures
        return
    if not conf.auto_analyze_new_reviews():
        return
    from .services import schedule_review_processing

    schedule_review_processing(instance)


def connect():
    Review = apps.get_model(conf.REVIEW_MODEL)
    post_save.connect(on_review_saved, sender=Review, dispatch_uid="ai_insights_review_saved")
