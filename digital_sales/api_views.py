"""Сверка в существующем цифровом разделе; закрытые результаты выдаются только POST."""
import json
from django.contrib import messages
from django.core.exceptions import ValidationError,ObjectDoesNotExist
from digital_prices.api import APIError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render,redirect,get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods,require_POST
from django.views.decorators.debug import sensitive_variables
from core.decorators import permission_required_all
from .api_import import available
from .api_models import PurchaseSyncConfig,ExternalOrder,ExternalPurchase,ApiConflict
from .api_forms import SyncConfigurationForm,MatchForm
from . import api_admin
from .crypto import decrypt
from .models import DigitalOrder,AuditEvent
from .api_presentation import STATUS_LABELS,CONFLICT_LABELS


@never_cache
@permission_required_all('digital_sales.view_digital_sales','digital_sales.view_digital_reconciliation')
@require_http_methods(['GET','POST'])
def dashboard(request):
    if not available(): return render(request,'digital_sales/api_dashboard.html',{'installed':False})
    current=PurchaseSyncConfig.objects.select_related('supplier').order_by('pk').first()
    form=SyncConfigurationForm(initial={'supplier':current.supplier_id,'enabled':current.enabled,
        'numbers_verified':current.numbers_verified,'evidence':current.identity_evidence,'revision':current.revision} if current else None)
    if request.method=='POST':
        try:
            if request.POST.get('action')=='configure':
                form=SyncConfigurationForm(request.POST)
                if form.is_valid():
                    data=form.cleaned_data
                    api_admin.configure(actor=request.user,supplier_id=data['supplier'].pk,
                        enabled=data['enabled'],numbers_verified=data['numbers_verified'],evidence=data['evidence'],revision=data['revision'])
                    messages.success(request,'Настройки чтения заказов сохранены.')
                    return redirect('digital_sales:api_dashboard')
            elif request.POST.get('action')=='rescan':
                api_admin.request_rescan(actor=request.user,config_id=request.POST.get('config'),full=True)
                messages.success(request,'Назначен повторный обход доступной истории. Новая закупка не создаётся.')
                return redirect('digital_sales:api_dashboard')
            else: raise ValidationError('Неизвестное действие.')
        except (ValidationError,ObjectDoesNotExist,APIError,ValueError) as exc:
            messages.error(request,'; '.join(exc.messages) if isinstance(exc,ValidationError) else 'Проверьте выбранные записи и состояние синхронизации.')
    from .views import _page
    rows=ExternalOrder.objects.select_related('supplier','intent').order_by('-pk')
    return render(request,'digital_sales/api_dashboard.html',{'installed':True,'form':form,
        'configs':PurchaseSyncConfig.objects.select_related('supplier','actor'),
        'external_orders':_page(request,rows,'page',40),
        'conflicts':ApiConflict.objects.filter(resolved_at__isnull=True).select_related('external_order','digital_order')[:50]})


