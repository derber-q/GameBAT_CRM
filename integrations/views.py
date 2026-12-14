"""HTTP-обработчики: доступ, формы, вызов сервисов и ответ пользователю Avito, ReefAPI и Google Sheets.

Внешние вызовы могут менять реальные данные; тесты подменяют API, обмен выполняет worker."""
import logging
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.utils import OperationalError, ProgrammingError
from django.db.models import F, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters

from catalog.models import CD, Tech
from core.decorators import permission_required_any

from .client import AvitoAPIError
from .forms import AvitoPhotoForm, AvitoProfileForm, CredentialForm, ProductTargetForm
from .models import (
    AvitoListingConnection,
    AvitoProductPhoto,
    AvitoProductProfile,
    AvitoRemoteListing,
    AvitoSyncJob,
    AvitoSyncLog,
    GoogleSheetsSyncJob,
    IntegrationCredential,
    ReefApiCredential,
)
from .reef_api import ReefApiError
from .reef_settings import check_connection as check_reef_connection, save_key as save_reef_key
from .google_sheets import NOMENCLATURE_SHEET_NAME, get_google_sheets_integration, save_google_sheets_settings
from .google_tasks import enqueue_google_sheets_sync
from .queue import enqueue_periodic, enqueue_profile_sync_after_commit
from .required_actions import get_avito_required_actions, get_avito_required_action_counts
from .services import (
    bind_listing,
    check_avito_connection,
    get_avito_credential,
    get_or_create_profile,
    global_stock,
    rebind_listing,
    unbind_listing,
    save_avito_credentials,
    update_profile,
)

logger = logging.getLogger("gamebat.business")


def _error_text(exc):
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    return str(exc)


@permission_required_any("integrations.view_integrations")
def api_keys(request):
    credential = get_avito_credential()
    form = CredentialForm()
    google_sheets = get_google_sheets_integration()
    google_job = GoogleSheetsSyncJob.objects.order_by("-created_at", "-pk").first()
    return render(request, "integrations/api_keys.html", {
        "credential": credential, "form": form, "google_sheets": google_sheets,
        "reef_credential": ReefApiCredential.objects.filter(pk=1).first(),
        "google_job": google_job,
        "google_nomenclature_sheet_name": NOMENCLATURE_SHEET_NAME,
        "google_credentials_configured": bool(settings.GOOGLE_SERVICE_ACCOUNT_FILE),
    })


@require_POST
@sensitive_post_parameters("api_key")
@permission_required_any("integrations.manage_integration_credentials")
def reef_key_save(request):
    try:
        save_reef_key(request.POST.get("api_key"))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Ключ ReefAPI сохранён в зашифрованном виде.")
    return redirect("integrations:api_keys")


@require_POST
@permission_required_any("integrations.manage_integration_credentials")
def reef_connection_check(request):
    try:
        check_reef_connection()
    except ReefApiError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Подключение к ReefAPI работает.")
    return redirect("integrations:api_keys")


