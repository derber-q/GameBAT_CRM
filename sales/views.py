"""HTTP-обработчики: доступ, формы, вызов сервисов и ответ пользователю продаж.

Склад, деньги и долг проводят штатные сервисы; исторические строки сохраняют снимки."""
import uuid
from collections import defaultdict

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction, OperationalError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET, require_POST
from django.utils.http import content_disposition_header

from consignment.models import CDConsignmentStock, TechConsignmentStock
from core.decorators import permission_required_all, permission_required_any
from core.document_drafts import complete_document_draft
from price.excel import import_wholesale_price_to_sale
from .forms import SaleCreateForm, WholesalePriceImportForm
from .models import Sale
from catalog.models import CD, Tech
from .listing import list_groups, sales_queryset, status_context
from .partner_credit import partner_credit_preview
from .partner_payments import payment_partner_choices
from .storage_locations import sale_storage_locations
from .market_controls import with_market_controls, market_context
from .invoice_excel import sale_invoice_document
from .services import (
    advance_order_status, cancel_sale, create_sale, edit_postpay_sale_items,
    set_sale_payment_method, mark_sale_paid, update_sale_note, next_order_status,
)


WHOLESALE_DRAFT_SESSION_KEY = "sale_wholesale_import_draft"


def _detail_financials(item, *, commission_applicable=True):
    commission = item.avito_commission_amount if commission_applicable else 0
    net_revenue = item.line_total - commission
    cost_total = (
        item.unit_cost_snapshot * item.quantity
        if item.unit_cost_snapshot is not None else None
    )
    return {
        "line_note": getattr(item, 'note', ''),
        "avito_commission_enabled": bool(
            commission_applicable and item.avito_commission_enabled
        ),
        "avito_commission_amount": commission,
        "revenue_after_commission": net_revenue,
        "cost_total": cost_total,
        "profit": net_revenue - cost_total if cost_total is not None else None,
    }


def _sale_destination(request, sale):
    if request.user.is_superuser or request.user.has_perm("sales.view_sale_detail"):
        return redirect("sales:detail", pk=sale.pk)
    if request.user.has_perm("sales.view_sales"):
        return redirect("sales:list")
    return redirect("core:home")


def _parse_lines(post):
    types = post.getlist("product_type")
    ids = post.getlist("product_id")
    quantities = post.getlist("quantity")
    item_ids = post.getlist("item_id") or [None] * len(types)
    line_notes = post.getlist("line_note") or [""] * len(types)
    if len(item_ids) != len(types) or len(line_notes) != len(types):
        raise ValidationError("Заполните все поля товарных позиций.")
    discounts = post.getlist("unit_discount")
    commissions = post.getlist("avito_commission_enabled")
    if not (len(types) == len(ids) == len(quantities)):
        raise ValidationError("Заполните все поля товарных позиций.")
    if discounts and len(discounts) != len(types):
        raise ValidationError("Заполните все поля товарных позиций.")
    if not discounts:
        discounts = ["0"] * len(types)
    if commissions and len(commissions) != len(types):
        raise ValidationError("Заполните флаг комиссии Avito для каждой товарной позиции.")
    if not commissions:
        commissions = ["0"] * len(types)
    lines = [
        {"product_type": types[index], "product_id": ids[index], "quantity": quantities[index],
         "unit_discount": discounts[index], "avito_commission_enabled": commissions[index],
         "item_id": item_ids[index], "line_note": line_notes[index]}
        for index in range(len(types))
        if any((types[index], ids[index], quantities[index]))
    ]
    custom_names = post.getlist("custom_name")
    custom_prices = post.getlist("custom_unit_price")
    custom_quantities = post.getlist("custom_quantity")
    custom_costs = post.getlist("custom_unit_cost")
    custom_discounts = post.getlist("custom_unit_discount")
    custom_commissions = post.getlist("custom_avito_commission_enabled")
    custom_system_kinds = post.getlist("custom_system_kind") or [""] * len(custom_names)
    if not custom_discounts:
        custom_discounts = ["0"] * len(custom_names)
    if not custom_commissions:
        custom_commissions = ["0"] * len(custom_names)
    lengths = {
        len(custom_names), len(custom_prices), len(custom_quantities),
        len(custom_costs), len(custom_discounts), len(custom_commissions), len(custom_system_kinds),
    }
    if lengths != {0} and len(lengths) != 1:
        raise ValidationError("Заполните все поля произвольных позиций.")
    lines.extend({
        "product_type": "system" if custom_system_kinds[index] else "custom", "name": custom_names[index],
        "system_kind": custom_system_kinds[index],
        "unit_price": custom_prices[index], "quantity": custom_quantities[index],
        "unit_cost": custom_costs[index], "unit_discount": custom_discounts[index],
        "avito_commission_enabled": custom_commissions[index],
    } for index in range(len(custom_names)))
    consignment_kinds = post.getlist("consignment_product_type")
    consignment_stock_ids = post.getlist("consignment_stock_id")
    consignment_quantities = post.getlist("consignment_quantity")
    if not (len(consignment_kinds) == len(consignment_stock_ids) == len(consignment_quantities)):
        raise ValidationError("Заполните все поля позиций реализации.")
    lines.extend({
        "product_type": "consignment", "product_kind": consignment_kinds[index],
        "stock_id": consignment_stock_ids[index], "quantity": consignment_quantities[index],
    } for index in range(len(consignment_kinds)))
    return lines


