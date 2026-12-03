"""Версия 1 AI-обмена: минимальный экспорт и чтение недоверенного ZIP без распаковки."""
import hashlib
import json
import stat
from io import BytesIO
from decimal import Decimal
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from django.core import signing
from django.core.exceptions import ValidationError

from .client import json_bytes
from .draft_images import local_images, normalized_image, read_local_image
from .drafts import require_draft_access, validate_draft_data
from .models import CategorySchema, OfferConnection
from .content import valid_gtin

SCHEMA_VERSION = 1
MAX_ARCHIVE = 50 * 1024 * 1024
MAX_TOTAL = 150 * 1024 * 1024
MAX_FILE = 20 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
MAX_FILES = 160
SALT = "yandex-card-template-v1"
TEXT_FIELDS = {"name", "description", "vendor", "vendorCode", "barcodes", "commodityCodes"}


def category_document(draft):
    category = CategorySchema.objects.filter(category_id=draft.category_id).first()
    return category.schema if category else {}


def fingerprint(value):
    return hashlib.sha256(json_bytes(value)).hexdigest()


def product_source_data(product):
    """Снимок фактической идентичности без финансов и конфиденциальных полей."""
    fields = ("name", "sku", "description", "weight_grams", "length_cm", "width_cm", "height_cm")
    data = {key: getattr(product, key) for key in fields}
    specific = ("platform_id", "game_series_id", "cusa_ppsa_code") if product._meta.model_name == "cd" else ("brand_id", "product_type_id")
    data.update({key: getattr(product, key) for key in specific})
    data["barcodes"] = sorted(code for code in product.barcodes.values_list("value", flat=True) if valid_gtin(code))
    return data