@require_POST
@permission_required_any("integrations.manage_integration_credentials")
def google_sheets_settings_save(request):
    try:
        save_google_sheets_settings(
            spreadsheet_url=request.POST.get("spreadsheet_url"),
            sheet_name=request.POST.get("sheet_name"),
            enabled=request.POST.get("enabled") == "on",
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Параметры Google Sheets сохранены.")
    return redirect("integrations:api_keys")


@require_POST
@permission_required_any("integrations.manual_google_sheets_sync")
def google_sheets_sync(request):
    integration = get_google_sheets_integration()
    if not settings.GOOGLE_SERVICE_ACCOUNT_FILE:
        messages.error(request, "На сервере не задан GOOGLE_SERVICE_ACCOUNT_FILE.")
    elif not integration.enabled:
        messages.error(request, "Синхронизация Google Sheets отключена.")
    else:
        job = enqueue_google_sheets_sync(requested_by=request.user, manual=True)
        logger.info(
            "Ручная синхронизация Google Sheets поставлена в очередь: user_id=%s job_id=%s",
            request.user.pk, job.pk,
        )
        messages.success(request, "Синхронизация поставлена в очередь.")
    return redirect("integrations:api_keys")


@require_POST
@permission_required_any("integrations.manage_integration_credentials")
def credentials_save(request):
    form = CredentialForm(request.POST)
    if form.is_valid():
        try:
            save_avito_credentials(actor=request.user, **form.cleaned_data)
        except (ValidationError, AvitoAPIError) as exc:
            messages.error(request, _error_text(exc))
        else:
            messages.success(request, "Параметры Avito зашифрованы и подключение проверено.")
    else:
        messages.error(request, "Проверьте параметры подключения.")
    return redirect("integrations:api_keys")


@require_POST
@permission_required_any("integrations.manage_integration_credentials")
def credentials_check(request):
    try:
        check_avito_connection(actor=request.user)
    except (ValidationError, AvitoAPIError) as exc:
        messages.error(request, _error_text(exc))
    else:
        messages.success(request, "Подключение к Avito работает.")
    return redirect("integrations:api_keys")


@permission_required_any("integrations.view_avito_integration")
def avito_dashboard(request):
    credential = get_avito_credential()
    manual_jobs = AvitoSyncJob.objects.filter(job_type=AvitoSyncJob.JobType.MANUAL)
    requested_run = request.GET.get("run", "")
    manual_job = (
        manual_jobs.filter(pk=int(requested_run)).first()
        if requested_run.isdigit() else manual_jobs.order_by("-created_at", "-pk").first()
    )
    actions = get_avito_required_actions()
    request._avito_action_counts = get_avito_required_action_counts(actions=actions)
    context = {
        "required_actions": actions,
        "actions_refresh_job": AvitoSyncJob.objects.filter(job_type=AvitoSyncJob.JobType.STATUS_REFRESH).first(),
        "credential": credential,
        "linked_count": AvitoListingConnection.objects.count(),
        "unlinked_count": AvitoRemoteListing.objects.filter(connection__isnull=True).exclude(status__iexact="removed").count(),
        "error_count": AvitoProductProfile.objects.filter(
            Q(cd__is_archived=False) | Q(tech__is_archived=False),
            sync_status=AvitoProductProfile.SyncStatus.ERROR,
        ).count(),
        "last_log": AvitoSyncLog.objects.filter(result=AvitoSyncLog.Result.SUCCESS).first(),
        "pending_count": AvitoSyncJob.objects.filter(status=AvitoSyncJob.Status.PENDING).count(),
        "manual_job": manual_job,
        "active_manual_job": manual_jobs.filter(
            status__in=(AvitoSyncJob.Status.PENDING, AvitoSyncJob.Status.RUNNING)
        ).order_by("-created_at", "-pk").first(),
    }
    return render(request, "integrations/avito_dashboard.html", context)


@require_GET
@never_cache
@permission_required_any("integrations.view_avito_integration")
def required_actions_count(request):
    try:
        if request.GET.get('events') == '1':
            return JsonResponse({**get_avito_required_action_counts(include_keys=True),
                'observed_at': timezone.now().isoformat()})
        return JsonResponse(get_avito_required_action_counts())
    except (OperationalError, ProgrammingError):
        return JsonResponse({'error': 'Данные необходимых действий временно недоступны.'}, status=503)


@require_POST
@permission_required_any("integrations.manual_avito_sync")
def required_actions_refresh(request):
    credential = get_avito_credential()
    if not credential or not credential.is_configured:
        messages.error(request, "Сначала настройте подключение к Avito.")
        return redirect("integrations:avito")
    with transaction.atomic():
        job, created = AvitoSyncJob.objects.select_for_update().get_or_create(
            dedupe_key="required-actions-refresh",
            defaults={"job_type": AvitoSyncJob.JobType.STATUS_REFRESH,
                      "run_after": timezone.now(), "phase": "Ожидает запуска обработчика"},
        )
        if not created and job.status not in (AvitoSyncJob.Status.PENDING, AvitoSyncJob.Status.RUNNING):
            job.status = AvitoSyncJob.Status.PENDING
            job.run_after = timezone.now()
            job.attempts = 0
            job.last_error = ""
            job.phase = "Ожидает запуска обработчика"
            job.started_at = job.finished_at = None
            job.save()
    return redirect(reverse("integrations:avito") + "#required-actions")


@require_GET
@permission_required_any("integrations.view_avito_integration")
def required_actions_status(request, pk):
    job = get_object_or_404(AvitoSyncJob, pk=pk, job_type=AvitoSyncJob.JobType.STATUS_REFRESH)
    response = JsonResponse({
        "status": job.status, "phase": job.phase, "error": job.last_error,
        "retry_at": timezone.localtime(job.run_after).strftime("%d.%m.%Y %H:%M")
        if job.status == AvitoSyncJob.Status.PENDING and job.attempts else "",
    })
    response["Cache-Control"] = "no-store"
    return response


@require_POST
@permission_required_any("integrations.manual_avito_sync")
def manual_sync(request):
    credential = get_avito_credential()
    if not credential or not credential.is_configured:
        messages.error(request, "Сначала настройте подключение к Avito.")
        return redirect("integrations:avito")
    active_job = AvitoSyncJob.objects.filter(
        job_type=AvitoSyncJob.JobType.MANUAL,
        status__in=(AvitoSyncJob.Status.PENDING, AvitoSyncJob.Status.RUNNING),
    ).order_by("-created_at", "-pk").first()
    if active_job:
        return redirect(f"{reverse('integrations:avito')}?run={active_job.pk}")
    job = AvitoSyncJob.objects.create(
        dedupe_key=f"manual:{uuid4().hex}", job_type=AvitoSyncJob.JobType.MANUAL,
        status=AvitoSyncJob.Status.PENDING, run_after=timezone.now(),
        phase="Ожидает запуска",
    )
    return redirect(f"{reverse('integrations:avito')}?run={job.pk}")


@require_GET
@permission_required_any("integrations.view_avito_integration")
def manual_sync_status(request, pk):
    job = get_object_or_404(AvitoSyncJob, pk=pk, job_type=AvitoSyncJob.JobType.MANUAL)
    return JsonResponse({
        "status": job.status,
        "phase": job.phase or job.get_status_display(),
        "current_item": job.current_item,
        "total": job.total_count,
        "checked": job.checked_count,
        "changed": job.changed_count,
        "stock_changed": job.stock_changed_count,
        "price_changed": job.price_changed_count,
        "failed": job.failed_count,
        "skipped": job.skipped_count,
        "error": job.last_error,
        "details": job.details,
        "retry_at": timezone.localtime(job.run_after).strftime("%d.%m.%Y %H:%M")
        if job.status == AvitoSyncJob.Status.PENDING and job.attempts else "",
    })


@permission_required_any("integrations.view_avito_integration")
def connections(request):
    query = str(request.GET.get("q") or "").strip()
    unlinked = AvitoRemoteListing.objects.filter(connection__isnull=True).exclude(status__iexact="removed")
    linked = AvitoListingConnection.objects.select_related(
        "remote_listing", "profile", "profile__cd", "profile__tech"
    )
    if query:
        remote_filter = Q(title__icontains=query) | Q(status__icontains=query)
        linked_filter = (
            Q(remote_listing__title__icontains=query) | Q(remote_listing__status__icontains=query)
            | Q(profile__cd__name__icontains=query) | Q(profile__tech__name__icontains=query)
        )
        if query.isdigit():
            remote_filter |= Q(avito_item_id=int(query))
            linked_filter |= Q(remote_listing__avito_item_id=int(query)) | Q(profile__cd_id=int(query)) | Q(profile__tech_id=int(query))
        unlinked = unlinked.filter(remote_filter)
        linked = linked.filter(linked_filter)
    context = {
        "query": query,
        "unlinked_page": Paginator(unlinked, 25).get_page(request.GET.get("unlinked_page")),
        "linked_page": Paginator(linked, 25).get_page(request.GET.get("linked_page")),
    }
    return render(request, "integrations/connections.html", context)


@require_POST
@permission_required_any("integrations.manual_avito_sync")
def listings_refresh(request):
    enqueue_periodic(AvitoSyncJob.JobType.REFRESH)
    messages.success(request, "Обновление списка объявлений поставлено в очередь.")
    return redirect("integrations:connections")


@permission_required_any("integrations.bind_avito_listing")
def listing_bind(request, pk):
    listing = get_object_or_404(AvitoRemoteListing, pk=pk, connection__isnull=True)
    query = request.GET.get("q", "")
    form = ProductTargetForm(request.POST or None, query=query)
    if request.method == "POST" and form.is_valid():
        kind, product = form.cleaned_data["product_ref"]
        try:
            connection = bind_listing(listing=listing, product=product, product_kind=kind, actor=request.user,
                                      sell_on_avito=form.cleaned_data['sell_on_avito'] if 'sell_intent_present' in request.POST else None)
        except (ValidationError, AvitoAPIError) as exc:
            form.add_error(None, _error_text(exc))
        else:
            flag_status = "включён" if connection.profile.sell_on_avito else "выключен"
            messages.success(request, f"Объявление связано с товаром. Флаг продажи на Avito {flag_status}.")
            return redirect("integrations:connections")
    return render(request, "integrations/bind.html", {"listing": listing, "form": form, "query": query})


@permission_required_any("integrations.rebind_avito_listing")
def listing_rebind(request, pk):
    connection = get_object_or_404(
        AvitoListingConnection.objects.select_related("remote_listing", "profile", "profile__cd", "profile__tech"), pk=pk
    )
    query = request.GET.get("q", "")
    form = ProductTargetForm(request.POST or None, query=query)
    if request.method == "POST" and form.is_valid():
        kind, product = form.cleaned_data["product_ref"]
        try:
            connection = rebind_listing(connection=connection, product=product, product_kind=kind, actor=request.user,
                                        sell_on_avito=form.cleaned_data['sell_on_avito'] if 'sell_intent_present' in request.POST else None)
        except (ValidationError, AvitoAPIError) as exc:
            form.add_error(None, _error_text(exc))
        else:
            flag_status = 'включён' if connection.profile.sell_on_avito else 'выключен'
            messages.success(request, f"Объявление перепривязано. Его Avito ID сохранён. Флаг продажи на Avito {flag_status}.")
            return redirect("integrations:connections")
    return render(request, "integrations/rebind.html", {"connection": connection, "form": form, "query": query})


@permission_required_any("integrations.rebind_avito_listing")
@require_POST
def listing_unbind(request, pk):
    connection = get_object_or_404(AvitoListingConnection, pk=pk)
    unbind_listing(connection=connection, actor=request.user)
    messages.success(request, "Связь удалена. Объявление находится в списке несвязанных. Само объявление на Avito сохранено.")
    return redirect("integrations:connections")


def product_avito_context(product, product_kind, user):
    profile = get_or_create_profile(product, product_kind)
    try:
        connection = profile.connection
    except AvitoListingConnection.DoesNotExist:
        connection = None
    return {
        "avito_profile": profile,
        "avito_connection": connection,
        "avito_profile_form": AvitoProfileForm(instance=profile),
        "avito_photo_form": AvitoPhotoForm(),
        "avito_global_stock": global_stock(profile),
        "can_manage_avito": user.is_superuser or user.has_perm("integrations.manage_avito_product"),
    }


def _product_and_profile(product_kind, pk):
    model = CD if product_kind == "cd" else Tech if product_kind == "tech" else None
    if model is None:
        raise ValidationError("Некорректный тип товара.")
    product = get_object_or_404(model.objects.active(), pk=pk)
    return product, get_or_create_profile(product, product_kind)


@require_POST
@permission_required_any("integrations.manage_avito_product")
def product_profile_save(request, product_kind, pk):
    product, profile = _product_and_profile(product_kind, pk)
    form = AvitoProfileForm(request.POST, instance=profile)
    if form.is_valid():
        try:
            update_profile(profile=profile, data=form.cleaned_data, actor=request.user)
        except (ValidationError, AvitoAPIError) as exc:
            form.add_error(None, _error_text(exc))
        else:
            messages.success(request, "Настройки Avito сохранены; синхронизация поставлена в очередь.")
    if form.errors:
        if not request.user.has_perm("catalog.view_nomenclature"):
            return render(request, "integrations/product_form_error.html", {"form": form, "product_kind": product_kind, "product": product}, status=400)
        from catalog.nomenclature_forms import CDCardForm, TechCardForm
        from catalog.nomenclature_views import _render_detail
        form_class = CDCardForm if product_kind == "cd" else TechCardForm
        return _render_detail(request, product=product, product_kind=product_kind,
            form=form_class(instance=product, user=request.user),
            avito_override={"avito_profile_form": form, "avito_opened": True}, response_status=400)
    return redirect(f"nomenclature:{product_kind}_detail", pk=product.pk)


@require_POST
@permission_required_any("integrations.manage_avito_product")
def product_photo_add(request, product_kind, pk):
    product, profile = _product_and_profile(product_kind, pk)
    form = AvitoPhotoForm(request.POST, request.FILES)
    if form.is_valid():
        with transaction.atomic():
            photo = form.save(commit=False)
            photo.profile = profile
            photo.sort_order = (profile.photos.order_by("-sort_order").values_list("sort_order", flat=True).first() or -1) + 1
            photo.save()
            enqueue_profile_sync_after_commit(profile.pk)
        messages.success(request, "Фотография добавлена.")
    else:
        messages.error(request, " ".join(sum(form.errors.values(), [])))
    return redirect(reverse(f"nomenclature:{product_kind}_detail", args=[product.pk]) + "?avito_open=1#avito")


@require_GET
@permission_required_any("integrations.manage_avito_product")
def product_photo_image(request, product_kind, pk, photo_id):
    from django.http import Http404
    from catalog.nomenclature_views import _media_response

    if product_kind not in {"cd", "tech"}:
        raise Http404
    photo = get_object_or_404(AvitoProductPhoto, pk=photo_id,
        **{f"profile__{product_kind}_id": pk, f"profile__{product_kind}__is_archived": False})
    return _media_response(photo.image)


@require_POST
@permission_required_any("integrations.manage_avito_product")
def product_photo_delete(request, product_kind, pk, photo_id):
    product, profile = _product_and_profile(product_kind, pk)
    photo = get_object_or_404(AvitoProductPhoto, pk=photo_id, profile=profile)
    with transaction.atomic():
        storage, name = photo.image.storage, photo.image.name
        photo.delete()
        transaction.on_commit(lambda: storage.delete(name))
        enqueue_profile_sync_after_commit(profile.pk)
    messages.success(request, "Фотография удалена.")
    return redirect(f"nomenclature:{product_kind}_detail", pk=product.pk)


@require_POST
@permission_required_any("integrations.manage_avito_product")
def product_photo_move(request, product_kind, pk, photo_id):
    product, profile = _product_and_profile(product_kind, pk)
    photo = get_object_or_404(AvitoProductPhoto, pk=photo_id, profile=profile)
    direction = request.POST.get("direction")
    ordered = list(profile.photos.order_by("sort_order", "id"))
    index = ordered.index(photo)
    target_index = index - 1 if direction == "up" else index + 1
    if 0 <= target_index < len(ordered):
        ordered[index], ordered[target_index] = ordered[target_index], ordered[index]
        with transaction.atomic():
            AvitoProductPhoto.objects.filter(profile=profile).update(sort_order=F("sort_order") + 1000)
            for order, item in enumerate(ordered):
                AvitoProductPhoto.objects.filter(pk=item.pk).update(sort_order=order)
            enqueue_profile_sync_after_commit(profile.pk)
    return redirect(f"nomenclature:{product_kind}_detail", pk=product.pk)