def _consignment_options():
    lots_by_product = defaultdict(list)
    for kind, model, field in (("cd", CDConsignmentStock, "cd"), ("tech", TechConsignmentStock, "tech")):
        for stock in model.objects.filter(quantity__gt=0, platform__partner__is_archived=False).select_related(field, "platform__partner", "warehouse"):
            product = getattr(stock, field)
            partner_id = stock.platform.partner.pk
            lots_by_product[(partner_id, kind, product.pk)].append({
                "kind": kind, "stock_id": stock.pk, "quantity": stock.quantity,
                "partner_id": partner_id, "platform_id": stock.platform_id,
                "unit_price": f"{stock.receivable_per_unit:.2f}",
                "label": f"{stock.platform.name} — {product.name} — {stock.warehouse.name} ({stock.quantity} шт.)",
            })
    options = []
    for lots in lots_by_product.values():
        partner_quantity = sum(lot["quantity"] for lot in lots)
        options.extend({**lot, "partner_quantity": partner_quantity} for lot in lots)
    return sorted(options, key=lambda row: row["label"].casefold())


def _posted_initial_items(post, *, retail_only=False):
    """Сохраняет введённые строки при ошибке backend, без запросов на каждую строку."""
    try:
        lines = _parse_lines(post)
    except ValidationError:
        return []
    products = {}
    for kind, model in (("cd", CD), ("tech", Tech)):
        ids = [line["product_id"] for line in lines if line["product_type"] == kind and str(line["product_id"]).isdecimal()]
        products.update({(kind, str(product.pk)): product for product in model.objects.filter(pk__in=ids)})
    result = []
    for line in lines:
        kind = line["product_type"]
        if retail_only and kind not in {"cd", "tech"}:
            continue
        if kind in {"custom", "system"}:
            result.append({**line, "custom": True, "system_kind": line.get("system_kind", "") if kind == "system" else ""})
        elif kind == "consignment":
            result.append({**line, "consignment": True})
        else:
            product = products.get((kind, str(line["product_id"])))
            if product:
                price_fields = [("retail", "avito_price")]
                if not retail_only:
                    price_fields.extend([("wholesale", "wholesale_price"), ("yandex_market", "yandex_market_price")])
                result.append({**line, "label": product.name, "prices": {
                    key: str(getattr(product, field)) if getattr(product, field) is not None else None
                    for key, field in price_fields
                }})
    return result


@permission_required_any("sales.view_sales")
def sale_list(request):
    return _sale_list_page(request, 'incomplete', 'Незавершённые продажи')


def _sale_list_page(request, state, title):
    return render(request, 'sales/list.html', {
        'state': state, 'page_title': title, 'groups': list_groups(request, state),
        'payment_partners': payment_partner_choices() if state == 'incomplete' and request.user.has_perm('sales.mark_sale_paid') else [],
    })


@permission_required_all('sales.view_sales', 'sales.view_completed_sales')
def sale_completed_list(request):
    return _sale_list_page(request, 'completed', 'Завершённые продажи')


@permission_required_any('sales.view_sales')
def sale_cancelled_list(request):
    return _sale_list_page(request, 'cancelled', 'Отменённые продажи')


