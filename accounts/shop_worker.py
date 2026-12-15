"""Маршруты CRM, доступные работнику магазина."""

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.views.static import serve


READ_METHODS = frozenset({"GET", "HEAD"})
SHOP_WORKER_ROUTES = {
    "root": READ_METHODS,
    "core:home": READ_METHODS,
    "accounts:login": READ_METHODS | {"POST"},
    "accounts:logout": {"POST"},
    "accounts:password_change": READ_METHODS | {"POST"},
    "sales:create": READ_METHODS | {"POST"},
    "supplies:autocomplete": READ_METHODS,
    "catalog:warehouse": READ_METHODS,
    "catalog:barcode_lookup": READ_METHODS,
    "nomenclature:cd_detail": READ_METHODS,
    "nomenclature:tech_detail": READ_METHODS,
    "nomenclature:product_title_image": READ_METHODS,
    "warehouse:global_stock": READ_METHODS,
    "warehouse:detail": READ_METHODS,
    "warehouse:storage_location_autocomplete": READ_METHODS,
}


class ShopWorkerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.user.is_authenticated or not request.user.is_shop_worker:
            return None
        if request.method in SHOP_WORKER_ROUTES.get(request.resolver_match.view_name, ()):
            return None
        # При локальном запуске Django сам отдаёт статические файлы.
        if view_func is serve and view_kwargs.get("document_root") == settings.STATIC_ROOT:
            return None
        raise PermissionDenied("У вас нет доступа к этому разделу.")
