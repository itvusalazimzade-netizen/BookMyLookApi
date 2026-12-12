import os
import sys
from pathlib import Path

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

        exe_name = Path(sys.argv[0]).name.lower() if sys.argv else ""
        if exe_name == "pytest" or exe_name.startswith("pytest."):
            return

        if exe_name in {"manage.py", "django-admin", "django-admin.exe", "django-admin.py"}:
            is_runserver = len(sys.argv) > 1 and sys.argv[1] == "runserver"
            is_worker_or_noreload = (
                os.environ.get("RUN_MAIN") == "true" or "--noreload" in sys.argv
            )
            if not (is_runserver and is_worker_or_noreload):
                return

        from notifications.scheduler import start_scheduler

        start_scheduler()