def _status_response(request, pk, success, message, status=200):
    sale = sales_queryset().filter(pk=pk).first()
    data = {'success': success, 'message': message}
    if sale:
        data.update(
            order_status=sale.order_status, payment_status=sale.payment_status,
            is_completed=sale.is_completed, is_cancelled=sale.is_cancelled,
            version=sale.updated_at.isoformat(),
            row_html=render_to_string('sales/_list_row.html', {
                'row': status_context(sale, request.user), 'state': 'incomplete',
            }, request=request),
        )
    return JsonResponse(data, status=status)


@require_POST
@permission_required_any('sales.view_sales')
def sale_inline_status(request, pk):
    field = request.POST.get('field')
    permission = {'order': 'sales.advance_order_status', 'payment': 'sales.mark_sale_paid'}.get(field)
    if not permission:
        return _status_response(request, pk, False, 'Неизвестный статус.', 400)
    if not (request.user.is_superuser or request.user.has_perm(permission)):
        return _status_response(request, pk, False, 'Недостаточно прав для изменения статуса.', 403)
    if request.POST.get('confirmed') != '1':
        return _status_response(request, pk, False, 'Подтвердите изменение статуса.', 400)
    try:
        with transaction.atomic():
            sale = Sale.objects.select_for_update().get(pk=pk)
            if sale.is_cancelled or sale.is_completed:
                return _status_response(request, pk, False, 'Продажа уже завершена или отменена.', 409)
            if request.POST.get('version') != sale.updated_at.isoformat():
                return _status_response(request, pk, False, 'Продажа изменена другим пользователем. Проверьте актуальные данные и повторите действие.', 409)
            if field == 'order':
                advance_order_status(actor=request.user, sale_id=pk, next_status=request.POST.get('value', ''))
            else:
                if request.POST.get('value') != Sale.PaymentStatus.PAID:
                    raise ValidationError('Этот переход статуса оплаты недопустим.')
                from consignment.report_views import needs_report_partner
                if needs_report_partner(sale, request.POST.get('cash_received_amount')):
                    from django.urls import reverse
                    request.session[f'report_payment_{pk}'] = {'received': request.POST.get('cash_received_amount')}
                    return JsonResponse({'success': False, 'partner_url': reverse('consignment:report_partner_payment', args=(pk,))})
                mark_sale_paid(actor=request.user, sale_id=pk, cash_received_amount=request.POST.get('cash_received_amount'),
                    settlement_confirmation=request.POST.get('settlement_confirmation', ''), note=request.POST.get('settlement_note'),
                    settlement_partner_id=request.POST.get('settlement_partner_id'))
    except Sale.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Продажа не найдена.'}, status=404)
    except ValidationError as exc:
        return _status_response(request, pk, False, ' '.join(exc.messages), 400)
    except OperationalError:
        return _status_response(request, pk, False, 'База занята другим изменением. Проверьте статус и повторите действие.', 409)
    return _status_response(request, pk, True, 'Статус сохранён.')