def export_archive(draft, actor):
    require_draft_access(actor)
    if not draft.pk:
        raise ValidationError("Сначала сохраните черновик для фиксации ревизии AI-шаблона.")
    product = draft.product
    kind = draft.product_kind
    schema = category_document(draft)
    images, files, skipped = [], {}, []
    total = 0
    seen = set()
    for key, field, label, rights in local_images(product, draft.integration):
        if len(images) >= 30:
            skipped.append("Достигнут предел 30 изображений.")
            break
        try:
            data = normalized_image(read_local_image(field))
        except ValidationError as exc:
            skipped.append(f"{label}: {' '.join(exc.messages)}")
            continue
        checksum = hashlib.sha256(data).hexdigest()
        if checksum in seen:
            continue
        seen.add(checksum)
        if total + len(data) > MAX_TOTAL - 10 * 1024 * 1024:
            skipped.append("Достигнут общий предел размера изображений.")
            break
        total += len(data)
        path = f"crm_images/image_{len(images) + 1:03d}.png"
        files[path] = data
        images.append({"path": path, "source_id": key, "type": key.split(":")[0], "source": "CRM",
            "description": label, "sha256": checksum, "size": len(data), "position": len(images), "rights_status": rights})
    identity = {"kind": kind, "id": product.pk}
    manifest = {"schema_version": SCHEMA_VERSION, "product": identity, "integration_id": draft.integration_id,
        "draft_id": draft.pk, "revision": draft.revision, "category_id": draft.category_id,
        "category_hash": fingerprint(schema), "product_hash": fingerprint(product_source_data(product)), "images": images}
    content = {key: value for key, value in draft.content.items() if key in TEXT_FIELDS}
    data = {"schema_version": SCHEMA_VERSION, "product": identity, "name": product.name, "sku": product.sku,
        "description": product.description, "barcodes": [code for code in product.barcodes.values_list("value", flat=True) if valid_gtin(code)],
        "integration_name": draft.integration.name, "market_category_id": draft.category_id,
        "weight_grams": product.weight_grams, "dimensions_cm": {key: getattr(product, key + "_cm") for key in ("length", "width", "height")},
        "content": content, "parameterValues": draft.parameters,
        "classification_requirements": {"field": "content.commodityCodes", "type": "CUSTOMS_COMMODITY_CODE",
            "required_before_publication": True, "research_each_product": True, "source_required": True,
            "allowed_lengths": [10, 14]},
        "template_token": signing.dumps(manifest, salt=SALT, compress=True), "warnings": skipped}
    from urllib.parse import quote
    from .disk_media import card_folder, ROOT
    folder = card_folder(product)
    data["image_storage"] = {"provider": "yandex_disk", "folder": ROOT + "/" + folder,
        "web_url": "https://disk.yandex.ru/client/disk/" + quote("Приложения/ReSOURCE CRM/ReSOURCE_Market/" + folder, safe="/"),
        "upload_via_crm_on_import": True, "keep_files_in_crm": False}
    if kind == "cd":
        data.update(platform=product.platform.name, game_series=str(product.game_series) if product.game_series_id else "", cusa_ppsa_code=product.cusa_ppsa_code)
    else:
        data.update(brand=product.brand.name if product.brand_id else "", product_type=str(product.product_type))
    # Примеры ограничены тем же подключением и близким типом, сырые API-снимки не выходят.
    links = OfferConnection.objects.filter(integration=draft.integration, active=True, **{f"{kind}__isnull": False})
    match = {"cd__platform_id": product.platform_id} if kind == "cd" else {"tech__product_type_id": product.product_type_id}
    links = links.filter(**match).exclude(**{f"{kind}_id": product.pk}).select_related("remote_offer")
    if draft.category_id:
        links = links.filter(category_id=draft.category_id)
    examples = []
    for link in links.order_by("pk")[:3]:
        base = {**link.remote_offer.snapshot.get("offer", {}), **link.content}
        if base.get("name") and base.get("description"):
            examples.append({"content": {k: v for k, v in base.items() if k in TEXT_FIELDS},
                "market_category_id": link.category_id, "parameterValues": link.parameters if "parameterValues" in link.dirty_fields else link.remote_offer.card.get("parameterValues", base.get("parameterValues", []))})
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for path, value in {"product.json": data, "category_schema.json": schema, "image_index.json": images}.items():
            archive.writestr(path, json_bytes(value))
        archive.writestr("instructions.md", Path(__file__).with_name("resources").joinpath("ai_card_instructions.md").read_bytes())
        for folder in ("examples/", "crm_images/", "result/"):
            archive.writestr(folder, b"")
        for index, example in enumerate(examples, 1):
            archive.writestr(f"examples/example_{index:02d}.json", json_bytes(example))
        for path, value in files.items():
            archive.writestr(path, value)
    value = output.getvalue()
    if len(value) > MAX_ARCHIVE:
        raise ValidationError("Архив превышает 50 МБ. Уменьшите набор фотографий.")
    return value


def _json(data):
    if len(data) > MAX_JSON:
        raise ValidationError("JSON превышает 2 МБ.")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Повтор ключа")
            result[key] = value
        return result
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_float=Decimal,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Неконечное число")))
        # Запрещает непарные суррогаты даже внутри JSON escape.
        json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")
        return value
    except (UnicodeError, ValueError, RecursionError):
        raise ValidationError("Нужен корректный UTF-8 JSON без повторяющихся ключей.") from None


