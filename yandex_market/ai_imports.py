"""Двухшаговый импорт: закрытый предпросмотр и атомарное применение в черновик."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .ai_archives import MAX_ARCHIVE, TEXT_FIELDS, inspect_archive
from .draft_images import prepare_images, store_images
from .drafts import require_draft_access, save_draft
from .models import YandexCardImport
from .services import audit


def stage_import(draft, actor, upload):
    require_draft_access(actor, edit=True)
    if not draft.pk or draft.product.is_archived:
        raise ValidationError("Сначала сохраните черновик активного товара.")
    if upload.size > MAX_ARCHIVE:
        raise ValidationError("ZIP превышает 50 МБ.")
    if YandexCardImport.objects.filter(created_by=actor, applied_at__isnull=True, expires_at__gt=timezone.now()).count() >= 10:
        raise ValidationError("Уже открыто 10 предпросмотров. Завершите их или дождитесь истечения часа.")
    data = upload.read(MAX_ARCHIVE + 1)
    inspect_archive(data, draft, actor)
    item = YandexCardImport(draft=draft, created_by=actor, revision=draft.revision,
        expires_at=timezone.now() + timedelta(hours=1))
    from .disk_client import DiskClient
    from .disk_media import card_folder, disk_token, storage_signature, _lock_integration
    from .storage import reference_name
    path = DiskClient(disk_token(draft.integration)).store_archive(card_folder(draft.product), item.pk.hex, data)
    item.archive = reference_name(draft.integration, path)
    with transaction.atomic():
        _lock_integration(draft.integration_id, storage_signature(draft.integration))
        if not type(draft).objects.filter(pk=draft.pk, revision=draft.revision).exists():
            raise ValidationError("Черновик изменён во время загрузки ZIP на Диск. Подготовьте новый AI-шаблон.")
        item.save()
        audit(draft.integration, actor, "ai_preview", f"draft:{draft.pk}", import_id=str(item.pk), revision=draft.revision)
    return item


def inspect_review(item, actor):
    require_draft_access(actor, edit=True)
    if item.created_by_id != actor.pk or item.expires_at <= timezone.now() or item.applied_at:
        raise ValidationError("Предпросмотр недоступен или уже применён.")
    if item.revision != item.draft.revision:
        raise ValidationError("После загрузки черновик изменился. Подготовьте новый AI-шаблон.")
    with item.archive.storage.open(item.archive.name, "rb") as stream:
        return inspect_archive(stream.read(MAX_ARCHIVE + 1), item.draft, actor)


def apply_import(*, item, actor, content, parameters, accept, image_order, confirmed_rights):
    if not accept or accept - (TEXT_FIELDS | {"parameters", "images"}):
        raise ValidationError("Выберите допустимые поля для сохранения.")
    proposal = inspect_review(item, actor)
    images = []
    if "images" in accept:
        lookup = {str(index): row for index, row in enumerate(proposal["images"])}
        if len(image_order) != len(set(image_order)) or set(image_order) - set(lookup):
            raise ValidationError("Некорректный набор фотографий.")
        selected = [lookup[key] for key in image_order]
        if any(row["requires_rights"] and key not in confirmed_rights for key, row in zip(image_order, selected)):
            raise ValidationError("Подтвердите права отдельно для каждого внешнего или непроверенного изображения.")
        images = prepare_images(item.draft, selected)
    with transaction.atomic():
        # Квитанция первой записью блокирует параллельное применение одного предпросмотра.
        changed = YandexCardImport.objects.filter(pk=item.pk, applied_at__isnull=True,
            created_by=actor, expires_at__gt=timezone.now()).update(applied_at=timezone.now())
        if not changed:
            raise ValidationError("Предпросмотр уже применён или истёк.")
        draft = item.draft
        merged = dict(draft.content)
        for key in accept:
            if key in TEXT_FIELDS:
                if key in content:
                    merged[key] = content[key]
                else:
                    merged.pop(key, None)
        draft = save_draft(product=draft.product, integration=draft.integration, actor=actor,
            revision=item.revision, content=merged,
            parameters=parameters if "parameters" in accept else draft.parameters, category_id=draft.category_id,
            sources=proposal["sources"], review_required=proposal["card"].get("review_required", []))
        if "images" in accept:
            store_images(draft, images, actor, replace=True)
        audit(draft.integration, actor, "ai_imported", f"draft:{draft.pk}", import_id=str(item.pk),
            schema_version=1, fields=sorted(accept), images=len(image_order) if "images" in accept else 0,
            revision=draft.revision, sources=proposal["sources"], result="saved")
        item.applied_at = timezone.now()
        # ZIP больше недоступен для применения; очистка отдельно не влияет на результат commit.
        item.expires_at = timezone.now()
        item.save(update_fields=["applied_at", "expires_at"])
        return draft
