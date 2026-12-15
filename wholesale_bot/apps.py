from django.apps import AppConfig


class WholesaleBotConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wholesale_bot'
    verbose_name = 'Telegram — оптовые покупатели'

    def ready(self):
        from . import sale_delivery  # noqa: F401
