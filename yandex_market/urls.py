"""Именованные HTTP-маршруты приложения Яндекс Маркета FBS.

Удалённое состояние, локальная продажа и подтверждение сотрудника — разные уровни."""
from django.urls import path
from . import views, webhooks, pricing_views, draft_views, disk_views

app_name = "yandex_market"
urlpatterns = [
    path("disk-preview/<str:token>/", draft_views.disk_preview, name="disk_preview"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/save/", draft_views.save, name="draft_save"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/category/", draft_views.category, name="draft_category"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/categories/", draft_views.categories, name="draft_categories"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/images/", draft_views.images, name="draft_images"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/disk/", draft_views.disk_images, name="draft_disk_images"),
    path("drafts/images/<int:image_id>/", draft_views.image, name="draft_image"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/export/", draft_views.export, name="draft_export"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/import/", draft_views.upload, name="draft_upload"),
    path("drafts/imports/<uuid:import_id>/", draft_views.review, name="draft_import"),
    path("drafts/imports/<uuid:import_id>/images/<int:index>/", draft_views.review_image, name="draft_import_image"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/check/", draft_views.check, name="draft_check"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/publish/", draft_views.publish, name="draft_publish"),
    path("drafts/<str:kind>/<int:pk>/<int:integration_id>/status/", draft_views.status, name="draft_status"),
    path("", views.dashboard, name="dashboard"),
    path("settings/new/", views.settings_view, name="settings_new"),
    path("settings/<int:pk>/", views.settings_view, name="settings"),
    path("settings/<int:pk>/pricing/", pricing_views.settings_view, name="pricing_settings"),
    path("settings/<int:pk>/disk/", disk_views.settings_view, name="disk_settings"),
    path("settings/<int:pk>/check/", views.check, name="check"),
    path("sync/<int:pk>/", views.synchronize, name="sync"),
    path("offers/<int:pk>/bind/", views.bind, name="bind"),
    path("offers/new/", views.new_offer, name="new_offer"),
    path("products/<int:pk>/", views.connection_detail, name="connection"),
    path("products/<int:pk>/categories/", views.categories, name="categories"),
    path("products/<int:pk>/action/", views.content_action, name="content_action"),
    path("products/<int:pk>/unlink/", views.unlink, name="unlink"),
    path("orders/<int:pk>/", views.order_detail, name="order"),
    path("orders/<int:pk>/action/", views.order_action, name="order_action"),
    path("returns/<int:pk>/accept/", views.return_accept, name="return_accept"),
    path("labels/request/", views.label_request, name="label_request"),
    path("labels/<int:pk>/", views.label_detail, name="label"),
    path("labels/<int:pk>/file/", views.label_file, name="label_file"),
    path("jobs/<int:pk>/retry/", views.retry, name="retry"),
    path("media/<uuid:public_id>/", views.public_media, name="media"),
    path("notifications/", webhooks.notification, name="notifications"),
]