@permission_required_any("sales.create_sale")
def sale_create(request):
    retail_only = request.user.is_shop_worker
    trip_draft = request.GET.get('trip_draft') or request.POST.get('trip_draft')
    report_requested = request.GET.get('consignment_report') or request.POST.get('consignment_report')
    if retail_only and (trip_draft or report_requested):
        raise PermissionDenied("Работнику магазина доступны только новые розничные продажи.")
    if trip_draft:
        from orders.fulfillment_views import sale_create as trip_sale_create
        return trip_sale_create(request)
    from consignment.reports import DRAFT_KEY, create_report_sale
    report = request.session.get(DRAFT_KEY) if report_requested else None
    if request.method == 'POST' and request.POST.get('consignment_report') and not report:
        try:
            report_id = uuid.UUID(request.POST.get('creation_key', ''))
        except (ValueError, TypeError):
            report_id = None
        existing = Sale.objects.filter(consignment_report_id=report_id, created_by=request.user).first() if report_id else None
        if existing:
            complete_document_draft(request, 'sale', report_id)
            return _sale_destination(request, existing)
        messages.error(request, 'Черновик отчёта отсутствует. Загрузите отчёт площадки заново.')
        return redirect('consignment:list')
    draft = None if retail_only else request.session.get(WHOLESALE_DRAFT_SESSION_KEY)
    if report:
        draft = {**report, 'partner_name': report.get('partner_name', ''), 'lines': [
            {'consignment': True, 'product_type': 'consignment', 'product_kind': row['kind'],
             'stock_id': row['stock_id'], 'quantity': row['sold']} for row in report['rows'] if row['sold']]}
    initial = {}
    if draft:
        initial = {
            "warehouse": draft["warehouse_id"],
            "price_type": Sale.PriceType.WHOLESALE,
            "sale_type": Sale.SaleType.WHOLESALE,
            "payment_method": Sale.PaymentMethod.CASH_POSTPAY if report else Sale.PaymentMethod.CASH,
            'customer': str(draft.get('partner_id') or ('custom' if draft.get('partner_name') else '')),
            'custom_partner_name': draft.get('partner_name', ''),
        }
    form = SaleCreateForm(
        request.POST or None, initial=initial, imported_wholesale=bool(draft), imported_report=bool(report),
        retail_only=retail_only,
    )
    if request.method == "POST" and form.is_valid():
        try:
            creator = (lambda **kwargs: create_report_sale(draft=report, **kwargs)) if report else create_sale
            sale = creator(
                actor=request.user,
                warehouse_id=form.cleaned_data["warehouse"].pk,
                price_type=form.cleaned_data["price_type"],
                sale_type=form.cleaned_data["sale_type"],
                payment_method=form.cleaned_data["payment_method"],
                lines=_parse_lines(request.POST),
                cash_received_amount=form.cleaned_data["cash_received_amount"],
                note=form.cleaned_data["note"],
                creation_key=request.POST.get("creation_key") or None,
                partner_id=form.cleaned_data['partner_id'] if form.cleaned_data['sale_type'] == Sale.SaleType.WHOLESALE else None,
                partner_name=form.cleaned_data['partner_name'] if form.cleaned_data['sale_type'] == Sale.SaleType.WHOLESALE else '',
                settlement_confirmation=request.POST.get('settlement_confirmation', ''),
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        except OperationalError:
            form.add_error(None, 'База занята другим изменением. Проверьте продажи и повторите сохранение этой формы.')
        else:
            complete_document_draft(request, 'sale', sale.creation_key)
            request.session.pop(WHOLESALE_DRAFT_SESSION_KEY, None)
            if report: request.session.pop(DRAFT_KEY, None)
            messages.success(request, f"Продажа {sale.visible_id} создана.")
            return _sale_destination(request, sale)
    return render(request, "sales/create.html", {
        "creation_key": report['report_id'] if report else request.POST.get("creation_key") or str(uuid.uuid4()),
        "form": form,
        "partner_credit": partner_credit_preview(request.user),
        "can_view_sales": request.user.is_superuser or request.user.has_perm("sales.view_sales"),
        "can_import_wholesale": request.user.is_superuser or request.user.has_perm("sales.import_wholesale_price"),
        "initial_items": _posted_initial_items(request.POST, retail_only=retail_only) if request.method == "POST" else draft["lines"] if draft else [],
        "imported_wholesale": bool(draft),
        "document_draft_source": 'shop-worker' if retail_only else (
            'excel:' + str(draft.get('draft_id', 'legacy')) if draft else 'manual'
        ),
        "consignment_report": report,
        "consignment_options": [] if retail_only else _consignment_options(),
        "retail_only": retail_only,
    })


@permission_required_all("sales.create_sale", "sales.import_wholesale_price")
def sale_wholesale_import(request):
    form = WholesalePriceImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            if form.cleaned_data['file']:
                request.session.pop('wholesale_customer_pending', None)
                request.session.pop(WHOLESALE_DRAFT_SESSION_KEY, None)
                warehouse, lines, customer = import_wholesale_price_to_sale(form.cleaned_data["file"], with_customer=True)
                pending = {'warehouse_id': warehouse.pk, 'lines': lines}
            else:
                pending = request.session.get('wholesale_customer_pending')
                customer = None
                if not pending:
                    raise ValidationError('Загрузите заполненный оптовый прайс.')
            if customer is None:
                if not form.cleaned_data.get('customer'):
                    request.session['wholesale_customer_pending'] = pending
                    raise ValidationError('В прайсе не указан заказчик. Выберите заказчика ниже и продолжите без повторной загрузки файла.')
                customer = {'partner_id': form.cleaned_data['partner_id'], 'partner_name': form.cleaned_data['partner_name']}
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            request.session[WHOLESALE_DRAFT_SESSION_KEY] = {
                **pending, **customer, 'draft_id': str(uuid.uuid4()),
            }
            request.session.pop('wholesale_customer_pending', None)
            messages.success(request, "Оптовый прайс проверен. Проверьте обычную форму продажи.")
            return redirect("sales:create")
    return render(request, "sales/import_wholesale.html", {"form": form})


@permission_required_any("sales.view_sale_detail")
def sale_detail(request, pk):
    sale = get_object_or_404(
        with_market_controls(Sale.objects.select_related(
            "warehouse", "created_by", "paid_by", "consignment_platform", "partner"
        ).prefetch_related("cd_items__cd", "tech_items__tech", "custom_items", "consignment_items")),
        pk=pk,
    )
    if sale.sale_type == Sale.SaleType.DIGITAL:
        return redirect('digital_sales:order', pk=sale.digital_order.pk)
    legacy_consignment_mirror = sale.sale_type == Sale.SaleType.CONSIGNMENT and bool(sale.consignment_items.all())
    can_view_financials = request.user.is_superuser or request.user.has_perm("sales.view_sales_statistics")
    show_storage_locations = (
        not sale.is_cancelled and not sale.is_completed
        and sale.sale_type != Sale.SaleType.CONSIGNMENT
    )
    storage_locations = sale_storage_locations(sale)
    rows = [
        {"type": "CD", "name": item.product_name_snapshot, "sku": item.article_snapshot,
         "show_storage_location": show_storage_locations and not item.is_direct_delivery,
         "source_label": ("Из рейса" if item.is_direct_delivery else "Со склада") if sale.direct_delivery else "",
         **storage_locations.get(("cd", item.cd_id), {}),
         "quantity": item.quantity, "unit_price": item.unit_price, "unit_discount": item.unit_discount,
         "price_adjustment_display": item.price_adjustment_display,
         "effective_unit_price": item.effective_unit_price, "line_total": item.line_total,
         **_detail_financials(item)}
        for item in sale.cd_items.all() if not legacy_consignment_mirror
    ] + [
        {"type": "Tech", "name": item.product_name_snapshot, "sku": item.article_snapshot,
         "show_storage_location": show_storage_locations and not item.is_direct_delivery,
         "source_label": ("Из рейса" if item.is_direct_delivery else "Со склада") if sale.direct_delivery else "",
         **storage_locations.get(("tech", item.tech_id), {}),
         "quantity": item.quantity, "unit_price": item.unit_price, "unit_discount": item.unit_discount,
         "price_adjustment_display": item.price_adjustment_display,
         "effective_unit_price": item.effective_unit_price, "line_total": item.line_total,
         **_detail_financials(item)}
        for item in sale.tech_items.all() if not legacy_consignment_mirror
    ] + [
        {"type": item.product_name_snapshot if item.system_product_id else "Произвольная позиция", "name": item.product_name_snapshot,
         "sku": "—", "quantity": item.quantity, "unit_price": item.unit_price,
         "unit_discount": item.unit_discount, "price_adjustment_display": item.price_adjustment_display,
         "effective_unit_price": item.effective_unit_price,
         "line_total": item.line_total, "unit_cost": item.unit_cost_snapshot,
         **_detail_financials(item)}
        for item in sale.custom_items.all()
    ] + [
        {"type": f"Реализация · {item.platform_name_snapshot}", "name": item.product_name_snapshot,
         "sku": item.article_snapshot or "—", "quantity": item.quantity,
         "unit_price": item.unit_price, "unit_discount": 0, "price_adjustment_display": "—",
         "effective_unit_price": item.unit_price, "line_total": item.line_total,
         **_detail_financials(item, commission_applicable=False)}
        for item in sale.consignment_items.all()
    ]
    custom_items = [item for item in sale.custom_items.all() if not item.system_product_id]
    next_order = next_order_status(sale)
    labels = {
        Sale.OrderStatus.ASSEMBLED: "Отметить как собранный",
        Sale.OrderStatus.DELIVERED: "Отметить как доставленный",
    }
    next_status = (next_order, labels[next_order]) if next_order else None
    if sale.is_cancelled or hasattr(sale, "yandex_order") or not (request.user.is_superuser or request.user.has_perm("sales.advance_order_status")):
        next_status = None
    cash_transactions = []
    if request.user.is_superuser or request.user.has_perm("cash.view_cash_history"):
        cash_transactions = sale.cash_transactions.all()
    return render(request, "sales/detail.html", {
        "sale": sale, "rows": rows, "custom_items": custom_items, "next_status": next_status,
        'market': market_context(sale, request.user),
        "cash_transactions": cash_transactions,
        "can_cancel": not sale.is_cancelled and not hasattr(sale, "yandex_order") and (
            request.user.is_superuser or request.user.has_perm("sales.cancel_sale")
        ),
        "can_edit_note": request.user.is_superuser or request.user.has_perm("sales.change_sale"),
        'payment_partners': payment_partner_choices() if sale.can_select_payment_partner and request.user.has_perm('sales.mark_sale_paid') else [],
        "can_view_financials": can_view_financials,
        "avito_commission_total": sum(
            (row["avito_commission_amount"] for row in rows), 0
        ),
    })


@require_GET
@permission_required_any("sales.view_sale_detail")
def sale_invoice(request, pk):
    """Скачать накладную Excel по снимкам строк продажи в любом статусе."""
    sale = get_object_or_404(
        Sale.objects.select_related("warehouse", "created_by").prefetch_related(
            "cd_items", "tech_items", "custom_items", "consignment_items"
        ),
        pk=pk,
    )
    filename, content = sale_invoice_document(sale, sale_url=request.build_absolute_uri(
        reverse('sales:detail', args=[sale.pk])))
    response = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = content_disposition_header(True, filename)
    response["X-Content-Type-Options"] = "nosniff"
    return response


@permission_required_any("sales.edit_unpaid_postpay_sale")
def sale_edit(request, pk):
    from partners.customers import CustomerSelectionForm
    sale = get_object_or_404(
        Sale.objects.prefetch_related("cd_items", "tech_items", "custom_items", "consignment_items"), pk=pk,
    )
    if not sale.is_postpay_editable:
        messages.error(request, "Состав этой продажи изменять нельзя.")
        return _sale_destination(request, sale)
    initial_items = [
        {"item_id": item.pk, "line_note": item.note, "product_type": "cd", "product_id": item.cd_id, "quantity": item.quantity,
         "label": f"CD — {item.product_name_snapshot}", "unit_price": f"{item.unit_price:.2f}",
         "unit_discount": f"{item.unit_discount:.2f}",
         "avito_commission_enabled": item.avito_commission_enabled}
        for item in sale.cd_items.all()
    ] + [
        {"item_id": item.pk, "line_note": item.note, "product_type": "tech", "product_id": item.tech_id, "quantity": item.quantity,
         "label": f"Tech — {item.product_name_snapshot}", "unit_price": f"{item.unit_price:.2f}",
         "unit_discount": f"{item.unit_discount:.2f}",
         "avito_commission_enabled": item.avito_commission_enabled}
        for item in sale.tech_items.all()
    ] + [
        {"custom": True, "system_kind": item.system_product_id, "name": item.product_name_snapshot,
         "quantity": item.quantity, "unit_price": f"{item.unit_price:.2f}",
         "unit_cost": f"{item.unit_cost_snapshot:.2f}", "unit_discount": f"{item.unit_discount:.2f}",
         "avito_commission_enabled": item.avito_commission_enabled}
        for item in sale.custom_items.all()
    ] + [
        {"consignment": True, "product_kind": item.product_kind, "stock_id": item.source_stock_id,
         "partner_id": sale.partner_id if sale.partner_id and sale.partner.platform_id == item.platform_id else None,
         "quantity": item.quantity, "label": f"{item.platform_name_snapshot} — {item.product_name_snapshot}",
         "unit_price": f"{item.unit_price:.2f}"}
        for item in sale.consignment_items.all()
    ]
    customer_form = CustomerSelectionForm(request.POST or None, allow_archived_initial=True, initial={
        'customer': str(sale.partner_id) if sale.partner_id else 'custom' if sale.partner_name_snapshot else '',
        'custom_partner_name': sale.partner_name_snapshot if not sale.partner_id else ''})
    if request.method == "POST" and customer_form.is_valid():
        try:
            edit_postpay_sale_items(
                actor=request.user, sale_id=sale.pk, lines=_parse_lines(request.POST),
                note=request.POST.get("note"),
                partner_id=customer_form.cleaned_data['partner_id'],
                partner_name=customer_form.cleaned_data['partner_name'] if sale.sale_type == Sale.SaleType.WHOLESALE else None,
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "Состав продажи обновлён.")
            return _sale_destination(request, sale)
    return render(request, "sales/edit.html", {
        "sale": sale, "initial_items": initial_items, "consignment_options": _consignment_options(),
        'customer_form': customer_form,
    })


@require_POST
@permission_required_any("sales.advance_order_status")
def sale_advance(request, pk):
    try:
        advance_order_status(actor=request.user, sale_id=pk, next_status=request.POST.get("next_status", ""))
    except (ValidationError, Sale.DoesNotExist) as exc:
        messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else "Продажа не найдена.")
    else:
        messages.success(request, "Статус заказа изменён.")
    sale = Sale.objects.filter(pk=pk).first()
    return _sale_destination(request, sale) if sale else redirect("core:home")


