"""Перенос только файлов Маркета с проверкой Диска и сохранением исходников для отката."""
import hashlib
import json
from pathlib import Path
import shutil

from django.apps import apps
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import models, transaction

from core.external_policy import require_live_operation
from yandex_market.disk_client import DiskClient
from yandex_market.disk_media import _lock_integration, card_folder, disk_token, storage_signature
from yandex_market.draft_images import normalized_image, read_local_image
from yandex_market.models import Media, YandexCardDraft, YandexCardImport, YandexDraftImage
from yandex_market.services import audit
from yandex_market.storage import is_disk_name, reference_name, YandexDiskStorage


def local_references(name):
    for model in apps.get_models():
        for field in model._meta.local_fields:
            if isinstance(field, models.FileField) and model.objects.filter(**{field.name: name}).exists():
                yield model._meta.label + "." + field.name


class Command(BaseCommand):
    help = "План переноса файлов Маркета. --apply загружает на Диск; --remove-local убирает только проверенные локальные копии."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--remove-local", action="store_true")
        parser.add_argument("--backup-dir")

    def handle(self, *args, **options):
        require_live_operation("yandex_disk_transfer")
        targets = [(item, "image", item.draft) for item in YandexDraftImage.objects.select_related("draft__integration", "draft__cd", "draft__tech")]
        targets += [(item, "image", item.connection) for item in Media.objects.select_related("connection__integration", "connection__cd", "connection__tech")]
        targets += [(item, "archive", item.draft) for item in YandexCardImport.objects.select_related("draft__integration", "draft__cd", "draft__tech")]
        targets = [(item, field, parent) for item, field, parent in targets if getattr(item, field).name and not is_disk_name(getattr(item, field).name)]
        self.stdout.write(f"Локальных ссылок Маркета для переноса: {len(targets)}.")
        if not options["apply"]:
            for item, field, _ in targets:
                self.stdout.write(f"{item._meta.label} {item.pk}: {getattr(item, field).name}")
            return
        if not options["backup_dir"]:
            raise CommandError("Укажите --backup-dir внутри каталога backups с согласованной копией БД.")
        backup = Path(options["backup_dir"]).resolve()
        if not backup.is_relative_to((Path(settings.BASE_DIR) / "backups").resolve()) or not (backup / "current.sqlite3").is_file():
            raise CommandError("Нет согласованной копии БД в выбранном каталоге backups.")
        report = backup / "disk_transfer.json"
        entries = json.loads(report.read_text("utf-8")) if report.exists() else []
        media_root = Path(settings.MEDIA_ROOT).resolve()
        for item, field, parent in targets:
            old_name = getattr(item, field).name
            local = (media_root / old_name).resolve()
            if not old_name.startswith(("yandex/drafts/", "yandex/products/", "yandex/ai_imports/")) or not local.is_relative_to(media_root):
                raise CommandError("Перенос остановлен: файл находится вне каталогов Маркета.")
            if not local.is_file():
                raise CommandError("Отсутствует исходный файл Маркета; локальное удаление не выполнялось.")
            saved = backup / "original_media" / old_name
            saved.parent.mkdir(parents=True, exist_ok=True)
            if saved.exists() and saved.read_bytes() != local.read_bytes():
                raise CommandError("Исходный файл изменён после резервирования.")
            shutil.copy2(local, saved)
            integration = parent.integration
            version = storage_signature(integration)
            client = DiskClient(disk_token(integration))
            archive = field == "archive"
            data = local.read_bytes() if archive else normalized_image(read_local_image(getattr(item, field)))
            if archive:
                path = client.store_archive(card_folder(parent.product), item.pk.hex, data)
                meta = {"path": path, "sha256": hashlib.sha256(data).hexdigest()}
            else:
                publish = not isinstance(item, YandexDraftImage) or bool(item.rights_confirmed_by_id)
                meta = client.publish_image(card_folder(parent.product), data, publish=publish)
            # Проверяем реальные байты Диска до изменения ссылки в БД и удаления файла.
            client.download(meta["path"], max_size=(50 if archive else 10) * 1024 * 1024, sha256=meta["sha256"])
            new_name = reference_name(integration, meta["path"])
            cache = {**meta, "version": version, "name": new_name}
            with transaction.atomic():
                _lock_integration(integration.pk, version)
                current = type(item).objects.get(pk=item.pk)
                if getattr(current, field).name != old_name:
                    raise CommandError("Файл изменён другим процессом; перенос остановлен.")
                setattr(current, field, new_name)
                fields = [field]
                if isinstance(item, YandexDraftImage):
                    current.source = {**current.source, "yandex_disk": cache}
                    fields.append("source")
                    draft = YandexCardDraft.objects.get(pk=item.draft_id)
                    draft.revision += 1
                    draft.save(update_fields=["revision", "updated_at"])
                elif isinstance(item, Media):
                    link = type(parent).objects.get(pk=parent.pk)
                    old_cache = link.last_sent_state.get("disk_media", {})
                    files = [row for row in old_cache.get("files", []) if row.get("id") != item.pk]
                    files.append({**cache, "id": item.pk})
                    link.last_sent_state = {**link.last_sent_state, "disk_media": {**old_cache, "files": files}}
                    link.revision += 1
                    link.save(update_fields=["last_sent_state", "revision"])
                current.save(update_fields=fields)
                audit(integration, None, "disk_file_moved", item.pk, model=item._meta.label, sha256=meta["sha256"])
            entry = {"model": item._meta.label, "pk": str(item.pk), "field": field, "before": old_name,
                "after": new_name, "sha256": meta["sha256"], "original_sha256": hashlib.sha256(local.read_bytes()).hexdigest(), "local_removed": False}
            entries.append(entry)
            report.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
            self.stdout.write(f"Перенесён и проверен: {item._meta.label} {item.pk}.")
        if options["remove_local"]:
            for entry in entries:
                old_name = entry["before"]
                path = (media_root / old_name).resolve()
                saved = (backup / "original_media" / old_name).resolve()
                if not path.is_relative_to(media_root) or not saved.is_relative_to(backup):
                    raise CommandError("Небезопасный путь в журнале переноса.")
                if path.exists() and not list(local_references(old_name)):
                    current = apps.get_model(entry["model"]).objects.get(pk=entry["pk"])
                    if getattr(current, entry["field"]).name != entry["after"]:
                        raise CommandError("Текущая ссылка отличается от проверенного результата переноса.")
                    if not saved.is_file() or hashlib.sha256(saved.read_bytes()).hexdigest() != entry["original_sha256"]:
                        raise CommandError("Исходный файл для отката не подтверждён.")
                    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["original_sha256"]:
                        raise CommandError("Локальный файл изменился после переноса; он сохранён.")
                    with YandexDiskStorage().open(entry["after"], "rb") as stream:
                        if hashlib.sha256(stream.read()).hexdigest() != entry["sha256"]:
                            raise CommandError("Проверка содержимого Диска перед очисткой не пройдена.")
                    default_storage.delete(old_name)
                    entry["local_removed"] = True
                    report.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        self.stdout.write(f"Журнал: {report}. Перенос не отправлял цены, остатки или карточки на Маркет.")