@never_cache
@permission_required_all('digital_sales.view_digital_sales','digital_sales.view_digital_reconciliation')
@require_http_methods(['GET','POST'])
def detail(request,pk):
    if not available(): return redirect('digital_sales:api_dashboard')
    external=get_object_or_404(ExternalOrder.objects.select_related('supplier','intent'),pk=pk)
    form=MatchForm(initial={'fingerprint':external.fingerprint})
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            if action=='rescan':
                config=PurchaseSyncConfig.objects.get(supplier=external.supplier)
                api_admin.request_rescan(actor=request.user,config_id=config.pk,external_id=external.pk)
                messages.success(request,'Назначена проверка прежнего внешнего заказа.')
            elif action=='match':
                form=MatchForm(request.POST)
                if not form.is_valid(): return render_detail(request,external,form)
                api_admin.manual_match(actor=request.user,external_id=pk,**{key:form.cleaned_data[key] for key in ('order_id','fingerprint','reason')})
                messages.success(request,'Источники сопоставлены. Исторические финансовые суммы сохранены.')
            elif action in ('keep','accept_cost','distinct'):
                if request.POST.get('confirmed')!='yes': raise ValidationError('Подтвердите проверку сохранённого учёта.')
                issue=get_object_or_404(ApiConflict,pk=request.POST.get('conflict'),external_order=external)
                if action=='distinct':
                    api_admin.confirm_distinct(actor=request.user,conflict_id=issue.pk,
                        fingerprint=request.POST.get('fingerprint'),reason=request.POST.get('reason'))
                    messages.success(request,'Подтверждение отдельной закупки сохранено. Учёт выполняется после проверки остальных условий; балансы покупателей не изменены.')
                elif action=='accept_cost':
                    api_admin.accept_api_cost(actor=request.user,conflict_id=issue.pk,
                        fingerprint=request.POST.get('fingerprint'),reason=request.POST.get('reason'))
                    messages.success(request,'Подтверждённая себестоимость уточнена с аудитом. Продажа и списания балансов не создавались.')
                else:
                    api_admin.keep_existing(actor=request.user,conflict_id=issue.pk,reason=request.POST.get('reason'))
                    messages.success(request,'Результат сверки сохранён. Денежные записи и снимки продаж не изменены.')
            else: raise ValidationError('Неизвестное действие.')
            return redirect('digital_sales:api_order',pk=pk)
        except (ValidationError,ObjectDoesNotExist,APIError,ValueError) as exc:
            messages.error(request,'; '.join(exc.messages) if isinstance(exc,ValidationError) else 'Проверьте выбранные записи и актуальный ответ API.')
    return render_detail(request,external,form)


def render_detail(request,external,form):
    positions=list(external.purchases.select_related('digital_order','accounted_purchase','shop_line'))
    external.status_label=STATUS_LABELS.get(external.status,'Ожидает данных API')
    for row in positions:
        row.cost_difference=row.cost-row.accounted_amount if row.accounted_amount is not None else None
        row.status_label=STATUS_LABELS.get(row.status,'Неизвестный статус')
    conflicts=list(external.conflicts.select_related('digital_order','resolved_by').order_by('-pk'))
    for issue in conflicts:
        issue.kind_label=CONFLICT_LABELS.get(issue.kind,'Требуется проверка источников')
    ids={row.digital_order_id for row in positions if row.digital_order_id}
    from .models import SupplierMessage
    sources=SupplierMessage.objects.filter(Q(order_id__in=ids)|Q(order_links__order_id__in=ids)).defer('encrypted_payload').distinct()
    return render(request,'digital_sales/api_order.html',{'external':external,'positions':positions,'form':form,
        'conflicts':conflicts,'needs_review':any(not row.resolved_at for row in conflicts),
        'sources':sources,'observations':external.observations.defer('encrypted_payload').order_by('-pk')[:30],
        'candidates':DigitalOrder.objects.filter(supplier=external.supplier,sale__isnull=True,ignored_at__isnull=True).exclude(state='cancelled')[:30]})


@never_cache
@require_POST
@permission_required_all('digital_sales.view_digital_sales','digital_sales.view_digital_reconciliation','digital_sales.view_digital_secrets')
@sensitive_variables()
def reveal_result(request,pk):
    if not available(): return JsonResponse({'error':'Синхронизация отключена'},status=409)
    purchase=get_object_or_404(ExternalPurchase.objects.select_related('digital_order'),pk=pk)
    AuditEvent.objects.create(order=purchase.digital_order,actor=request.user,kind='api_result_revealed',detail=f'purchase={purchase.pk}')
    response=JsonResponse({'result':decrypt(purchase.encrypted_result) if purchase.encrypted_result else None})
    response['Cache-Control']='no-store, private'
    response['Pragma']='no-cache'
    return response


def order_context(order):
    if not available(): return {}
    positions=list(order.api_purchases.select_related('external_order','accounted_purchase'))
    return {'api_positions':positions,'api_open_conflicts':order.api_conflicts.filter(resolved_at__isnull=True),
        'api_enabled':True}
