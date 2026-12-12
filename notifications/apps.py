import sys

from django.apps import AppConfig
from django.conf import settings


class NotificationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "notifications"

    def ready(self) -> None:
        if not getattr(settings, "ENABLE_REMINDER_SCHEDULER", False):
            return
        if "pytest" in sys.modules:
            return
        blocked_cmds = {
            "makemigrations",
            "migrate",
            "collectstatic",
            "spectacular",
            "seed_data",
            "send_due_reminders",
            "test",
            "check",
            "showmigrations",
            "shell",
        }
        if len(sys.argv) > 1 and sys.argv[1] in blocked_cmds:
            return
        from notifications.scheduler import start_scheduler

        start_scheduler()
