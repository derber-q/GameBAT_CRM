"""Проверка FBS и подтверждённая постановка контента в штатную очередь."""
from django.conf import settings
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F

from catalog.nomenclature_forms import product_version
from pricing.services import update_product_prices
from .ai_archives import category_document, fingerprint
from .client import YandexMarketClient
from .content import LOCKED_CARD, build_content, content_fingerprint, content_values_equal, public_https, validate_commodity_codes, validate_parameters
from .drafts import load_draft, require_draft_access, validate_draft_data
from .disk_media import combined_urls, draft_urls, storage_signature
from .fbs_pricing import product_calculation, pricing_configuration
from .models import CategorySchema, Integration, Media, OfferConnection, RemoteOffer
from .product_dimensions import dimensions_payload
from .queue import product_after_commit
from .services import audit, store_offer

SALT = "yandex-card-publish-v1"


def publication_access(actor):
    require_draft_access(actor, edit=True)
    if not all(actor.has_perm(name) for name in ("yandex_market.bind_offer", "yandex_market.retry_sync", "pricing.change_yandex_market_price")):
        raise PermissionDenied


def readiness(draft):
    errors = []
    product = draft.product
    link = product.yandex_connections.filter(integration=draft.integration, active=True).select_related("remote_offer").first()
    if not draft.pk:
        errors.append("Сначала сохраните черновик.")
    if product.is_archived:
        errors.append("Архивный товар нельзя публиковать или изменять.")
    if not draft.integration.checked_at:
        errors.append("Проверьте подключение магазина в настройках интеграции.")
    if not draft.integration.enabled:
        errors.append("Включите фоновый обмен в настройках подключения перед отправкой.")
    if link and link.remote_offer.card_status == LOCKED_CARD:
        errors.append("Маркет запретил изменение системной карточки; доступен просмотр статуса.")
    try:
        validate_draft_data(draft.content, draft.parameters, draft.category_id)
        validate_commodity_codes(draft.content.get("commodityCodes", []), require_customs=True)
        schema = category_document(draft)
        if not draft.category_id or "parameters" not in schema:
            errors.append("Выберите категорию и загрузите её официальную схему.")
        else:
            validate_parameters(draft.parameters, schema)
    except ValidationError as exc:
        errors.extend(exc.messages)
    if not link:
        labels = {"name": "название", "description": "описание", "vendor": "производитель / бренд"}
        for key, label in labels.items():
            if not draft.content.get(key):
                errors.append("Заполните поле: " + label + ".")
    images = list(draft.images.filter(active=True)) if draft.pk else []
    if not images and not (link and draft.content.get("pictures")):
        errors.append("Выберите и подтвердите изображения черновика.")
    if any(not image.rights_confirmed_by_id for image in images):
        errors.append("Подтвердите права на выбранные изображения.")
    if images:
        try:
            combined_urls(draft_urls(draft), draft.content.get("pictures", []))
        except ValidationError as exc:
            errors.extend(exc.messages)
    category = CategorySchema.objects.filter(category_id=draft.category_id).first()
    for field in ("length_cm", "width_cm", "height_cm", "weight_grams", "yandex_desired_profit"):
        if getattr(product, field) is None:
            errors.append("Заполните поле: " + str(product._meta.get_field(field).verbose_name) + ".")
    if not product.cost or product.cost <= 0:
        errors.append("Для расчёта нужна положительная себестоимость. Измените её отдельным разрешённым действием в карточке товара.")
    if not category or category.placement_rate is None:
        errors.append("В общих настройках FBS отсутствует тариф выбранной категории.")
    config = pricing_configuration(draft.integration)
    for field, label in (("tax_rate", "налоговая ставка"), ("payment_rate", "тариф перевода денежных средств")):
        if config.get(field) in (None, ""):
            errors.append("В общих настройках FBS не указан: " + label + ".")
    calculation = product_calculation(product, integration=draft.integration, category=category, log_errors=False)
    if not calculation["ok"]:
        errors.append("Расчёт FBS: " + calculation["message"])
    try:
        dimensions_payload(product)
    except ValidationError as exc:
        errors.extend(exc.messages)
    return {"ok": not errors, "errors": list(dict.fromkeys(errors)), "calculation": calculation, "link": link}


def confirmation_state(draft, result):
    product = draft.product
    return {"draft": draft.pk, "revision": draft.revision, "product_version": product_version(product),
        "content": fingerprint({"content": draft.content, "parameters": draft.parameters, "category": category_document(draft),
            "images": list(draft.images.filter(active=True).values("pk", "image", "position", "rights_confirmed_by_id", "source"))}),
        "media_storage": storage_signature(draft.integration),
        "configuration": fingerprint(pricing_configuration(draft.integration)),
        "integration": fingerprint({"id": draft.integration.pk, "business": draft.integration.business_id,
            "campaign": draft.integration.campaign_id, "checked": str(draft.integration.checked_at), "enabled": draft.integration.enabled,
            "stock_api": draft.integration.stock_api, "warehouse": draft.integration.partner_warehouse_id, "price_scope": draft.integration.price_scope}),
        "price": str(result["calculation"].get("final_price")),
        "calculation": fingerprint(result["calculation"]),
        "connection": result["link"].pk if result["link"] else None,
        "connection_revision": result["link"].revision if result["link"] else None}