@require_POST
@permission_required_any("sales.mark_sale_paid")
def sale_payment_method(request, pk):
    try:
        set_sale_payment_method(actor=request.user, sale_id=pk, payment_method=request.POST.get("payment_method"))
    except (ValidationError, Sale.DoesNotExist) as exc:
        messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else "Продажа не найдена.")
    else:
        messages.success(request, "Способ оплаты выбран. Оплату подтвердите после получения денег.")
    sale = Sale.objects.filter(pk=pk).first()
    return _sale_destination(request, sale) if sale else redirect("core:home")


@require_POST
@permission_required_any("sales.mark_sale_paid")
def sale_mark_paid(request, pk):
    from consignment.report_views import needs_report_partner
    sale = get_object_or_404(Sale, pk=pk)
    if needs_report_partner(sale, request.POST.get('cash_received_amount')):
        request.session[f'report_payment_{pk}'] = {'received': request.POST.get('cash_received_amount')}
        return redirect('consignment:report_partner_payment', pk=pk)
    try:
        mark_sale_paid(
            actor=request.user, sale_id=pk,
            cash_received_amount=request.POST.get("cash_received_amount"),
            settlement_confirmation=request.POST.get('settlement_confirmation', ''),
            note=request.POST.get('settlement_note'),
            settlement_partner_id=request.POST.get('settlement_partner_id'),
            payment_method=request.POST.get('payment_method'),
        )
    except (ValidationError, Sale.DoesNotExist) as exc:
        messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else "Продажа не найдена.")
    except OperationalError:
        messages.error(request, 'База занята другим изменением. Проверьте оплату и повторите действие.')
    else:
        messages.success(request, "Оплата подтверждена.")
    sale = Sale.objects.filter(pk=pk).first()
    return _sale_destination(request, sale) if sale else redirect("core:home")


@require_POST
@permission_required_any("sales.change_sale")
def sale_note_update(request, pk):
    try:
        sale = update_sale_note(actor=request.user, sale_id=pk, note=request.POST.get("note"))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return _sale_destination(request, Sale.objects.get(pk=pk))
    except Sale.DoesNotExist:
        messages.error(request, "Продажа не найдена.")
        return redirect("sales:list")
    messages.success(request, "Примечание сохранено.")
    return _sale_destination(request, sale)


@require_POST
@permission_required_any("sales.cancel_sale")
def sale_cancel(request, pk):
    try:
        result = cancel_sale(
            actor=request.user, sale_id=pk, comment=request.POST.get("cancellation_comment"),
        )
    except (ValidationError, Sale.DoesNotExist) as exc:
        messages.error(
            request,
            " ".join(exc.messages) if isinstance(exc, ValidationError) else "Продажа не найдена.",
        )
    else:
        if result.cancelled:
            messages.success(request, f"Продажа {result.sale.visible_id} отменена.")
        else:
            messages.info(request, "Продажа уже была отменена ранее.")
    sale = Sale.objects.filter(pk=pk).first()
    return _sale_destination(request, sale) if sale else redirect("core:home")
