from django.apps import AppConfig


class AiInsightsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ai_insights"
    verbose_name = "AI review insights"

    def ready(self):
        from . import signals

        signals.connect()
