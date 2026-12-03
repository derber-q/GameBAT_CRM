"""Структура Диска по карточкам; HTTP отделён от фиксации локального кэша."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from integrations.crypto import decrypt_secret
from .disk_client import ROOT, DiskClient, share_url
from .models import Integration, OfferConnection, SyncJob, YandexCardDraft


def configuration(integration):
    return integration.configuration.get("yandex_disk", {})


def storage_signature(integration):
    config = configuration(integration)
    return str(config.get("version", "")) if config.get("enabled") else ""


def card_folder(product):
    kind = product._meta.model_name
    if kind not in {"cd", "tech"} or not product.pk:
        raise ValidationError("Не определена карточка для папки Диска.")
    return f"GB-{kind.upper()}-{product.pk}"


def disk_token(integration):
    config = configuration(integration)
    if not storage_signature(integration) or not config.get("token"):
        raise ValidationError("Подключите Яндекс Диск в настройках Маркета.")
    if config.get("expires_at", 0) <= timezone.now().timestamp():
        raise ValidationError("Авторизация Диска истекла. Подключите аккаунт магазина заново.")
    return decrypt_secret(config["token"])


def status(integration, product=None):
    config = configuration(integration)
    return {"enabled": bool(storage_signature(integration)), "login": config.get("login", ""),
        "expired": config.get("expires_at", 0) <= timezone.now().timestamp(),
        "folder": ROOT + ("/" + card_folder(product) if product else "")}


def cached_url(cache, integration, product, name):
    prefix = ROOT + "/" + card_folder(product) + "/"
    if (cache.get("version") != storage_signature(integration) or cache.get("name") != name
            or not cache.get("sha256") or cache.get("path") != prefix + cache["sha256"] + ".png"):
        raise ValidationError("Загрузите выбранные фотографии на Яндекс Диск из блока изображений черновика.")
    return share_url(cache.get("public_url"))


def draft_urls(draft):
    disk_token(draft.integration)
    return [cached_url(image.source.get("yandex_disk", {}), draft.integration, draft.product, image.image.name)
        for image in draft.images.filter(active=True)]


def combined_urls(owned, external):
    urls = list(dict.fromkeys([*owned, *external]))
    if len(urls) > 30:
        raise ValidationError("Для Маркета допускается всего 30 изображений, включая внешние ссылки.")
    return urls


def connection_urls(link):
    cache = link.last_sent_state.get("disk_media", {})
    rows = {row["id"]: row for row in cache.get("files", [])}
    owned = [cached_url(rows.get(image.pk, {}), link.integration, link.product, image.image.name)
        for image in link.media.filter(active=True)]
    cached = {row.get("public_url") for row in rows.values()}
    external = [url for url in link.content.get("pictures", []) if url not in cached]
    return combined_urls(owned, external)


def _lock_integration(integration_id, version):
    # SQLite получает write-lock до чтения JSON; параллельные настройки не теряются.
    Integration.objects.filter(pk=integration_id).update(last_sync_at=F("last_sync_at"))
    integration = Integration.objects.get(pk=integration_id)
    if storage_signature(integration) != version:
        raise ValidationError("Подключение Диска изменилось. Повторите подготовку фотографий.")
    return integration


def _heartbeat(job):
    if job is not None and not SyncJob.objects.filter(pk=job.pk, lease=job.lease, state="running",
            generation=job.claimed_generation).update(updated_at=timezone.now()):
        raise ValidationError("Задание загрузки заменено новым запросом. Обработка старого запроса прекращена.")


def prepare_draft_images(job):
    from .draft_images import normalized_image, read_local_image
    from .drafts import require_draft_access
    from .services import audit
    actor = job.actor
    if actor is None or not actor.is_active:
        raise PermissionDenied
    require_draft_access(actor, edit=True)
    if not actor.has_perm("yandex_market.retry_sync"):
        raise PermissionDenied
    draft = YandexCardDraft.objects.select_related("integration", "cd", "tech").get(
        pk=job.payload["draft_id"], integration=job.integration)
    version = job.payload["version"]
    client = DiskClient(disk_token(draft.integration))

    def check_current():
        _heartbeat(job)
        draft.refresh_from_db(fields=["revision"])
        current = Integration.objects.get(pk=draft.integration_id)
        product = type(draft.product).objects.get(pk=draft.product.pk)
        if (draft.revision != job.payload["revision"] or product.is_archived
                or storage_signature(current) != version):
            raise ValidationError("Черновик или подключение Диска изменились. Повторите загрузку выбранных фото.")

    images = list(draft.images.filter(active=True))
    if not images or len(images) > 30 or any(not image.rights_confirmed_by_id for image in images):
        raise ValidationError("Выберите до 30 фотографий и подтвердите права на их использование.")
    for image in images:
        check_current()
        try:
            cached_url(image.source.get("yandex_disk", {}), draft.integration, draft.product, image.image.name)
            continue
        except ValidationError:
            pass
        data = normalized_image(read_local_image(image.image))
        cache = {**client.publish_image(card_folder(draft.product), data), "name": image.image.name, "version": version}
        with transaction.atomic():
            _lock_integration(draft.integration_id, version)
            check_current()
            current = draft.images.get(pk=image.pk, active=True, image=image.image.name)
            current.source = {**current.source, "yandex_disk": cache}
            current.save(update_fields=["source"])
    audit(draft.integration, actor, "disk_images_prepared", f"draft:{draft.pk}", count=len(images), folder=card_folder(draft.product))


def prepare_connection_images(link, *, job=None):
    """Совместимость прежнего редактора: загрузка его фото в worker, без изменения карточки."""
    from .draft_images import normalized_image, read_local_image
    try:
        connection_urls(link)
        return
    except ValidationError:
        pass
    if link.is_new:
        raise ValidationError("Для создания карточки сначала подготовьте фотографии Диска в черновике и подтвердите цену заново.")
    version = storage_signature(link.integration)
    client = DiskClient(disk_token(link.integration))
    files = []
    for image in link.media.filter(active=True):
        _heartbeat(job)
        current = OfferConnection.objects.select_related("integration").get(pk=link.pk)
        if (storage_signature(current.integration) != version or not current.active
                or current.revision != link.revision or current.product.is_archived):
            raise ValidationError("Аккаунт Диска изменился. Повторите отправку фотографий.")
        files.append({**client.publish_image(card_folder(link.product), normalized_image(read_local_image(image.image))),
            "id": image.pk, "name": image.image.name, "version": version})
    with transaction.atomic():
        _lock_integration(link.integration_id, version)
        current = OfferConnection.objects.get(pk=link.pk)
        if current.revision != link.revision or not current.active:
            raise ValidationError("Изображения изменились во время загрузки. Повторите отправку.")
        previous = {row.get("public_url") for row in current.last_sent_state.get("disk_media", {}).get("files", [])}
        external = [url for url in current.content.get("pictures", []) if url not in previous]
        combined_urls([row["public_url"] for row in files], external)
        current.content = {**current.content, "pictures": combined_urls([row["public_url"] for row in files], external)}
        current.last_sent_state = {**current.last_sent_state, "disk_media": {"files": files, "external": external}}
        current.save(update_fields=["last_sent_state", "content"])
        link.last_sent_state = current.last_sent_state
        link.content = current.content
