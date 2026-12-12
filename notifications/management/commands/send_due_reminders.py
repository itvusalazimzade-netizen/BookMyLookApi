from django.core.management.base import BaseCommand

from notifications.services import send_due_reminders


class Command(BaseCommand):
    help = "Dispatch 2-hour reminder notifications for upcoming CONFIRMED appointments."

    def handle(self, *args, **options):
        count = send_due_reminders()
        self.stdout.write(
            self.style.SUCCESS(f"Dispatched {count} reminder notification(s).")
        )
