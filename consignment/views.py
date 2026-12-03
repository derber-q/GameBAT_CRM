"""HTTP-обработчики: доступ, формы, вызов сервисов и ответ пользователю реализации.

Операции адресуют конкретную партию stock_id; разные условия партий не объединяются."""
from types import SimpleNamespace
from urllib.parse import urlsplit

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError
from django.http import Http404, HttpResponse, JsonResponse
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST, require_GET
from django.views.decorators.cache import never_cache
from django.utils import timezone
from django.utils.http import content_disposition_header, url_has_allowed_host_and_scheme

from catalog.models import CD, Tech
from catalog.product_ordering import wholesale_product_order_key, tech_price_order
from catalog.product_filters import product_filter_context, filter_product_querysets
from core.decorators import permission_required_any
from partners.models import SalesPlatform
from .forms import TransferForm
from .excel import generate_consignment_xlsx
from warehouse.models import Warehouse
from sales.models import Sale
from .row_actions import action_token, perform_row_action, stock_queryset, update_group_reward
from .grouping import grouped_stocks, matching_stocks
from .models import CDConsignmentStock, ConsignmentMovement, TechConsignmentStock
from .services import (
    transfer_many_to_consignment,
    update_consignment_reward,
)


def _can_record_sale(user):
    return user.is_superuser or user.has_perm("sales.create_sale")


def _stock_row(stock, product_kind, user, *, stocks=None):
    product = stock.cd if product_kind == "cd" else stock.tech
    stocks = stocks if stocks is not None else [stock]
    quantity = sum(row.quantity for row in stocks)
    return {
        "product_kind": product_kind,
        "stock_id": stock.pk,
        "name": product.name,
        "sku": product.sku,
        "warehouse": stock.warehouse,
        "cost": stock.unit_cost,
        "quantity": quantity,
        "receivable": stock.receivable_per_unit,
        "potential": quantity * stock.receivable_per_unit,
        "token": action_token(stock, product_kind, user, stocks=stocks),
        "platform_name": stock.platform.name,
    }


def _group_stocks(stocks, *, product_kind, user):
    """Объединённые строки в порядке оптового прайса; сами партии остаются в БД."""
    def ordering(stock):
        product = stock.cd if product_kind == 'cd' else stock.tech
        return wholesale_product_order_key(product, kind=product_kind), stock.receivable_per_unit, stock.pk

    groups, previous = [], None
    for lots in sorted(grouped_stocks(stocks, product_kind), key=lambda rows: ordering(rows[0])):
        stock = lots[0]
        product = stock.cd if product_kind == "cd" else stock.tech
        if product_kind == 'cd':
            group, identity = product.platform, product.platform_id
        else:
            title = tech_price_order(product, for_excel=True)[1].removeprefix('Tech · ')
            identity = title
            group = SimpleNamespace(pk=f'price-{len(groups)}', name=title)
        if not groups or identity != previous:
            groups.append((group, []))
            previous = identity
        groups[-1][1].append(_stock_row(stock, product_kind, user, stocks=lots))
    return groups


