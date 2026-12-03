"""Очистка только истёкших технических ZIP; история импорта сохраняется."""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from yandex_market.models import YandexCardImport


class Command(BaseCommand):
    help = "Показать истёкшие AI ZIP; --apply удаляет только их файлы из штатного хранилища."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        count = 0
        for item in YandexCardImport.objects.filter(expires_at__lte=timezone.now()).exclude(archive="").iterator():
            count += 1
            if options["apply"]:
                with transaction.atomic():
                    current = YandexCardImport.objects.select_for_update().get(pk=item.pk)
                    if current.archive and current.expires_at <= timezone.now():
                        storage, name = current.archive.storage, current.archive.name
                        storage.delete(name)
                        current.archive = ""
                        current.save(update_fields=["archive"])
        self.stdout.write(f"Истёкших архивов: {count}. Удаление файлов: {'да' if options['apply'] else 'нет'}.")