def read_zip(data):
    if len(data) > MAX_ARCHIVE:
        raise ValidationError("ZIP превышает 50 МБ.")
    result, total = {}, 0
    try:
        with ZipFile(BytesIO(data)) as archive:
            if len(archive.infolist()) > MAX_FILES:
                raise ValidationError("В архиве допускается не более 160 записей.")
            for info in archive.infolist():
                name = info.filename
                path = PurePosixPath(name)
                if (not name or "\\" in name or ":" in name or "\x00" in name or path.is_absolute()
                        or any(part in {"..", "."} for part in name.rstrip("/").split("/"))
                        or info.orig_filename != name or len(name) > 180
                        or stat.S_ISLNK(info.external_attr >> 16)):
                    raise ValidationError("ZIP содержит небезопасный путь или символическую ссылку.")
                if name in result:
                    raise ValidationError("ZIP содержит повторяющиеся пути.")
                if info.flag_bits & 1 or info.compress_type not in {0, ZIP_DEFLATED}:
                    raise ValidationError("Шифрованные или нестандартно сжатые ZIP не поддерживаются.")
                allowed = name in {"product.json", "category_schema.json", "image_index.json", "instructions.md", "result/card.json", "result/sources.json"}
                allowed |= len(path.parts) == 2 and path.parts[0] == "examples" and path.suffix.lower() == ".json"
                allowed |= (len(path.parts) == 2 and path.parts[0] == "crm_images" or len(path.parts) == 3 and path.parts[:2] == ("result", "images")) and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
                if info.is_dir():
                    if name not in {"examples/", "crm_images/", "result/", "result/images/"}:
                        raise ValidationError("Неизвестная папка в архиве.")
                elif not allowed:
                    raise ValidationError("Недопустимый файл в архиве: " + name)
                if info.file_size > MAX_FILE or info.file_size > max(info.compress_size, 1) * 200:
                    raise ValidationError("Слишком большой файл или чрезмерное сжатие ZIP.")
                with archive.open(info) as stream:
                    value = stream.read(MAX_FILE + 1)
                total += len(value)
                if len(value) > MAX_FILE or total > MAX_TOTAL:
                    raise ValidationError("Распакованные данные превышают лимит 150 МБ.")
                result[name] = value
    except (BadZipFile, OSError, RuntimeError, NotImplementedError, UnicodeError, EOFError):
        raise ValidationError("Архив ZIP повреждён или не поддерживается.") from None
    return result