def prepare_publication(draft, actor):
    publication_access(actor)
    result = readiness(draft)
    result["token"] = signing.dumps({"actor": actor.pk, **confirmation_state(draft, result)}, salt=SALT) if result["ok"] else ""
    return result


def _confirmed(draft, actor, token):
    try:
        state = signing.loads(token, salt=SALT, max_age=600)
    except signing.BadSignature:
        raise ValidationError("Подтверждение истекло. Проверьте актуальный расчёт.") from None
    result = readiness(draft)
    if not result["ok"]:
        raise ValidationError(result["errors"])
    if state != {"actor": actor.pk, **confirmation_state(draft, result)}:
        raise ValidationError("Данные или цена изменились. Требуется подтверждение нового расчёта.")
    return result


def publish_draft(draft, actor, token, *, client=None):
    publication_access(actor)
    result = _confirmed(draft, actor, token)
    link = result["link"]
    offer_id = link.remote_offer.offer_id if link else f"GB-{draft.product_kind.upper()}-{draft.product.pk}"
    if not link:
        client = client or YandexMarketClient(draft.integration, actor=actor)
        # Только чтение API, строго вне транзакции SQLite.
        rows = client.call("getOfferMappings", body={"offerIds": [offer_id]}).get("result", {}).get("offerMappings", [])
        for row in rows:
            if row.get("offer", {}).get("offerId") == offer_id:
                remote = store_offer(draft.integration, row)
                return {"existing": remote}
    with transaction.atomic():
        Integration.objects.filter(pk=draft.integration_id).update(last_sync_at=F("last_sync_at"))
        product = type(draft.product).objects.get(pk=draft.product.pk)
        current = load_draft(product, Integration.objects.get(pk=draft.integration_id))
        result = _confirmed(current, actor, token)
        link = result["link"]
        if not link:
            if RemoteOffer.objects.filter(integration=current.integration, offer_id=offer_id).exists():
                raise ValidationError("offerId уже известен CRM. Подтвердите привязку существующей карточки.")
            remote = RemoteOffer.objects.create(integration=current.integration, offer_id=offer_id, name=current.content.get("name", ""))
            link = OfferConnection.objects.create(integration=current.integration, remote_offer=remote,
                **{current.product_kind: product}, category_id=current.category_id,
                managed=True, sell_on_yandex=False, is_new=True)
        product = update_product_prices(actor=actor, product_type=current.product_kind, product_id=product.pk,
            changes={"yandex_market_price": result["calculation"]["final_price"]})
        base = {**link.remote_offer.snapshot.get("offer", {}), **link.content}
        dirty = set(link.dirty_fields)
        for key, value in current.content.items():
            if not content_values_equal(key, value, base.get(key)):
                dirty.add(key)
        if link.category_id != current.category_id:
            dirty.add("marketCategoryId")
        if link.parameters != current.parameters:
            dirty.add("parameterValues")
        link.content = {**link.content, **current.content, "weightDimensions": dimensions_payload(product)}
        dirty.add("weightDimensions")
        images = list(current.images.filter(active=True))
        if images:
            disk_files = []
            disk_enabled = bool(storage_signature(current.integration))
            urls = draft_urls(current) if disk_enabled else []
            for media in link.media.filter(active=True):
                media.active = False
                media.save(update_fields=["active"])
            for image in images:
                media = Media.objects.create(connection=link, image=image.image.name, position=image.position)
                if disk_enabled:
                    disk_files.append({**image.source["yandex_disk"], "id": media.pk})
            if disk_enabled:
                external = current.content.get("pictures", [])
                link.content["pictures"] = combined_urls(urls, external)
                link.last_sent_state = {**link.last_sent_state, "disk_media": {"files": disk_files, "external": external}}
            dirty.add("pictures")
        link.parameters = current.parameters
        link.category_id = current.category_id
        link.dirty_fields = sorted(dirty)
        link.revision += 1
        link.state = OfferConnection.State.QUEUED
        if link.is_new:
            link.last_sent_state = {**link.last_sent_state, "creation_confirmed": {
                "price": str(product.yandex_market_price), "content_hash": content_fingerprint(build_content(link)), "hash_version": 2}}
        link.save()
        current.revision += 1
        current.status = "queued"
        current.updated_by = actor
        current.save(update_fields=["revision", "status", "updated_by", "updated_at"])
        audit(current.integration, actor, "draft_publish_requested", f"draft:{current.pk}", connection_id=link.pk,
            offer_id=offer_id, revision=current.revision, price=str(product.yandex_market_price), sell=link.sell_on_yandex)
        product_after_commit(link.pk, delay=0, actor=actor)
        return {"connection": link}