def _platform_presentations(user, platform_queryset, filters):
    platforms = list(platform_queryset)
    platform_ids = [platform.pk for platform in platforms]
    cd_by_platform = {platform_id: [] for platform_id in platform_ids}
    tech_by_platform = {platform_id: [] for platform_id in platform_ids}
    cds, techs = filter_product_querysets(
        CD.objects.filter(consignment_stocks__platform_id__in=platform_ids, consignment_stocks__quantity__gt=0).distinct(),
        Tech.objects.filter(consignment_stocks__platform_id__in=platform_ids, consignment_stocks__quantity__gt=0).distinct(),
        filters,
    )
    if platform_ids and (user.is_superuser or user.has_perm("consignment.view_cdconsignmentstock")):
        for stock in CDConsignmentStock.objects.filter(
            platform_id__in=platform_ids, quantity__gt=0, cd_id__in=cds.values('pk'),
        ).select_related("cd__platform", "warehouse", "platform"):
            cd_by_platform[stock.platform_id].append(stock)
    if platform_ids and (user.is_superuser or user.has_perm("consignment.view_techconsignmentstock")):
        for stock in TechConsignmentStock.objects.filter(
            platform_id__in=platform_ids, quantity__gt=0, tech_id__in=techs.values('pk'),
        ).select_related("tech__product_type", "tech__brand", "warehouse", "platform"):
            tech_by_platform[stock.platform_id].append(stock)
    result = []
    for platform in platforms:
        cd_groups = _group_stocks(cd_by_platform[platform.pk], product_kind="cd", user=user)
        tech_groups = _group_stocks(tech_by_platform[platform.pk], product_kind="tech", user=user)
        result.append({
            "platform": platform,
            "cd_groups": cd_groups,
            "tech_groups": tech_groups,
            "count": sum(len(rows) for _, rows in cd_groups + tech_groups),
        })
    return result


def _consignment_context(request, platform_queryset, *, selected_platform=None):
    filters, filter_context = product_filter_context(request.GET)
    presentations = _platform_presentations(request.user, platform_queryset, filters)
    return {
        **filter_context,
        "platforms": presentations,
        "has_results": any(item['count'] for item in presentations),
        "selected_platform": selected_platform,
        "can_record_sale": _can_record_sale(request.user),
        "can_return": request.user.is_superuser or request.user.has_perm('consignment.return_stock'),
        "return_warehouses": Warehouse.objects.all(),
        "payment_methods": [(Sale.PaymentMethod.CASH, Sale.PaymentMethod.CASH.label),
                            (Sale.PaymentMethod.BANK_ACCOUNT, Sale.PaymentMethod.BANK_ACCOUNT.label)],
        "can_change_reward": request.user.is_superuser or request.user.has_perm(
            "consignment.change_consignment_reward"
        ),
    }


def _parse_transfer_lines(post):
    product_types = post.getlist("product_type")
    product_ids = post.getlist("product_id")
    quantities = post.getlist("quantity")
    amounts = post.getlist("receivable_per_unit")
    if not all(len(values) == len(product_types) for values in (product_ids, quantities, amounts)):
        raise ValidationError("Заполните все поля товарных позиций.")
    return [
        {
            "product_type": product_types[index],
            "product_id": product_ids[index],
            "quantity": quantities[index],
            "receivable_per_unit": amounts[index],
        }
        for index in range(len(product_types))
    ]


def _submitted_transfer_lines(post):
    product_types = post.getlist("product_type")
    product_ids = post.getlist("product_id")
    labels = post.getlist("product_search")
    quantities = post.getlist("quantity")
    amounts = post.getlist("receivable_per_unit")
    rows = []
    for index, product_type in enumerate(product_types):
        def value(values):
            return values[index] if index < len(values) else ""

        product_id = value(product_ids)
        label = value(labels)
        product = None
        if product_id:
            model = CD if product_type == "cd" else Tech if product_type == "tech" else None
            try:
                product = model.objects.active().select_related(
                    "platform" if product_type == "cd" else "product_type"
                ).get(pk=product_id) if model else None
            except (CD.DoesNotExist, Tech.DoesNotExist, ValueError):
                product = None
            if product and not label:
                group = product.platform.name if product_type == "cd" else product.product_type.name
                label = f"{'CD' if product_type == 'cd' else 'Tech'} — {product.name} — {group}"
        rows.append({
            "product_type": product_type,
            "product_id": product_id,
            "label": label,
            "quantity": value(quantities),
            "receivable_per_unit": value(amounts),
            "cost": f"{product.cost:.2f}" if product else "",
            "wholesale_price": f"{product.wholesale_price:.2f}" if product and product.wholesale_price is not None else None,
        })
    return rows


