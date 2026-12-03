"""Независимые формы встроенного редактора с сохранением введённых данных при ошибке."""
import copy
from functools import wraps
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from catalog.models import CD, Tech
from .ai_archives import TEXT_FIELDS, export_archive
from .ai_imports import apply_import, inspect_review, stage_import
from .client import MarketError, YandexMarketClient
from .draft_images import MAX_IMAGE, change_images, local_images, read_local_image
from .draft_publication import prepare_publication, publish_draft, readiness
from .drafts import load_draft, require_draft_access, save_draft
from .fbs_pricing import save_product_inputs
from .forms import ContentForm
from .models import CategorySchema, Integration, SyncJob, YandexCardImport, YandexDraftImage
from .pricing_forms import FBSProductForm
from .services import refresh_category, refresh_offer


def product_url(product):
    return reverse(f"nomenclature:{product._meta.model_name}_detail", args=[product.pk])


def draft_context(product, integration, actor, *, form=None, error="", opened=False):
    from .disk_media import draft_urls, status as disk_status
    draft = load_draft(product, integration)
    disk = disk_status(integration, product)
    disk_ready = False
    if disk["enabled"] and draft.pk and draft.images.filter(active=True).exists():
        try:
            draft_urls(draft)
            disk_ready = True
        except ValidationError:
            pass
    form = form or ContentForm(draft=draft, prefix=f"ym-{integration.pk}")
    if product.is_archived or not actor.has_perm("yandex_market.edit_content"):
        for field in form.fields.values():
            field.disabled = True
    link = product.yandex_connections.filter(integration=integration, active=True).select_related("remote_offer").first()
    primary, parameters, advanced = [], [], []
    for field in form.visible_fields():
        path = form.paths.get(field.name, ((),))[0]
        if field.name.startswith("param_"):
            parameters.append(field)
        elif field.name == "tnved_code" or (path and path[0] in TEXT_FIELDS and path[0] != "commodityCodes"):
            primary.append(field)
        else:
            advanced.append(field)
    return {"draft": draft, "integration": integration, "form": form, "link": link, "error": error,
        "disk": disk, "disk_ready": disk_ready,
        "disk_job": SyncJob.objects.filter(key=f"ym:{integration.pk}:disk_media:{draft.pk}").first() if draft.pk else None,
        "primary_fields": primary, "parameter_fields": parameters, "advanced_fields": advanced,
        "opened": opened or bool(error) or bool(form.errors), "images": draft.images.filter(active=True) if draft.pk else [],
        "local_images": [{"key": key, "label": label, "rights": rights} for key, _, label, rights in local_images(product, integration)],
        "category": CategorySchema.objects.filter(category_id=draft.category_id).first(),
        "categories": CategorySchema.objects.order_by("name", "category_id")}


def product_draft_contexts(product, actor):
    if not actor.has_perm("yandex_market.view_integration"):
        return []
    return [draft_context(product, integration, actor) for integration in Integration.objects.order_by("pk")]


def _target(request, kind, pk, integration_id, *, edit=True):
    require_draft_access(request.user, edit=edit)
    model = {"cd": CD, "tech": Tech}.get(kind)
    if model is None:
        raise Http404
    product = get_object_or_404(model, pk=pk)
    if edit and product.is_archived:
        raise ValidationError("Архивный товар нельзя изменять.")
    integration = get_object_or_404(Integration, pk=integration_id)
    return product, integration, load_draft(product, integration)


def _editor(request, product, integration, *, form=None, error="", status=400):
    from catalog.nomenclature_forms import CDCardForm, TechCardForm
    from catalog.nomenclature_views import _render_detail
    klass = CDCardForm if product._meta.model_name == "cd" else TechCardForm
    return _render_detail(request, product=product, product_kind=product._meta.model_name,
        form=klass(instance=product, user=request.user),
        yandex_override=draft_context(product, integration, request.user, form=form, error=error, opened=True),
        response_status=status)


