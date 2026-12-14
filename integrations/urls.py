"""Именованные HTTP-маршруты приложения Avito, ReefAPI и Google Sheets.

Внешние вызовы могут менять реальные данные; тесты подменяют API, обмен выполняет worker."""
from django.urls import path

from . import views
from . import worker_views
from core.update_views import updates

app_name = "integrations"

urlpatterns = [
    path('updates/', updates, name='updates'),
    path('workers/', worker_views.workers, name='workers'),
    path('workers/status/', worker_views.worker_status, name='worker_status'),
    path('workers/restore/', worker_views.worker_start, name='worker_restore'),
    path('workers/<str:service>/start/', worker_views.worker_start, name='worker_start'),
    path('workers/commands/<uuid:pk>/', worker_views.worker_command, name='worker_command'),
    path("", views.api_keys, name="api_keys"),
    path("reef/key/", views.reef_key_save, name="reef_key_save"),
    path("reef/check/", views.reef_connection_check, name="reef_check"),
    path("credentials/save/", views.credentials_save, name="credentials_save"),
    path("credentials/check/", views.credentials_check, name="credentials_check"),
    path("google-sheets/settings/", views.google_sheets_settings_save, name="google_sheets_settings"),
    path("google-sheets/sync/", views.google_sheets_sync, name="google_sheets_sync"),
    path("avito/", views.avito_dashboard, name="avito"),
    path("avito/actions/refresh/", views.required_actions_refresh, name="required_actions_refresh"),
    path("avito/actions/count/", views.required_actions_count, name="required_actions_count"),
    path("avito/actions/<int:pk>/status/", views.required_actions_status, name="required_actions_status"),
    path("avito/sync/", views.manual_sync, name="manual_sync"),
    path("avito/sync/<int:pk>/status/", views.manual_sync_status, name="manual_sync_status"),
    path("avito/connections/", views.connections, name="connections"),
    path("avito/connections/refresh/", views.listings_refresh, name="listings_refresh"),
    path("avito/listings/<int:pk>/bind/", views.listing_bind, name="bind"),
    path("avito/connections/<int:pk>/rebind/", views.listing_rebind, name="rebind"),
    path("avito/connections/<int:pk>/unbind/", views.listing_unbind, name="unbind"),
    path("avito/products/<str:product_kind>/<int:pk>/", views.product_profile_save, name="product_save"),
    path("avito/products/<str:product_kind>/<int:pk>/photos/", views.product_photo_add, name="photo_add"),
    path("avito/products/<str:product_kind>/<int:pk>/photos/<int:photo_id>/", views.product_photo_image, name="photo_image"),
    path("avito/products/<str:product_kind>/<int:pk>/photos/<int:photo_id>/delete/", views.product_photo_delete, name="photo_delete"),
    path("avito/products/<str:product_kind>/<int:pk>/photos/<int:photo_id>/move/", views.product_photo_move, name="photo_move"),
]