def object_keys(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise ValidationError("JSON не соответствует схеме AI-карточки v1.")


def inspect_archive(data, draft, actor):
    require_draft_access(actor, edit=True)
    files = read_zip(data)
    if not {"product.json", "result/card.json", "result/sources.json"}.issubset(files):
        raise ValidationError("Нужны product.json, result/card.json и result/sources.json.")
    product = _json(files["product.json"])
    if not isinstance(product, dict) or not isinstance(product.get("template_token"), str):
        raise ValidationError("Отсутствует исходная подпись CRM.")
    try:
        manifest = signing.loads(product["template_token"], salt=SALT, max_age=7 * 86400)
    except signing.BadSignature:
        raise ValidationError("Подпись шаблона неверна или старше 7 дней. Скачайте новый шаблон.") from None
    identity = {"kind": draft.product_kind, "id": draft.product.pk}
    if (manifest.get("schema_version") != SCHEMA_VERSION or manifest.get("product") != identity
            or manifest.get("integration_id") != draft.integration_id or manifest.get("draft_id") != draft.pk):
        raise ValidationError("Архив относится к другому товару или подключению.")
    if (manifest["revision"] != draft.revision or manifest["category_hash"] != fingerprint(category_document(draft))
            or manifest["product_hash"] != fingerprint(product_source_data(draft.product))):
        raise ValidationError("Черновик или схема категории изменились. Скачайте новый шаблон.")
    card = _json(files["result/card.json"])
    object_keys(card, {"schema_version", "product", "market_category_id", "content", "parameterValues", "selected_images", "external_media_candidates", "review_required"},
        {"schema_version", "product", "market_category_id", "content", "parameterValues", "selected_images"})
    if type(card["schema_version"]) is not int or card["schema_version"] != SCHEMA_VERSION or card["product"] != identity:
        raise ValidationError("Неверная версия или идентификатор товара в результате.")
    object_keys(card["product"], {"kind", "id"}, {"kind", "id"})
    if type(card["product"]["id"]) is not int or (card["market_category_id"] is not None and type(card["market_category_id"]) is not int):
        raise ValidationError("Идентификаторы товара и категории должны быть целыми числами.")
    if card["market_category_id"] != draft.category_id or card["market_category_id"] != manifest["category_id"]:
        raise ValidationError("AI не может менять категорию. Выберите её в CRM и скачайте новый шаблон.")
    object_keys(card["content"], TEXT_FIELDS)
    validate_draft_data(card["content"], card["parameterValues"], draft.category_id)
    sources = _json(files["result/sources.json"])
    object_keys(sources, {"sources", "conflicts", "rights_notes"}, {"sources"})
    for key in ("sources", "conflicts", "rights_notes"):
        if not isinstance(sources.get(key, []), list) or len(sources.get(key, [])) > 200:
            raise ValidationError("Некорректный список источников.")
    from .content import public_https
    for source in sources["sources"]:
        object_keys(source, {"applies_to", "page_url", "title", "used_for", "checked", "note"}, {"page_url", "checked"})
        if type(source["checked"]) is not bool or not isinstance(source["page_url"], str):
            raise ValidationError("Некорректный источник.")
        public_https(source["page_url"])
        if any(not isinstance(value, str) for key, value in source.items() if key != "checked"):
            raise ValidationError("Поля источника должны быть строками.")
    if any(not isinstance(value, str) for key in ("conflicts", "rights_notes") for value in sources.get(key, [])):
        raise ValidationError("Противоречия и сведения о правах должны быть строками.")
    if any(row["type"] == "CUSTOMS_COMMODITY_CODE" for row in card["content"].get("commodityCodes", [])):
        if not any(source["checked"] and source.get("applies_to") == "content.commodityCodes" for source in sources["sources"]):
            raise ValidationError("Для кода ТН ВЭД нужен проверенный источник с applies_to: content.commodityCodes.")
    for key in ("review_required", "external_media_candidates"):
        if not isinstance(card.get(key, []), list) or len(card.get(key, [])) > 100:
            raise ValidationError("Некорректный список замечаний или кандидатов.")
    if any(not isinstance(value, str) for value in card.get("review_required", [])):
        raise ValidationError("Замечания для проверки должны быть строками.")
    for candidate in card.get("external_media_candidates", []):
        object_keys(candidate, {"source_url", "source_page", "title", "rights_status", "note"})
        if any(not isinstance(value, str) for value in candidate.values()):
            raise ValidationError("Поля внешнего кандидата должны быть строками.")
        for key in ("source_url", "source_page"):
            if candidate.get(key):
                public_https(candidate[key])
    selected = card["selected_images"]
    if not isinstance(selected, list) or len(selected) > 30:
        raise ValidationError("Допускается не более 30 фотографий.")
    originals = {row["path"]: row for row in manifest["images"]}
    images, hashes = [], set()
    for index, image in enumerate(selected):
        object_keys(image, {"path", "role", "source_type", "source_url", "source_page", "rights_status", "rights_note"}, {"path", "role", "source_type", "rights_status"})
        path = image["path"]
        if any(value is not None and not isinstance(value, str) for value in image.values()):
            raise ValidationError("Поля изображения должны быть строками.")
        if not isinstance(path, str) or path not in files or image["role"] != ("main" if index == 0 else "additional"):
            raise ValidationError("Неверный путь или порядок фотографий; первая должна быть main.")
        if image.get("source_url"):
            public_https(image["source_url"])
        if image.get("source_page"):
            public_https(image["source_page"])
        if path in originals:
            origin = originals[path]
            if hashlib.sha256(files[path]).hexdigest() != origin["sha256"]:
                raise ValidationError("Исходное изображение CRM подменено.")
            rights = origin["rights_status"]
        elif path.startswith("result/images/"):
            origin, rights = image, "review_required"
        else:
            raise ValidationError("Изображение отсутствует в подписанном индексе CRM.")
        value = normalized_image(files[path])
        digest = hashlib.sha256(value).hexdigest()
        if digest in hashes:
            raise ValidationError("Выбраны дублирующиеся изображения.")
        hashes.add(digest)
        images.append({"path": path, "data": value, "source": origin, "rights_status": rights,
            "requires_rights": rights != "owner_content"})
    return {"card": card, "sources": sources, "images": images}