def guarded(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except (ValidationError, MarketError, IntegrityError) as exc:
            message = "Данные изменены другим сотрудником. Обновите страницу." if isinstance(exc, IntegrityError) else " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            return render(request, "yandex_market/error.html", {"error": message}, status=400)
    return login_required(wrapped)


def _save_editor_form(request, product, integration, draft):
    """Сохраняет только локальный черновик для обычной кнопки и экспорта ZIP."""
    form = ContentForm(request.POST, draft=draft, prefix=f"ym-{integration.pk}")
    if not form.is_valid():
        return form, None
    try:
        saved = save_draft(product=product, integration=integration, actor=request.user,
            revision=form.cleaned_data["revision"], content=form.cleaned_data["content"],
            parameters=form.cleaned_data["parameters"], category_id=draft.category_id)
    except ValidationError as exc:
        form.add_error(None, exc)
        return form, None
    return form, saved


@guarded
@require_POST
def save(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    form, saved = _save_editor_form(request, product, integration, draft)
    if saved is None:
        return _editor(request, product, integration, form=form)
    messages.success(request, "Черновик сохранён в CRM. Данные на Маркет не отправлялись.")
    return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")


def _revision(request):
    value = request.POST.get("revision", "")
    if not value.isascii() or not value.isdecimal():
        raise ValidationError("Отсутствует ревизия черновика.")
    return int(value)


@guarded
@require_POST
def disk_images(request, kind, pk, integration_id):
    from .disk_media import _lock_integration, disk_token, storage_signature
    from .queue import enqueue
    from .services import audit
    product, integration, draft = _target(request, kind, pk, integration_id)
    if not request.user.has_perm("yandex_market.retry_sync"):
        raise PermissionDenied
    if request.POST.get("confirm_public") != "yes":
        raise ValidationError("Подтвердите публикацию выбранных фото по ссылке.")
    with transaction.atomic():
        current = _lock_integration(integration.pk, storage_signature(integration))
        disk_token(current)
        draft = load_draft(product, current)
        if not draft.pk or draft.revision != _revision(request):
            raise ValidationError("Сохраните актуальный черновик и повторите загрузку на Диск.")
        images = list(draft.images.filter(active=True))
        if not images or any(not image.rights_confirmed_by_id for image in images):
            raise ValidationError("Выберите фотографии и подтвердите права на них.")
        job = enqueue(current, "disk_media", draft.pk, {"draft_id": draft.pk, "revision": draft.revision,
            "version": storage_signature(current)}, actor=request.user)
        audit(current, request.user, "disk_images_requested", f"draft:{draft.pk}", count=len(images), job_id=job.pk)
    messages.success(request, "Фотографии поставлены в очередь загрузки на Диск. Обновите карточку через несколько секунд.")
    return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")


@guarded
@require_POST
def category(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    revision = _revision(request)
    if draft.revision != revision:
        return _editor(request, product, integration, error="Черновик изменился. Обновите страницу.")
    value = request.POST.get("category", "")
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        return _editor(request, product, integration, error="Выберите листовую категорию Маркета.")
    try:
        schema = CategorySchema.objects.filter(category_id=int(value)).first()
        if not schema or "parameters" not in schema.schema or request.POST.get("refresh") == "yes":
            schema = refresh_category(int(value), client=YandexMarketClient(integration, actor=request.user))
        save_draft(product=product, integration=integration, actor=request.user, revision=revision,
            content=draft.content, parameters=draft.parameters, category_id=schema.category_id,
            discard_parameters=request.POST.get("discard_parameters") == "yes")
    except (ValidationError, MarketError) as exc:
        return _editor(request, product, integration, error=" ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
    return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")


@guarded
def categories(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    if request.method == "POST":
        tree = YandexMarketClient(integration, actor=request.user).call("getCategoriesTree", body={}).get("result", {})
        with transaction.atomic():
            Integration.objects.filter(pk=integration.pk).update(last_sync_at=F("last_sync_at"))
            integration.refresh_from_db(fields=["configuration"])
            integration.configuration = {**integration.configuration, "category_tree": tree}
            integration.save(update_fields=["configuration"])
    query = request.GET.get("q", "").strip().casefold()
    rows = []
    def flatten(node, parent=""):
        name = (parent + " / " if parent else "") + node.get("name", "")
        children = node.get("children") or []
        if not children and node.get("id") and (not query or query in name.casefold() or query == str(node["id"])):
            rows.append({"id": node["id"], "name": name})
        for child in children:
            flatten(child, name)
    flatten(integration.configuration.get("category_tree", {}))
    from django.core.paginator import Paginator
    return render(request, "yandex_market/draft_categories.html", {"product": product, "integration": integration,
        "draft": draft, "q": request.GET.get("q", ""), "page": Paginator(rows, 50).get_page(request.GET.get("page"))})


@guarded
@require_POST
def images(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    if not draft.pk:
        return _editor(request, product, integration, error="Сначала сохраните черновик.")
    try:
        action = request.POST.get("action")
        values = {"draft": draft, "actor": request.user, "revision": _revision(request)}
        if action in {"upload", "crm"}:
            if request.POST.get("rights_confirmed") != "yes":
                raise ValidationError("Подтвердите права на выбранные изображения.")
            rows = []
            if action == "upload":
                uploads = request.FILES.getlist("images")
                if not uploads or len(uploads) > 30:
                    raise ValidationError("Выберите от 1 до 30 изображений.")
                for upload in uploads:
                    if upload.size > MAX_IMAGE:
                        raise ValidationError("Изображение превышает 20 МБ.")
                    rows.append({"data": upload.read(MAX_IMAGE + 1), "source": {"type": "user_upload"}, "rights_status": "user_confirmed"})
            else:
                lookup = {key: field for key, field, _, _ in local_images(product, integration)}
                keys = request.POST.getlist("source")
                if not keys or set(keys) - set(lookup) or len(keys) > 30:
                    raise ValidationError("Выберите изображения именно этого товара.")
                rows = [{"data": read_local_image(lookup[key]), "source": {"source_id": key}, "rights_status": "user_confirmed"} for key in keys]
            values["images"] = rows
        elif action == "order":
            values["order"] = request.POST.getlist("image")
        elif action == "remove":
            key = request.POST.get("image", "")
            if not key.isdecimal() or not draft.images.filter(pk=int(key), active=True).exists():
                raise ValidationError("Изображение не найдено в этом черновике.")
            values["remove"] = int(key)
        else:
            raise ValidationError("Неизвестное действие с изображениями.")
        change_images(**values)
    except (ValidationError, MarketError) as exc:
        if isinstance(exc, MarketError):
            return _editor(request, product, integration, error=str(exc))
        return _editor(request, product, integration, error=" ".join(exc.messages))
    return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")


@guarded
@require_GET
def image(request, image_id):
    require_draft_access(request.user)
    item = get_object_or_404(YandexDraftImage.objects.select_related("draft"), pk=image_id)
    response = FileResponse(item.image.storage.open(item.image.name, "rb"), content_type="image/png")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@guarded
@require_GET
def disk_preview(request, token):
    from django.core import signing
    from .models import Media
    from .storage import YandexDiskStorage, is_disk_name
    require_draft_access(request.user)
    try:
        name = signing.loads(token, salt="yandex-disk-preview", max_age=86400)
    except signing.BadSignature:
        raise Http404 from None
    if (not isinstance(name, str) or not is_disk_name(name)
            or not (YandexDraftImage.objects.filter(image=name).exists() or Media.objects.filter(image=name).exists())):
        raise Http404
    response = FileResponse(YandexDiskStorage().open(name, "rb"), content_type="image/png")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@guarded
@require_http_methods(["GET", "POST"])
def export(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id, edit=request.method == "POST")
    if request.method == "POST":
        form, saved = _save_editor_form(request, product, integration, draft)
        if saved is None:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({"ok": False, "errors": form.errors.get_json_data()}, status=400)
            return _editor(request, product, integration, form=form)
        draft = saved
    elif not draft.pk:
        messages.info(request, "Нажмите «Скачать AI-шаблон» в карточке товара: CRM сохранит локальный черновик и сформирует ZIP одним действием.")
        return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")
    try:
        data = export_archive(draft, request.user)
    except ValidationError as exc:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": False, "message": " ".join(exc.messages), "revision": draft.revision}, status=400)
        return _editor(request, product, integration, error=" ".join(exc.messages))
    response = FileResponse(BytesIO(data), as_attachment=True, filename=f"GameBAT_Yandex_{kind.upper()}_{pk}.zip", content_type="application/zip")
    response["X-Draft-Revision"] = str(draft.revision)
    return response


@guarded
@require_POST
def upload(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    if "archive" not in request.FILES:
        return _editor(request, product, integration, error="Выберите ZIP с результатом AI.")
    try:
        item = stage_import(draft, request.user, request.FILES["archive"])
    except ValidationError as exc:
        return _editor(request, product, integration, error=" ".join(exc.messages))
    return redirect("yandex_market:draft_import", import_id=item.pk)


def _review_item(request, import_id):
    require_draft_access(request.user, edit=True)
    return get_object_or_404(YandexCardImport.objects.select_related("draft__cd", "draft__tech", "draft__integration"),
        pk=import_id, created_by=request.user)


def _review_form(item, proposal, data=None):
    draft = copy.copy(item.draft)
    draft.content = {**draft.content, **proposal["card"]["content"]}
    draft.parameters = proposal["card"]["parameterValues"]
    form = ContentForm(data, draft=draft, prefix="ai")
    for name in list(form.fields):
        path = form.paths.get(name, ((),))[0]
        if name not in {"revision", "tnved_code"} and not name.startswith("param_") and (not path or path[0] not in TEXT_FIELDS):
            del form.fields[name]
            form.paths.pop(name, None)
    return form


@guarded
def review(request, import_id):
    item = _review_item(request, import_id)
    proposal = inspect_review(item, request.user)
    form = _review_form(item, proposal, request.POST if request.method == "POST" else None)
    error = ""
    if request.method == "POST" and form.is_valid():
        try:
            if request.POST.get("confirm") != "yes":
                raise ValidationError("Подтвердите сохранение выбранных изменений в черновик.")
            indexes = request.POST.getlist("selected_image")
            positions = []
            for key in indexes:
                value = request.POST.get("position_" + key, "")
                if not value.isdecimal():
                    raise ValidationError("Укажите числовой порядок фотографий.")
                positions.append((int(value), key))
            if len({position for position, _ in positions}) != len(positions):
                raise ValidationError("Порядок фотографий не должен повторяться.")
            draft = apply_import(item=item, actor=request.user, content=form.cleaned_data["content"],
                parameters=form.cleaned_data["parameters"], accept=set(request.POST.getlist("accept")),
                image_order=[key for _, key in sorted(positions)], confirmed_rights=set(request.POST.getlist("rights")))
            messages.success(request, "Результат AI сохранён в черновик. Публикация, цены и остатки не изменялись.")
            return redirect(product_url(draft.product) + f"?ym_open={draft.integration_id}#yandex")
        except ValidationError as exc:
            error = " ".join(exc.messages)
    before = {key: item.draft.content.get(key, "") for key in TEXT_FIELDS}
    fields = [{"key": key, "label": "Код ТН ВЭД и товарные коды" if key == "commodityCodes" else key,
        "before": before[key], "after": proposal["card"]["content"].get(key, "")} for key in sorted(TEXT_FIELDS)]
    selected = set(request.POST.getlist("selected_image"))
    rights = set(request.POST.getlist("rights"))
    preview_images = [{**row, "index": index, "selected": str(index) in selected,
        "position": request.POST.get(f"position_{index}", str(index + 1)), "rights_confirmed": str(index) in rights}
        for index, row in enumerate(proposal["images"])]
    return render(request, "yandex_market/draft_import.html", {"item": item, "proposal": proposal, "form": form,
        "comparisons": fields, "error": error, "accepted_fields": set(request.POST.getlist("accept")),
        "preview_images": preview_images}, status=400 if error or form.errors else 200)


@guarded
@require_GET
def review_image(request, import_id, index):
    item = _review_item(request, import_id)
    proposal = inspect_review(item, request.user)
    if index >= len(proposal["images"]):
        raise Http404
    response = HttpResponse(proposal["images"][index]["data"], content_type="image/png")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@guarded
@require_POST
def check(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    result = readiness(draft)
    return _editor(request, product, integration, error=" ".join(result["errors"]) if result["errors"] else "Проверка завершена: карточка готова. Отправка не выполнялась.", status=200)


@guarded
@require_POST
def publish(request, kind, pk, integration_id):
    product, integration, draft = _target(request, kind, pk, integration_id)
    error = ""
    form = FBSProductForm(request.POST if request.POST.get("action") == "inputs" else None, product=product, user=request.user)
    if not form.is_bound:
        form.initial["yandex_pricing_integration"] = integration
        form.initial["yandex_pricing_category"] = CategorySchema.objects.filter(category_id=draft.category_id).first()
    if request.POST.get("action") == "inputs" and form.is_valid():
        try:
            product, _ = save_product_inputs(actor=request.user, product=product,
                changes={field: form.cleaned_data[field] for field in form.allowed_fields}, version=form.cleaned_data["version"])
            draft = load_draft(product, integration)
            form = FBSProductForm(product=product, user=request.user)
        except ValidationError as exc:
            error = " ".join(exc.messages)
    result = prepare_publication(draft, request.user)
    if request.POST.get("action") == "send":
        try:
            if request.POST.get("confirm") != "yes":
                raise ValidationError("Подтвердите рассчитанную сумму и отправку.")
            sent = publish_draft(draft, request.user, request.POST.get("token", ""))
            if "existing" in sent:
                messages.info(request, "offerId уже существует на Маркете. Подтвердите стандартную привязку.")
                return redirect("yandex_market:bind", pk=sent["existing"].pk)
            messages.success(request, "Запрос поставлен в очередь. Принятие API и публикация проверяются отдельно.")
            return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")
        except (ValidationError, MarketError) as exc:
            error = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
    return render(request, "yandex_market/draft_publish.html", {"product": product, "integration": integration,
        "draft": draft, "result": result, "form": form, "error": error, "back_url": product_url(product) + "#yandex"})


@guarded
@require_POST
def status(request, kind, pk, integration_id):
    product, integration, _ = _target(request, kind, pk, integration_id, edit=False)
    require_draft_access(request.user, edit=True)
    link = get_object_or_404(product.yandex_connections, integration=integration, active=True)
    refresh_offer(link.remote_offer, client=YandexMarketClient(integration, actor=request.user))
    return redirect(product_url(product) + f"?ym_open={integration.pk}#yandex")
