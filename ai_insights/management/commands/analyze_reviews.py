"""
python manage.py analyze_reviews            -> analyze reviews that have no analysis yet
python manage.py analyze_reviews --all      -> re-analyze every review
python manage.py analyze_reviews --salon-id 3

Use it once after deploying (for the seeded reviews), and optionally
schedule it daily to retry anything that failed.
"""

import time

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError

from ai_insights import conf
from ai_insights.llm_client import LLMError, is_configured
from ai_insights.services import analyze_review, summarize_salon


class Command(BaseCommand):
    help = "Run AI sentiment/moderation on reviews and refresh salon summaries."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Re-analyze all reviews")
        parser.add_argument("--salon-id", type=int, help="Only this salon")
        parser.add_argument(
            "--delay",
            type=float,
            default=1.0,
            help="Seconds to wait between AI calls (free-tier rate limits)",
        )

    def handle(self, *args, **options):
        if not is_configured():
            raise CommandError("GEMINI_API_KEY is not set.")

        Review = apps.get_model(conf.REVIEW_MODEL)
        Salon = apps.get_model(conf.SALON_MODEL)

        reviews = Review.objects.select_related("salon").order_by("id")
        if options["salon_id"]:
            reviews = reviews.filter(salon_id=options["salon_id"])
        if not options["all"]:
            reviews = reviews.filter(ai_analysis__isnull=True)

        done, failed, salon_ids = 0, 0, set()
        for review in reviews:
            try:
                analyze_review(review)
                done += 1
                salon_ids.add(review.salon_id)
            except LLMError as exc:
                failed += 1
                self.stderr.write(f"Review {review.pk}: {exc}")
            time.sleep(options["delay"])

        if options["salon_id"]:
            salon_ids.add(options["salon_id"])
        elif options["all"]:
            salon_ids |= set(Review.objects.values_list("salon_id", flat=True).distinct())

        for salon in Salon.objects.filter(pk__in=salon_ids):
            try:
                summarize_salon(salon)
                self.stdout.write(f"Summary updated for salon {salon.pk} ({salon.name})")
            except LLMError as exc:
                self.stderr.write(f"Salon {salon.pk}: {exc}")
            time.sleep(options["delay"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Analyzed {done} reviews ({failed} failed), "
                f"refreshed {len(salon_ids)} salon summaries."
            )
        )
