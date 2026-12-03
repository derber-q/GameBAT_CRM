"""Проверенные локальные изображения товара и закрытое хранение черновика."""
import warnings
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F

from .drafts import require_draft_access
from .models import Integration, YandexCardDraft, YandexDraftImage
from .services import audit

MAX_IMAGE = 20 * 1024 * 1024
MAX_MARKET_IMAGE = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_IMAGES = 30


def normalized_image(data):
    if len(data) > MAX_IMAGE:
        raise ValidationError("Изображение превышает 20 МБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > MAX_PIXELS:
                    raise ValidationError("Нужен JPG, PNG или WebP до 40 мегапикселей.")
                if getattr(image, "is_animated", False):
                    raise ValidationError("Анимированные изображения не поддерживаются.")
                image.verify()
            with Image.open(BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                if image.width < 200 or image.height < 200:
                    raise ValidationError("Для Маркета нужно изображение не меньше 200 × 200 пикселей.")
                if image.mode not in {"RGB", "RGBA"}:
                    image = image.convert("RGB")
                output = BytesIO()
                image.save(output, format="PNG")
                result = output.getvalue()
                if len(result) > MAX_MARKET_IMAGE:
                    raise ValidationError("После безопасной обработки изображение превышает предел Маркета 10 МБ.")
                return result
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, UnidentifiedImageError, OSError, ValueError):
        raise ValidationError("Изображение повреждено или имеет недопустимый размер.") from None


def local_images(product, integration):
    """Возвращает только FieldFile, принадлежащие конкретному товару."""
    rows = []
    if product.title_image:
        rows.append(("title", product.title_image, "Титульное фото", "owner_content"))
    for item in product.catalog_images.order_by("image_kind", "sort_order", "id"):
        rows.append((f"catalog:{item.pk}", item.image, item.get_image_kind_display(), "owner_content"))
    try:
        profile = product.avito_profile
    except AttributeError:
        profile = None
    if profile:
        for item in profile.photos.all():
            rows.append((f"avito:{item.pk}", item.image, "Фото Avito", "owner_content" if item.source == "user" else "review_required"))
    for link in product.yandex_connections.filter(integration=integration, active=True).prefetch_related("media"):
        for item in link.media.all():
            if item.active:
                rows.append((f"market:{item.pk}", item.image, "Фото Маркета", "review_required"))
    draft = product.yandex_drafts.filter(integration=integration).first()
    if draft:
        for item in draft.images.filter(active=True):
            rights = item.rights_status if item.rights_confirmed_by_id else "review_required"
            rows.append((f"draft:{item.pk}", item.image, "Фото черновика", rights))
    return rows


def read_local_image(field):
    try:
        with field.storage.open(field.name, "rb") as stream:
            data = stream.read(MAX_IMAGE + 1)
    except (OSError, ValueError):
        raise ValidationError("Локальное изображение отсутствует в хранилище.") from None
    if len(data) > MAX_IMAGE:
        raise ValidationError("Локальное изображение превышает 20 МБ.")
    return data


def prepare_images(draft, images, *, publish=True):
    """Загружает файлы до транзакции; в SQL далее попадут только ссылки."""
    from .disk_client import DiskClient
    from .disk_media import card_folder, disk_token, storage_signature
    from .storage import reference_name
    client = DiskClient(disk_token(draft.integration))
    if draft.product.is_archived:
        raise ValidationError("Архивный товар нельзя изменять.")
    if len(images) > MAX_IMAGES:
        raise ValidationError("Можно выбрать не более 30 изображений.")
    prepared = []
    # Проверка всего набора предшествует первой передаче файла.
    validated = [(row, normalized_image(row["data"])) for row in images]
    for row, data in validated:
        if storage_signature(Integration.objects.get(pk=draft.integration_id)) != storage_signature(draft.integration):
            raise ValidationError("Подключение Диска изменилось. Повторите загрузку.")
        meta = client.publish_image(card_folder(draft.product), data, publish=publish)
        name = reference_name(draft.integration, meta["path"])
        prepared.append({**{key: value for key, value in row.items() if key != "data"}, "name": name, "source": {**row.get("source", {}), "yandex_disk": {
            **meta, "name": name, "version": storage_signature(draft.integration)}}})
    return prepared


def store_images(draft, images, actor, *, replace=False):
    """Фиксирует подготовленные ссылки внутри транзакции, без HTTP и файлов."""
    from .disk_media import storage_signature
    current_integration = Integration.objects.get(pk=draft.integration_id)
    if any(row["source"]["yandex_disk"]["version"] != storage_signature(current_integration) for row in images):
        raise ValidationError("Подключение Диска изменилось. Повторите загрузку изображений.")
    existing = list(draft.images.filter(active=True))
    if len(images) + (0 if replace else len(existing)) > MAX_IMAGES:
        raise ValidationError("Можно выбрать не более 30 изображений.")
    if replace:
        for item in existing:
            item.active = False
            item.save(update_fields=["active"])
    hashes = set() if replace else {item.source.get("yandex_disk", {}).get("sha256") for item in existing}
    position = 0 if replace else max((item.position for item in existing), default=-1) + 1
    for row in images:
        digest = row["source"]["yandex_disk"]["sha256"]
        if digest in hashes:
            continue
        hashes.add(digest)
        item = YandexDraftImage(draft=draft, position=position, source=row.get("source", {}),
            rights_status=row.get("rights_status", "review_required"), rights_confirmed_by=actor)
        item.image = row["name"]
        item.save()
        position += 1


def change_images(*, draft, actor, revision, images=None, order=None, remove=None):
    require_draft_access(actor, edit=True)
    if images is not None:
        if not YandexCardDraft.objects.filter(pk=draft.pk, revision=revision).exists() or draft.product.is_archived:
            raise ValidationError("Черновик изменён или товар в архиве. Обновите страницу.")
        if len(images) + draft.images.filter(active=True).count() > MAX_IMAGES:
            raise ValidationError("Можно выбрать не более 30 изображений.")
        images = prepare_images(draft, images)
    with transaction.atomic():
        if not YandexCardDraft.objects.filter(pk=draft.pk, revision=revision).update(revision=F("revision") + 1):
            raise ValidationError("Черновик изменён. Обновите страницу.")
        draft.refresh_from_db()
        if draft.product.is_archived:
            raise ValidationError("Архивный товар нельзя изменять.")
        if images is not None:
            store_images(draft, images, actor)
        if order is not None:
            current = {str(item.pk): item for item in draft.images.filter(active=True)}
            if set(order) != set(current) or len(order) != len(current):
                raise ValidationError("Состав изображений изменился.")
            for position, key in enumerate(order):
                item = current[key]
                item.position = position
                item.save(update_fields=["position"])
        if remove is not None:
            item = draft.images.get(pk=remove, active=True)
            item.active = False
            item.save(update_fields=["active"])
        draft.updated_by = actor
        draft.status = "draft"
        draft.save(update_fields=["updated_at", "updated_by", "status"])
        audit(draft.integration, actor, "draft_images", f"draft:{draft.pk}", revision=draft.revision)
    return draft
