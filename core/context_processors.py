"""Контекст общей шапки: доступные пункты, склады и локальные счётчики; видимость не заменяет backend-защиту."""
from django.db.utils import OperationalError, ProgrammingError

from warehouse.models import Warehouse
from partners.models import SalesPlatform


def crm_header(request):
    """Единый контекст шапки без каких-либо внешних сетевых запросов."""
    warehouses = []
    sales_platforms = []
    try:
        warehouses = list(Warehouse.objects.values("id", "name"))
        sales_platforms = list(SalesPlatform.objects.values("id", "name"))
    except (OperationalError, ProgrammingError):
        # До применения первой миграции таблицы ещё может не быть.
        pass
    user = request.user
    authenticated = user.is_authenticated and user.is_active
    market_notifications = authenticated and user.has_perm('sales.view_sales')
    wholesale_notifications = authenticated and (
        market_notifications or user.has_perm('wholesale_bot.manage_wholesale_customers')
    )
    market_pending_count = 0
    wholesale_pending_count = 0
    if market_notifications:
        try:
            from sales.models import MarketOrderAttention
            market_pending_count = MarketOrderAttention.objects.filter(acknowledged_at__isnull=True).count()
        except (OperationalError, ProgrammingError):
            pass
    if wholesale_notifications:
        try:
            from wholesale_bot.notification_views import attention_count
            wholesale_pending_count = attention_count(user)
        except (OperationalError, ProgrammingError):
            pass
    avito_notifications = authenticated and user.has_perm('integrations.view_avito_integration')
    avito_action_counts = {'count': None, 'publish': None, 'unpublish': None}
    if avito_notifications:
        try:
            from integrations.required_actions import get_avito_required_action_counts
            avito_action_counts = getattr(request, '_avito_action_counts', None) or get_avito_required_action_counts()
        except (OperationalError, ProgrammingError):
            pass
    warehouse_global_access = authenticated and (
        user.is_superuser
        or user.has_perm("warehouse.view_global_stock")
        or user.has_perm("catalog.view_cd")
        or user.has_perm("catalog.view_tech")
    )
    warehouse_details_access = authenticated and (
        user.is_superuser
        or user.has_perm("warehouse.view_warehouse_stock")
        or user.has_perm("catalog.view_cd")
        or user.has_perm("catalog.view_tech")
    )
    transfers_access = authenticated and (
        user.is_superuser or user.has_perm("warehouse.view_transfers")
    )
    supplies_access = authenticated and (user.is_superuser or user.has_perm("supplies.view_supply"))
    cash_access = authenticated and (
        user.is_superuser
        or user.has_perm("cash.view_cash_register")
        or user.has_perm("cash.view_cash_history")
        or user.has_perm("cash.view_safe")
    )
    digital_prices_access = False
    if authenticated and (user.has_perm('digital_prices.view_catalog') or user.has_perm('digital_prices.download_prices')):
        from digital_prices.services import ready
        digital_prices_access = ready()
    return {
        "nav_warehouses": warehouses,
        "single_warehouse_id": warehouses[0]["id"] if len(warehouses) == 1 else None,
        "nav_sales_platforms": sales_platforms,
        'market_pending_count': market_pending_count,
        'wholesale_pending_count': wholesale_pending_count,
        'avito_action_counts': avito_action_counts,
        "nav": {
            'digital_prices': digital_prices_access,
            'digital_sales': authenticated and user.has_perm('digital_sales.view_digital_sales'),
            'worker_monitoring': authenticated and not user.is_shop_worker,
            'market_notifications': market_notifications,
            'wholesale_notifications': wholesale_notifications,
            'avito_notifications': avito_notifications,
            "warehouse": warehouse_global_access or warehouse_details_access or transfers_access or supplies_access,
            "warehouse_global": warehouse_global_access,
            "warehouse_details": warehouse_details_access,
            "transfers": transfers_access,
            "cash": cash_access,
            "creditors": authenticated and (
                user.is_superuser or user.has_perm("creditors.view_creditors")
            ),
            'partners': authenticated and user.has_perm('partners.view_partner'),
            "nomenclature": authenticated and (
                user.is_superuser or user.has_perm("catalog.view_nomenclature")
            ),
            "supplies": supplies_access,
            "consignment": authenticated and (user.is_superuser or user.has_perm("consignment.view_cdconsignmentstock") or user.has_perm("consignment.view_techconsignmentstock")),
            "suppliers": authenticated and (user.is_superuser or user.has_perm("partners.view_supplier")),
            "pricing": authenticated and (user.is_superuser or user.has_perm("pricing.view_pricing")),
            "price": authenticated and (user.is_superuser or user.has_perm("price.view_price_page")),
            "sales": authenticated and (
                user.is_superuser
                or user.has_perm("sales.view_sales")
                or user.has_perm("sales.create_sale")
                or cash_access
            ),
            "statistics": authenticated and (user.is_superuser or user.has_perm("sales.view_sales_statistics")),
            "orders": authenticated and (user.is_superuser or user.has_perm("orders.view_orders")),
            "integrations": authenticated and not user.is_shop_worker,
            "updates": authenticated and user.is_superuser,
            "integration_keys": authenticated and (
                user.is_superuser or user.has_perm("integrations.view_integrations")
            ),
            "integration_avito": authenticated and (
                user.is_superuser or user.has_perm("integrations.view_avito_integration")
            ),
            "integration_yandex": authenticated and user.has_perm("yandex_market.view_integration"),
            "integration_storefront": authenticated and (user.is_superuser or user.has_perm("resource_storefront.manage_storefront")),
            "users": authenticated and user.is_superuser,
            "stuf": authenticated and user.is_superuser,
            "admin": authenticated and (user.is_superuser or user.has_perm("core.access_admin_panel")),
        },
    }
