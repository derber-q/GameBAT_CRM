"""Локальные черновики: права, ревизии и валидация без очереди и HTTP."""
import copy

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F

from .content import CONTENT_FIELDS, valid_gtin, validate_commodity_codes, validate_parameters, validate_schema
from .models import CategorySchema, Integration, YandexCardDraft
from .services import audit


def require_draft_access(actor, *, edit=False):
    required = ["catalog.view_nomenclature", "yandex_market.view_integration"]
    if edit:
        required.append("yandex_market.edit_content")
    if not actor.is_authenticated or not all(actor.has_perm(name) for name in required):
        raise PermissionDenied


def load_draft(product, integration):
    kind = product._meta.model_name
    draft = YandexCardDraft.objects.filter(integration=integration, **{kind: product}).first()
    if draft:
        return draft
    link = product.yandex_connections.filter(integration=integration, active=True).select_related("remote_offer").first()
    content = {"name": product.name, "description": product.description, "vendorCode": product.sku}
    if kind == "tech" and product.brand_id:
        content["vendor"] = product.brand.name
    codes = [code for code in product.barcodes.values_list("value", flat=True) if valid_gtin(code)]
    if codes:
        content["barcodes"] = codes
    category_id = product.yandex_pricing_category.category_id if product.yandex_pricing_category_id else None
    parameters = []
    if link:
        remote = link.remote_offer.snapshot.get("offer", {})
        content = {key: value for key, value in remote.items() if key in CONTENT_FIELDS}
        content.update(copy.deepcopy(link.content))
        owned_urls = {row.get("public_url") for row in link.last_sent_state.get("disk_media", {}).get("files", [])}
        if owned_urls and "pictures" in content:
            content["pictures"] = [url for url in content["pictures"] if url not in owned_urls]
        parameters = copy.deepcopy(link.parameters if "parameterValues" in link.dirty_fields else link.remote_offer.card.get("parameterValues", remote.get("parameterValues", [])))
        category_id = link.category_id or link.remote_offer.category_id
    return YandexCardDraft(integration=integration, **{kind: product}, revision=0,
        content={key: value for key, value in content.items() if value not in (None, "", [])},
        parameters=parameters, category_id=category_id)


def validate_draft_data(content, parameters, category_id):
    if not isinstance(content, dict) or not isinstance(parameters, list):
        raise ValidationError("Ожидаются поля карточки и список характеристик.")
    if len(parameters) > 300 or (category_id is not None and (type(category_id) is not int or category_id <= 0)):
        raise ValidationError("Неверная категория или более 300 характеристик.")
    for row in parameters:
        if (not isinstance(row, dict) or type(row.get("parameterId")) is not int
                or any(type(row[key]) is not int for key in ("valueId", "unitId") if key in row)):
            raise ValidationError("Идентификаторы характеристик должны быть целыми числами.")
    for key, value in content.items():
        if key not in CONTENT_FIELDS or key == "marketCategoryId":
            raise ValidationError("Неизвестное поле черновика: " + str(key))
        validate_schema(value, CONTENT_FIELDS[key], key)
    if any(not valid_gtin(code) for code in content.get("barcodes", [])):
        raise ValidationError("Для Маркета нужны корректные GTIN, включая контрольную цифру.")
    validate_commodity_codes(content.get("commodityCodes", []))
    if category_id:
        schema = CategorySchema.objects.filter(category_id=category_id).first()
        if not schema or "parameters" not in schema.schema:
            raise ValidationError("Загрузите официальные характеристики выбранной категории.")
        validate_parameters(parameters, schema.schema, require_all=False)
    elif parameters:
        raise ValidationError("Сначала выберите категорию.")


@transaction.atomic
def save_draft(*, product, integration, actor, revision, content, parameters, category_id,
               discard_parameters=False, sources=None, review_required=None):
    require_draft_access(actor, edit=True)
    if type(revision) is not int or revision < 0:
        raise ValidationError("Неверная ревизия черновика.")
    # Первый запрос записи сериализует создание отсутствующего черновика в SQLite.
    Integration.objects.filter(pk=integration.pk).update(last_sync_at=F("last_sync_at"))
    product = type(product).objects.get(pk=product.pk)
    if product.is_archived:
        raise ValidationError("Архивный товар нельзя изменять.")
    draft = load_draft(product, integration)
    if draft.revision != revision:
        raise ValidationError("Черновик изменён другим сотрудником. Сохраните свой ввод и обновите страницу.")
    if draft.category_id != category_id and draft.parameters:
        if not discard_parameters:
            raise ValidationError("Категория меняется: подтвердите удаление прежних характеристик.")
        parameters = []
    validate_draft_data(content, parameters, category_id)
    changed = [key for key, old, new in (("content", draft.content, content),
        ("parameters", draft.parameters, parameters), ("category_id", draft.category_id, category_id)) if old != new]
    draft.content = copy.deepcopy(content)
    draft.parameters = copy.deepcopy(parameters)
    draft.category_id = category_id
    if sources is not None:
        draft.sources = sources
    if review_required is not None:
        draft.review_required = review_required
    draft.revision += 1
    draft.updated_by = actor
    draft.status = "draft"
    draft.save()
    audit(integration, actor, "draft_saved", f"draft:{draft.pk}", revision=draft.revision, fields=changed,
        product_kind=draft.product_kind, product_id=product.pk)
    return draft
