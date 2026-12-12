from apscheduler.schedulers.background import BackgroundScheduler
from django.conf import settings

_scheduler: BackgroundScheduler | None = None


def start_scheduler() -> BackgroundScheduler | None:
    """Start the 2-hour reminder scheduler only when ENABLE_REMINDER_SCHEDULER is enabled."""
    global _scheduler
    if not getattr(settings, "ENABLE_REMINDER_SCHEDULER", False):
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    from notifications.services import send_due_reminders

    scheduler = BackgroundScheduler(timezone=settings.TIME_ZONE)
    scheduler.add_job(
        send_due_reminders,
        trigger="interval",
        minutes=5,
        id="send_due_reminders",
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    return scheduler


def stop_scheduler() -> None:
    """Stop the background reminder scheduler if running."""
    global _scheduler
    if _scheduler is not None:
        if _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None