@permission_required_any("consignment.view_cdconsignmentstock", "consignment.view_techconsignmentstock")
def consignment_list(request):
    return render(
        request, "consignment/list.html",
        _consignment_context(request, SalesPlatform.objects.all()),
    )


@permission_required_any("consignment.view_cdconsignmentstock", "consignment.view_techconsignmentstock")
def consignment_platform(request, pk):
    platform = get_object_or_404(SalesPlatform, pk=pk)
    return render(
        request, "consignment/list.html",
        _consignment_context(
            request, SalesPlatform.objects.filter(pk=platform.pk), selected_platform=platform,
        ),
    )


@never_cache
@require_GET
@permission_required_any("consignment.view_cdconsignmentstock", "consignment.view_techconsignmentstock")
def platform_export(request, pk):
    platform = get_object_or_404(SalesPlatform, pk=pk)
    response = HttpResponse(
        generate_consignment_xlsx(platform=platform, user=request.user),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    filename = f"realization_{platform.pk}_{timezone.localdate():%Y-%m-%d}.xlsx"
    response["Content-Disposition"] = content_disposition_header(True, filename)
    return response


@require_POST
@permission_required_any("consignment.change_consignment_reward")
def reward_update(request, product_kind, pk):
    if product_kind not in ('cd', 'tech'):
        raise Http404
    stock = get_object_or_404(stock_queryset(product_kind), pk=pk)
    ajax = 'application/json' in request.headers.get('Accept', '')
    try:
        if request.POST.get('token'):
            update_group_reward(actor=request.user, kind=product_kind, stock_id=pk,
                                token=request.POST['token'], value=request.POST.get('receivable_per_unit'))
        else:
            # Совместимость с прежними одиночными формами и интеграциями.
            update_consignment_reward(actor=request.user, product_type=product_kind,
                                      stock_id=pk, value=request.POST.get('receivable_per_unit'))
    except ValidationError as exc:
        if ajax:
            return JsonResponse({'success':False, 'message':' '.join(exc.messages)}, status=400)
        messages.error(request, " ".join(exc.messages))
    except OperationalError:
        if ajax:
            return JsonResponse({'success': False, 'message': 'База занята. Повторите сохранение вознаграждения.'}, status=503)
        messages.error(request, 'База занята. Повторите сохранение вознаграждения.')
    except IntegrityError:
        if ajax:
            return _row_response(request, product_kind, pk, False, 'Операция уже выполнена. Показан актуальный остаток.', 409)
        messages.error(request, 'Операция уже выполнена. Обновите список.')
    else:
        if ajax:
            return _row_response(request, product_kind, pk, True, 'Вознаграждение сохранено.')
        messages.success(request, "Вознаграждение сохранено.")
    return_to = request.POST.get('return_to', '')
    if return_to.startswith('/crm/consignment/') and url_has_allowed_host_and_scheme(
        return_to, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(return_to)
    return redirect('consignment:platform', pk=stock.platform_id)


@permission_required_any("consignment.transfer_stock")
def transfer(request):
    form = TransferForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            movement = transfer_many_to_consignment(
                actor=request.user,
                warehouse_id=form.cleaned_data["warehouse"].pk,
                platform_id=form.cleaned_data["platform"].pk,
                lines=_parse_transfer_lines(request.POST),
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(
                request,
                f"Передача №{movement.number} создана: {movement.position_count} поз., {movement.total_units} шт.",
            )
            return redirect("consignment:movement_detail", pk=movement.pk)
    return render(request, "consignment/transfer.html", {
        "form": form,
        "initial_lines": _submitted_transfer_lines(request.POST) if request.method == "POST" else [],
    })


@require_GET
@permission_required_any("consignment.return_stock")
def return_stock(request):
    return redirect('consignment:list')


@require_GET
@permission_required_any("sales.create_sale")
def consignment_sale(request, product_kind, pk):
    if product_kind not in ('cd', 'tech'):
        raise Http404
    stock = get_object_or_404(stock_queryset(product_kind), pk=pk)
    return redirect('consignment:platform', pk=stock.platform_id)


def _row_response(request, kind, pk, success, message, status=200):
    stock = stock_queryset(kind).filter(pk=pk).first()
    product = (stock.cd if kind == 'cd' else stock.tech) if stock else None
    stocks = list(matching_stocks(stock, kind)) if stock and not product.is_archived else []
    visible = bool(stocks)
    context = {
        'reward_return_to': request.POST.get('return_to', '').split('#', 1)[0],
        'row': _stock_row(stocks[0], kind, request.user, stocks=stocks) if visible else None,
        'can_record_sale': _can_record_sale(request.user),
        'can_return': request.user.is_superuser or request.user.has_perm('consignment.return_stock'),
        'can_change_reward': request.user.is_superuser or request.user.has_perm('consignment.change_consignment_reward'),
    }
    response = {
        'success': success, 'message': message, 'quantity': sum(row.quantity for row in stocks),
        'row_html': render_to_string('consignment/_stock_row.html', context, request=request) if visible else '',
    }
    if stock:
        # Смена цены может объединить две ранее разные группы. Обновляем панель
        # целиком через AJAX, сохраняя фильтры, положение прокрутки и сворачивание.
        filters, filter_context = product_filter_context(QueryDict(urlsplit(request.POST.get('return_to', '')).query))
        presentation = _platform_presentations(request.user, SalesPlatform.objects.filter(pk=stock.platform_id), filters)[0]
        response['platform_html'] = render_to_string('consignment/_platform_panel.html', {
            **context, **filter_context, 'presentation': presentation,
        }, request=request)
    return JsonResponse(response, status=status)


@require_POST
@permission_required_any('consignment.view_cdconsignmentstock', 'consignment.view_techconsignmentstock')
def row_action(request, product_kind, pk):
    action = request.POST.get('action')
    permission = {'return': 'consignment.return_stock', 'sold': 'sales.create_sale'}.get(action)
    if product_kind not in ('cd', 'tech') or not permission:
        return JsonResponse({'success': False, 'message': 'Неизвестная операция.'}, status=400)
    if not request.user.is_superuser and not (
        request.user.has_perm(permission) and request.user.has_perm(f'consignment.view_{product_kind}consignmentstock')
    ):
        return JsonResponse({'success': False, 'message': 'Недостаточно прав для операции.'}, status=403)
    if request.POST.get('confirmed') != '1':
        return _row_response(request, product_kind, pk, False, 'Подтвердите операцию.', 400)
    try:
        perform_row_action(
            actor=request.user, kind=product_kind, stock_id=pk,
            token=request.POST.get('token', ''), action=action, quantity=request.POST.get('quantity'),
            warehouse_id=request.POST.get('warehouse'), payment_method=request.POST.get('payment_method'),
        )
    except ValidationError as exc:
        return _row_response(request, product_kind, pk, False, ' '.join(exc.messages), 400)
    except IntegrityError:
        return _row_response(request, product_kind, pk, False, 'Операция уже выполнена либо данные изменились. Показан актуальный остаток.', 409)
    except OperationalError:
        return _row_response(request, product_kind, pk, False, 'База занята другой операцией. Проверьте остаток и повторите действие.', 409)
    message = 'Товар возвращён на выбранный склад.' if action == 'return' else 'Реализация подтверждена.'
    return _row_response(request, product_kind, pk, True, message)


@permission_required_any(
    "catalog.view_nomenclature",
    "consignment.view_cdconsignmentstock",
    "consignment.view_techconsignmentstock",
)
def movement_detail(request, pk):
    movement = get_object_or_404(
        ConsignmentMovement.objects.select_related(
            "created_by", "warehouse", "platform"
        ).prefetch_related("items__cd", "items__tech"),
        pk=pk,
    )
    return render(request, "consignment/movement_detail.html", {"movement": movement})
