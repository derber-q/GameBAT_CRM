# Маршруты, обработчики и HTTP-проверки

<!-- Сгенерировано scripts/build_technical_reference.py; не редактировать вручную. -->

Справочник исходников и метаданных схемы, без рабочих записей/ключей. Перегенерация: `.venv/Scripts/python.exe scripts/build_technical_reference.py`.

Записей URL: **376**.

Admin свёрнут в один вход. URL включает HTML, JSON, команды и файлы; не каждый маршрут является страницей. Проверки внутри сервиса/формы дополняют показанные декораторы.

## `/crm/price/telegram/pending-orders/`

Имя: `wholesale_bot:pending_orders`.

Обработчик: `wholesale_bot.notification_views.pending`.

Исходник: `wholesale_bot/notification_views.py:60`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('sales.view_sales', 'wholesale_bot.manage_wholesale_customers')`.

Прямые шаблоны: `wholesale_bot/pending_orders.html`.

## `/crm/price/telegram/notifications/`

Имя: `wholesale_bot:notification_status`.

Обработчик: `wholesale_bot.notification_views.status`.

Исходник: `wholesale_bot/notification_views.py:67`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('sales.view_sales', 'wholesale_bot.manage_wholesale_customers')`.

## `/crm/price/telegram/notifications/<int:attention_id>/acknowledge/`

Имя: `wholesale_bot:acknowledge`.

Обработчик: `wholesale_bot.notification_views.acknowledge`.

Исходник: `wholesale_bot/notification_views.py:77`.

Декораторы: `require_POST`; `never_cache`; `permission_required_all('sales.view_sales', 'sales.advance_order_status')`.

## `/crm/price/telegram/service-state/`

Имя: `wholesale_bot:service_state`.

Обработчик: `wholesale_bot.views.service_state`.

Исходник: `wholesale_bot/views.py:16`.

Декораторы: `require_POST`; `permission_required_any('wholesale_bot.configure_wholesale_bot')`.

## `/crm/price/telegram/`

Имя: `wholesale_bot:dashboard`.

Обработчик: `wholesale_bot.views.dashboard`.

Исходник: `wholesale_bot/views.py:31`.

Декораторы: `require_GET`; `permission_required_any('wholesale_bot.manage_wholesale_customers')`.

Прямые шаблоны: `wholesale_bot/dashboard.html`.

## `/crm/price/telegram/configuration/`

Имя: `wholesale_bot:configuration`.

Обработчик: `wholesale_bot.views.configuration`.

Исходник: `wholesale_bot/views.py:67`.

Декораторы: `permission_required_any('wholesale_bot.configure_wholesale_bot')`.

Прямые шаблоны: `wholesale_bot/configuration.html`.

## `/crm/price/telegram/customers/<int:pk>/`

Имя: `wholesale_bot:customer_action`.

Обработчик: `wholesale_bot.views.customer_action`.

Исходник: `wholesale_bot/views.py:55`.

Декораторы: `require_POST`; `permission_required_any('wholesale_bot.manage_wholesale_customers')`.

## `/crm/price/telegram/retry/<str:kind>/<int:pk>/`

Имя: `wholesale_bot:retry`.

Обработчик: `wholesale_bot.views.retry`.

Исходник: `wholesale_bot/views.py:84`.

Декораторы: `require_POST`; `permission_required_any('wholesale_bot.manage_wholesale_customers')`.

## `/crm/price/telegram/orders/<uuid:pk>/original/`

Имя: `wholesale_bot:original`.

Обработчик: `wholesale_bot.views.original`.

Исходник: `wholesale_bot/views.py:102`.

Декораторы: `require_GET`; `permission_required_any('wholesale_bot.manage_wholesale_customers')`.

## `/crm/digital/external/`

Имя: `digital_sales:api_dashboard`.

Обработчик: `digital_sales.api_views.dashboard`.

Исходник: `digital_sales/api_views.py:22`.

Декораторы: `never_cache`; `permission_required_all('digital_sales.view_digital_sales', 'digital_sales.view_digital_reconciliation')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/api_dashboard.html`.

## `/crm/digital/external/<int:pk>/`

Имя: `digital_sales:api_order`.

Обработчик: `digital_sales.api_views.detail`.

Исходник: `digital_sales/api_views.py:55`.

Декораторы: `never_cache`; `permission_required_all('digital_sales.view_digital_sales', 'digital_sales.view_digital_reconciliation')`; `require_http_methods(['GET', 'POST'])`.

## `/crm/digital/external/results/<int:pk>/`

Имя: `digital_sales:api_reveal`.

Обработчик: `digital_sales.api_views.reveal_result`.

Исходник: `digital_sales/api_views.py:113`.

Декораторы: `never_cache`; `require_POST`; `permission_required_all('digital_sales.view_digital_sales', 'digital_sales.view_digital_reconciliation', 'digital_sales.view_digital_secrets')`; `sensitive_variables()`.

## `/crm/digital/`

Имя: `digital_sales:dashboard`.

Обработчик: `digital_sales.views.dashboard`.

Исходник: `digital_sales/views.py:43`.

Декораторы: `permission_required_all('digital_sales.view_digital_sales')`; `never_cache`; `require_http_methods(['GET'])`.

Прямые шаблоны: `digital_sales/dashboard.html`.

## `/crm/digital/buyers/new/`

Имя: `digital_sales:buyer_create`.

Обработчик: `digital_sales.views.buyer_edit`.

Исходник: `digital_sales/views.py:88`.

Декораторы: `permission_required_all('digital_sales.manage_digital_buyers')`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/form.html`.

## `/crm/digital/buyers/<int:pk>/`

Имя: `digital_sales:buyer_edit`.

Обработчик: `digital_sales.views.buyer_edit`.

Исходник: `digital_sales/views.py:88`.

Декораторы: `permission_required_all('digital_sales.manage_digital_buyers')`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/form.html`.

## `/crm/digital/balance/`

Имя: `digital_sales:balance`.

Обработчик: `digital_sales.views.balance`.

Исходник: `digital_sales/views.py:114`.

Декораторы: `permission_required_all('digital_sales.view_digital_sales')`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/form.html`.

## `/crm/digital/new/`

Имя: `digital_sales:manual`.

Обработчик: `digital_sales.views.manual`.

Исходник: `digital_sales/views.py:135`.

Декораторы: `sensitive_post_parameters('secret')`; `sensitive_variables()`; `permission_required_all('digital_sales.create_digital_sales', 'sales.create_sale')`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/form.html`.

## `/crm/digital/configuration/`

Имя: `digital_sales:configuration`.

Обработчик: `digital_sales.views.configuration`.

Исходник: `digital_sales/views.py:287`.

Декораторы: `permission_required_all('digital_sales.configure_digital_bot')`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/configuration.html`.

## `/crm/digital/orders/<int:pk>/`

Имя: `digital_sales:order`.

Обработчик: `digital_sales.views.order_detail`.

Исходник: `digital_sales/views.py:158`.

Декораторы: `permission_required_all('digital_sales.view_digital_sales')`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_sales/order.html`.

## `/crm/digital/orders/<int:pk>/action/`

Имя: `digital_sales:action`.

Обработчик: `digital_sales.views.order_action`.

Исходник: `digital_sales/views.py:194`.

Декораторы: `sensitive_post_parameters('secret')`; `sensitive_variables()`; `permission_required_all('digital_sales.view_digital_sales')`; `require_POST`.

## `/crm/digital/messages/<int:pk>/reveal/`

Имя: `digital_sales:reveal`.

Обработчик: `digital_sales.views.reveal`.

Исходник: `digital_sales/views.py:253`.

Декораторы: `sensitive_variables()`; `permission_required_all('digital_sales.view_digital_sales', 'digital_sales.view_digital_secrets')`; `never_cache`; `require_POST`.

Прямые шаблоны: `digital_sales/reveal.html`.

## `/crm/digital/messages/<int:pk>/files/<int:index>/`

Имя: `digital_sales:download`.

Обработчик: `digital_sales.views.download`.

Исходник: `digital_sales/views.py:268`.

Декораторы: `sensitive_variables()`; `permission_required_all('digital_sales.view_digital_sales', 'digital_sales.view_digital_secrets')`; `never_cache`; `require_POST`.

## `/crm/digital-shop/`

Имя: `digital_shop:dashboard`.

Обработчик: `digital_shop.views.dashboard`.

Исходник: `digital_shop/views.py:20`.

Декораторы: `never_cache`; `permission_required_all('digital_shop.manage_shop', 'digital_prices.view_cost')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_shop/dashboard.html`.

## `/crm/digital-shop/orders/<uuid:pk>/`

Имя: `digital_shop:order`.

Обработчик: `digital_shop.views.order_detail`.

Исходник: `digital_shop/views.py:102`.

Декораторы: `never_cache`; `permission_required_all('digital_shop.manage_shop', 'digital_prices.view_cost')`; `sensitive_post_parameters('result')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_shop/order.html`.

## `/crm/backups/apps/`

Имя: `crm_backups:applications`.

Обработчик: `crm_backups.application_views.applications`.

Исходник: `crm_backups/application_views.py:17`.

Декораторы: `login_required`; `never_cache`; `require_GET`.

Прямые шаблоны: `crm_backups/applications.html`.

## `/crm/backups/apps/download/<uuid:pk>/`

Имя: `crm_backups:app_download`.

Обработчик: `crm_backups.application_views.download`.

Исходник: `crm_backups/application_views.py:26`.

Декораторы: `login_required`; `never_cache`; `require_GET`.

## `/crm/backups/`

Имя: `crm_backups:dashboard`.

Обработчик: `crm_backups.views.dashboard`.

Исходник: `crm_backups/views.py:41`.

Декораторы: `superuser_required`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `crm_backups/dashboard.html`, `crm_backups/stub.html`.

## `/crm/backups/devices/`

Имя: `crm_backups:devices`.

Обработчик: `crm_backups.views.devices`.

Исходник: `crm_backups/views.py:81`.

Декораторы: `sensitive_post_parameters('registration')`; `superuser_required`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `crm_backups/devices.html`, `crm_backups/stub.html`.

## `/crm/backups/api/enroll/`

Имя: `crm_backups:enroll`.

Обработчик: `crm_backups.api.registration`.

Исходник: `crm_backups/api.py:74`.

Декораторы: `device_api('POST', registration=True)`.

## `/crm/backups/api/heartbeat/`

Имя: `crm_backups:heartbeat`.

Обработчик: `crm_backups.api.heartbeat`.

Исходник: `crm_backups/api.py:80`.

Декораторы: `device_api('POST')`; `transaction.atomic`.

## `/crm/backups/api/status/`

Имя: `crm_backups:status`.

Обработчик: `crm_backups.api.status`.

Исходник: `crm_backups/api.py:121`.

Декораторы: `device_api('GET')`.

## `/crm/backups/api/create/`

Имя: `crm_backups:create`.

Обработчик: `crm_backups.api.create`.

Исходник: `crm_backups/api.py:126`.

Декораторы: `device_api('POST')`.

## `/crm/backups/api/jobs/<uuid:pk>/download/`

Имя: `crm_backups:download`.

Обработчик: `crm_backups.api.download`.

Исходник: `crm_backups/api.py:142`.

Декораторы: `device_api('GET')`.

## `/crm/backups/api/jobs/<uuid:pk>/confirm/`

Имя: `crm_backups:confirm`.

Обработчик: `crm_backups.api.confirm`.

Исходник: `crm_backups/api.py:172`.

Декораторы: `device_api('POST')`; `transaction.atomic`.

## `/crm/integrations/telegram/`

Имя: `telegram_bots:dashboard`.

Обработчик: `telegram_bots.views.dashboard`.

Исходник: `telegram_bots/views.py:29`.

Декораторы: `sensitive_post_parameters('token')`; `superuser_required`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `telegram_bots/dashboard.html`, `telegram_bots/stub.html`.

## `/crm/integrations/telegram/connect/`

Имя: `telegram_bots:connection`.

Обработчик: `telegram_bots.views.connection`.

Исходник: `telegram_bots/views.py:105`.

Декораторы: `login_required`; `never_cache`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `telegram_bots/connection.html`.

## `/crm/print-agent/heartbeat/`

Имя: ``.

Обработчик: `sales.print_agent_views.heartbeat`.

Исходник: `sales/print_agent_views.py:74`.

Декораторы: `agent_api('POST')`.

## `/crm/print-agent/claim/`

Имя: ``.

Обработчик: `sales.print_agent_views.claim`.

Исходник: `sales/print_agent_views.py:79`.

Декораторы: `agent_api('POST')`.

## `/crm/print-agent/jobs/<uuid:request_id>/document/`

Имя: ``.

Обработчик: `sales.print_agent_views.document`.

Исходник: `sales/print_agent_views.py:96`.

Декораторы: `agent_api('GET')`.

## `/crm/print-agent/jobs/<uuid:request_id>/result/`

Имя: ``.

Обработчик: `sales.print_agent_views.result`.

Исходник: `sales/print_agent_views.py:84`.

Декораторы: `agent_api('POST')`.

## `/`

Имя: `root`.

Обработчик: `GameBAT_CRM.urls.crm_entry`.

Исходник: `GameBAT_CRM/urls.py:26`.

Декораторы: `require_GET`.

## `/integrations/yandex/notifications/`

Имя: `yandex_market_public_notification`.

Обработчик: `yandex_market.webhooks.notification`.

Исходник: `yandex_market/webhooks.py:35`.

Декораторы: `csrf_exempt`; `require_POST`.

## `/integrations/yandex/media/<uuid:public_id>/`

Имя: `yandex_market_public_media`.

Обработчик: `yandex_market.views.public_media`.

Исходник: `yandex_market/views.py:461`.

## `/crm/admin/`

Имя: `admin:index`.

Встроенное дерево Django Admin; вход дополнительно защищён `core.access_admin_panel`/superuser.

## `/crm/accounts/login/`

Имя: `accounts:login`.

Обработчик: `django.contrib.auth.views.LoginView.dispatch`.

## `/crm/accounts/logout/`

Имя: `accounts:logout`.

Обработчик: `django.contrib.auth.views.LogoutView.dispatch`.

## `/crm/accounts/password/change/`

Имя: `accounts:password_change`.

Обработчик: `accounts.views.password_change`.

Исходник: `accounts/views.py:97`.

Декораторы: `login_required`.

Прямые шаблоны: `accounts/form.html`.

## `/crm/accounts/stuf/`

Имя: `accounts:staff_by_group`.

Обработчик: `accounts.views.staff_by_group`.

Исходник: `accounts/views.py:40`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/staff_by_group.html`.

## `/crm/accounts/users/`

Имя: `accounts:user_list`.

Обработчик: `accounts.views.user_list`.

Исходник: `accounts/views.py:35`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/user_list.html`.

## `/crm/accounts/users/new/`

Имя: `accounts:user_create`.

Обработчик: `accounts.views.user_create`.

Исходник: `accounts/views.py:62`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/form.html`.

## `/crm/accounts/users/<int:pk>/`

Имя: `accounts:user_detail`.

Обработчик: `accounts.views.user_detail`.

Исходник: `accounts/views.py:56`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/user_detail.html`.

## `/crm/accounts/users/<int:pk>/edit/`

Имя: `accounts:user_update`.

Обработчик: `accounts.views.user_update`.

Исходник: `accounts/views.py:73`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/form.html`.

## `/crm/accounts/users/<int:pk>/reset-password/`

Имя: `accounts:password_reset`.

Обработчик: `accounts.views.admin_password_reset`.

Исходник: `accounts/views.py:85`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/form.html`.

## `/crm/accounts/users/<int:pk>/document/`

Имя: `accounts:verification_document`.

Обработчик: `accounts.views.verification_document`.

Исходник: `accounts/views.py:108`.

Декораторы: `login_required`.

## `/crm/accounts/permission-sets/`

Имя: `accounts:permission_sets`.

Обработчик: `accounts.views.permission_set_list`.

Исходник: `accounts/views.py:124`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/permission_set_list.html`.

## `/crm/accounts/permission-sets/new/`

Имя: `accounts:permission_set_create`.

Обработчик: `accounts.views.permission_set_edit`.

Исходник: `accounts/views.py:129`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/form.html`.

## `/crm/accounts/permission-sets/<int:pk>/edit/`

Имя: `accounts:permission_set_edit`.

Обработчик: `accounts.views.permission_set_edit`.

Исходник: `accounts/views.py:129`.

Декораторы: `superuser_required`.

Прямые шаблоны: `accounts/form.html`.

## `/crm/accounts/permission-sets/<int:pk>/delete/`

Имя: `accounts:permission_set_delete`.

Обработчик: `accounts.views.permission_set_delete`.

Исходник: `accounts/views.py:141`.

Декораторы: `require_POST`; `superuser_required`.

## `/crm/warehouse/barcode/lookup/`

Имя: `catalog:barcode_lookup`.

Обработчик: `catalog.views.barcode_lookup`.

Исходник: `catalog/views.py:13`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('warehouse.view_global_stock', 'warehouse.view_warehouse_stock', 'catalog.view_nomenclature', 'catalog.view_cd', 'catalog.view_tech', 'pricing.view_pricing')`.

## `/crm/warehouse/`

Имя: `catalog:warehouse`.

Обработчик: `catalog.views.warehouse`.

Исходник: `catalog/views.py:34`.

## `/crm/warehouse/<int:pk>/revision/`

Имя: `warehouse:revision`.

Обработчик: `warehouse.revision_views.revision_page`.

Исходник: `warehouse/revision_views.py:16`.

Декораторы: `require_GET`; `permission_required_any(*ACCESS)`.

Прямые шаблоны: `warehouse/revision.html`.

## `/crm/warehouse/<int:pk>/revision/start/`

Имя: `warehouse:revision_start`.

Обработчик: `warehouse.revision_views.revision_start`.

Исходник: `warehouse/revision_views.py:32`.

Декораторы: `require_POST`; `permission_required_any('warehouse.view_warehouse_stock')`.

## `/crm/warehouse/<int:pk>/revision/check/`

Имя: `warehouse:revision_check`.

Обработчик: `warehouse.revision_views.revision_check`.

Исходник: `warehouse/revision_views.py:48`.

Декораторы: `require_POST`; `permission_required_any(*ACCESS)`.

## `/crm/warehouse/global/`

Имя: `warehouse:global_stock`.

Обработчик: `warehouse.views.global_stock`.

Исходник: `warehouse/views.py:219`.

Декораторы: `permission_required_any('warehouse.view_global_stock', 'catalog.view_cd', 'catalog.view_tech')`.

Прямые шаблоны: `warehouse/global_stock.html`.

## `/crm/warehouse/transfers/`

Имя: `warehouse:transfer_list`.

Обработчик: `warehouse.views.transfer_list`.

Исходник: `warehouse/views.py:389`.

Декораторы: `permission_required_any('warehouse.view_transfers')`.

Прямые шаблоны: `warehouse/transfer_list.html`.

## `/crm/warehouse/transfers/new/`

Имя: `warehouse:transfer_start`.

Обработчик: `warehouse.views.transfer_start`.

Исходник: `warehouse/views.py:408`.

Декораторы: `permission_required_any('warehouse.create_transfer')`.

Прямые шаблоны: `warehouse/transfer_start.html`.

## `/crm/warehouse/transfers/<int:pk>/`

Имя: `warehouse:transfer_detail`.

Обработчик: `warehouse.views.transfer_detail`.

Исходник: `warehouse/views.py:429`.

Декораторы: `permission_required_any('warehouse.view_transfers')`.

Прямые шаблоны: `warehouse/transfer_detail.html`.

## `/crm/warehouse/transfers/<int:pk>/advance/`

Имя: `warehouse:transfer_advance`.

Обработчик: `warehouse.views.transfer_advance`.

Исходник: `warehouse/views.py:510`.

Декораторы: `require_POST`; `permission_required_any('warehouse.mark_transfer_assembled', 'warehouse.mark_transfer_shipped', 'warehouse.mark_transfer_accepted')`.

## `/crm/warehouse/<int:source_pk>/transfers/new/`

Имя: `warehouse:transfer_create`.

Обработчик: `warehouse.views.transfer_create`.

Исходник: `warehouse/views.py:470`.

Декораторы: `permission_required_any('warehouse.create_transfer')`.

Прямые шаблоны: `warehouse/transfer_create.html`.

## `/crm/warehouse/<int:pk>/storage-locations/autocomplete/`

Имя: `warehouse:storage_location_autocomplete`.

Обработчик: `warehouse.views.storage_location_autocomplete`.

Исходник: `warehouse/views.py:285`.

Декораторы: `require_GET`; `permission_required_any('warehouse.view_warehouse_stock', 'catalog.view_cd', 'catalog.view_tech', 'catalog.view_nomenclature')`.

## `/crm/warehouse/<int:pk>/storage-locations/<str:product_type>/<int:product_id>/`

Имя: `warehouse:storage_location_update`.

Обработчик: `warehouse.views.storage_location_update`.

Исходник: `warehouse/views.py:304`.

Декораторы: `require_POST`; `permission_required_any('warehouse.change_storage_location')`.

## `/crm/warehouse/<int:pk>/`

Имя: `warehouse:detail`.

Обработчик: `warehouse.views.warehouse_detail`.

Исходник: `warehouse/views.py:239`.

Декораторы: `permission_required_any('warehouse.view_warehouse_stock', 'catalog.view_cd', 'catalog.view_tech')`.

Прямые шаблоны: `warehouse/detail.html`.

## `/crm/suppliers/partners/`

Имя: `partners:partner_list`.

Обработчик: `partners.partner_views.partner_list`.

Исходник: `partners/partner_views.py:15`.

Декораторы: `permission_required('partners.view_partner', raise_exception=True)`.

Прямые шаблоны: `partners/partner_list.html`.

## `/crm/suppliers/partners/new/`

Имя: `partners:partner_create`.

Обработчик: `partners.partner_views.partner_create`.

Исходник: `partners/partner_views.py:32`.

Декораторы: `permission_required('partners.add_partner', raise_exception=True)`; `permission_required('partners.view_partner_contacts', raise_exception=True)`.

## `/crm/suppliers/partners/<int:pk>/`

Имя: `partners:partner_detail`.

Обработчик: `partners.partner_views.partner_detail`.

Исходник: `partners/partner_views.py:21`.

Декораторы: `permission_required('partners.view_partner', raise_exception=True)`.

Прямые шаблоны: `partners/partner_detail.html`.

## `/crm/suppliers/partners/<int:pk>/edit/`

Имя: `partners:partner_edit`.

Обработчик: `partners.partner_views.partner_edit`.

Исходник: `partners/partner_views.py:38`.

Декораторы: `permission_required('partners.change_partner', raise_exception=True)`; `permission_required('partners.view_partner_contacts', raise_exception=True)`.

## `/crm/suppliers/`

Имя: `partners:list`.

Обработчик: `partners.views.supplier_list`.

Исходник: `partners/views.py:15`.

Декораторы: `permission_required('partners.view_supplier', raise_exception=True)`.

Прямые шаблоны: `partners/supplier_list.html`.

## `/crm/suppliers/new/`

Имя: `partners:create`.

Обработчик: `partners.views.supplier_create`.

Исходник: `partners/views.py:28`.

Декораторы: `permission_required('partners.add_supplier', raise_exception=True)`.

Прямые шаблоны: `partners/supplier_form.html`.

## `/crm/suppliers/<int:pk>/edit/`

Имя: `partners:update`.

Обработчик: `partners.views.supplier_update`.

Исходник: `partners/views.py:42`.

Декораторы: `permission_required('partners.change_supplier', raise_exception=True)`; `permission_required('partners.view_supplier_details', raise_exception=True)`.

Прямые шаблоны: `partners/supplier_form.html`.

## `/crm/supplies/`

Имя: `supplies:list`.

Обработчик: `supplies.views.supply_list`.

Исходник: `supplies/views.py:43`.

Декораторы: `permission_required('supplies.view_supply', raise_exception=True)`.

Прямые шаблоны: `supplies/list.html`.

## `/crm/supplies/new/`

Имя: `supplies:create`.

Обработчик: `supplies.views.supply_create`.

Исходник: `supplies/views.py:185`.

Декораторы: `permission_required('supplies.add_supply', raise_exception=True)`.

Прямые шаблоны: `supplies/create.html`.

## `/crm/supplies/autocomplete/`

Имя: `supplies:autocomplete`.

Обработчик: `supplies.views.product_autocomplete`.

Исходник: `supplies/views.py:551`.

Декораторы: `permission_required_any('supplies.add_supply', 'supplies.edit_accepted_supply', 'consignment.transfer_stock', 'consignment.return_stock', 'warehouse.create_transfer', 'sales.create_sale', 'sales.edit_unpaid_postpay_sale')`.

## `/crm/supplies/product-weight/`

Имя: `supplies:product_weight`.

Обработчик: `supplies.views.supply_product_weight`.

Исходник: `supplies/views.py:754`.

Декораторы: `require_POST`; `permission_required_any('supplies.add_supply', 'supplies.edit_accepted_supply')`.

## `/crm/supplies/product-codes/`

Имя: `supplies:product_codes`.

Обработчик: `supplies.views.supply_product_codes`.

Исходник: `supplies/views.py:743`.

Декораторы: `require_POST`; `permission_required_any('supplies.add_supply', 'supplies.edit_accepted_supply')`.

## `/crm/supplies/product-barcode/`

Имя: `supplies:product_barcode`.

Обработчик: `supplies.views.supply_product_barcode`.

Исходник: `supplies/views.py:778`.

Декораторы: `require_POST`; `permission_required('supplies.add_supply', raise_exception=True)`.

## `/crm/supplies/<int:pk>/cancel/`

Имя: `supplies:cancel`.

Обработчик: `supplies.views.supply_cancel`.

Исходник: `supplies/views.py:531`.

Декораторы: `require_POST`; `permission_required('supplies.cancel_supply', raise_exception=True)`.

## `/crm/supplies/<int:pk>/edit/`

Имя: `supplies:edit`.

Обработчик: `supplies.views.supply_edit`.

Исходник: `supplies/views.py:229`.

Декораторы: `permission_required_any('supplies.add_supply', 'supplies.edit_accepted_supply')`.

Прямые шаблоны: `supplies/create.html`.

## `/crm/supplies/<int:pk>/price-review/`

Имя: `supplies:price_review`.

Обработчик: `supplies.views.supply_price_review`.

Исходник: `supplies/views.py:363`.

Декораторы: `permission_required('supplies.add_supply', raise_exception=True)`.

Прямые шаблоны: `supplies/price_review.html`.

## `/crm/supplies/<int:pk>/finalization/`

Имя: `supplies:finalization`.

Обработчик: `supplies.views.supply_finalization`.

Исходник: `supplies/views.py:431`.

Декораторы: `permission_required('supplies.finalize_supply', raise_exception=True)`.

Прямые шаблоны: `supplies/finalization.html`.

## `/crm/supplies/<int:pk>/finalization/auto/`

Имя: `supplies:finalization_auto`.

Обработчик: `supplies.views.supply_finalization_auto`.

Исходник: `supplies/views.py:467`.

Декораторы: `require_POST`; `permission_required('supplies.finalize_supply', raise_exception=True)`.

## `/crm/supplies/<int:pk>/revisions/<int:revision_number>/`

Имя: `supplies:revision_detail`.

Обработчик: `supplies.views.supply_revision_detail`.

Исходник: `supplies/views.py:501`.

Декораторы: `permission_required('supplies.view_supply', raise_exception=True)`.

Прямые шаблоны: `supplies/revision_detail.html`.

## `/crm/supplies/<int:pk>/`

Имя: `supplies:detail`.

Обработчик: `supplies.views.supply_detail`.

Исходник: `supplies/views.py:294`.

Декораторы: `permission_required('supplies.view_supply', raise_exception=True)`.

Прямые шаблоны: `supplies/detail.html`.

## `/crm/consignment/platform/<int:pk>/report/`

Имя: `consignment:report_import`.

Обработчик: `consignment.report_views.report_import`.

Исходник: `consignment/report_views.py:18`.

Декораторы: `permission_required_all('sales.create_sale')`.

Прямые шаблоны: `consignment/report_import.html`.

## `/crm/consignment/sales/<int:pk>/partner-payment/`

Имя: `consignment:report_partner_payment`.

Обработчик: `consignment.report_views.report_partner_payment`.

Исходник: `consignment/report_views.py:55`.

Декораторы: `permission_required_all('sales.mark_sale_paid', 'partners.add_partner', 'partners.view_partner_contacts', 'creditors.change_debt')`.

Прямые шаблоны: `consignment/report_partner_payment.html`.

## `/crm/consignment/`

Имя: `consignment:list`.

Обработчик: `consignment.views.consignment_list`.

Исходник: `consignment/views.py:190`.

Декораторы: `permission_required_any('consignment.view_cdconsignmentstock', 'consignment.view_techconsignmentstock')`.

Прямые шаблоны: `consignment/list.html`.

## `/crm/consignment/platform/new/`

Имя: `consignment:platform_create`.

Обработчик: `partners.platform_views.platform_create`.

Исходник: `partners/platform_views.py:12`.

Декораторы: `permission_required('partners.add_salesplatform', raise_exception=True)`.

Прямые шаблоны: `partners/platform_form.html`.

## `/crm/consignment/platform/<int:pk>/`

Имя: `consignment:platform`.

Обработчик: `consignment.views.consignment_platform`.

Исходник: `consignment/views.py:198`.

Декораторы: `permission_required_any('consignment.view_cdconsignmentstock', 'consignment.view_techconsignmentstock')`.

Прямые шаблоны: `consignment/list.html`.

## `/crm/consignment/platform/<int:pk>/export/`

Имя: `consignment:platform_export`.

Обработчик: `consignment.views.platform_export`.

Исходник: `consignment/views.py:209`.

Декораторы: `never_cache`; `require_GET`; `permission_required_any('consignment.view_cdconsignmentstock', 'consignment.view_techconsignmentstock')`.

## `/crm/consignment/transfer/`

Имя: `consignment:transfer`.

Обработчик: `consignment.views.transfer`.

Исходник: `consignment/views.py:261`.

Декораторы: `permission_required_any('consignment.transfer_stock')`.

Прямые шаблоны: `consignment/transfer.html`.

## `/crm/consignment/return/`

Имя: `consignment:return`.

Обработчик: `consignment.views.return_stock`.

Исходник: `consignment/views.py:286`.

Декораторы: `require_GET`; `permission_required_any('consignment.return_stock')`.

## `/crm/consignment/stocks/<str:product_kind>/<int:pk>/reward/`

Имя: `consignment:reward_update`.

Обработчик: `consignment.views.reward_update`.

Исходник: `consignment/views.py:223`.

Декораторы: `require_POST`; `permission_required_any('consignment.change_consignment_reward')`.

## `/crm/consignment/stocks/<str:product_kind>/<int:pk>/sold/`

Имя: `consignment:sale`.

Обработчик: `consignment.views.consignment_sale`.

Исходник: `consignment/views.py:292`.

Декораторы: `require_GET`; `permission_required_any('sales.create_sale')`.

## `/crm/consignment/stocks/<str:product_kind>/<int:pk>/action/`

Имя: `consignment:row_action`.

Обработчик: `consignment.views.row_action`.

Исходник: `consignment/views.py:328`.

Декораторы: `require_POST`; `permission_required_any('consignment.view_cdconsignmentstock', 'consignment.view_techconsignmentstock')`.

## `/crm/consignment/movements/<int:pk>/`

Имя: `consignment:movement_detail`.

Обработчик: `consignment.views.movement_detail`.

Исходник: `consignment/views.py:357`.

Декораторы: `permission_required_any('catalog.view_nomenclature', 'consignment.view_cdconsignmentstock', 'consignment.view_techconsignmentstock')`.

Прямые шаблоны: `consignment/movement_detail.html`.

## `/crm/pricing/digital/`

Имя: `pricing:digital_prices:catalog`.

Обработчик: `digital_prices.views.catalog`.

Исходник: `digital_prices/views.py:49`.

Декораторы: `never_cache`; `permission_required_any('digital_prices.view_catalog', 'digital_prices.download_prices')`.

Прямые шаблоны: `digital_prices/catalog.html`, `digital_prices/download.html`.

## `/crm/pricing/digital/sync/`

Имя: `pricing:digital_prices:sync`.

Обработчик: `digital_prices.views.sync`.

Исходник: `digital_prices/views.py:174`.

Декораторы: `require_POST`; `permission_required_all('digital_prices.sync_catalog')`.

## `/crm/pricing/digital/retail/terms/`

Имя: `pricing:digital_prices:retail_terms`.

Обработчик: `digital_prices.views.retail_terms`.

Исходник: `digital_prices/views.py:85`.

Декораторы: `require_POST`; `permission_required_all('digital_prices.edit_markup', 'digital_prices.view_cost')`.

## `/crm/pricing/digital/manual/`

Имя: `pricing:digital_prices:manual`.

Обработчик: `digital_prices.views.manual`.

Исходник: `digital_prices/views.py:101`.

Декораторы: `never_cache`; `permission_required_all('digital_prices.edit_manual_prices')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_prices/manual.html`.

## `/crm/pricing/digital/manual/<int:pk>/amounts/`

Имя: `pricing:digital_prices:manual_amounts`.

Обработчик: `digital_prices.views.manual_amounts`.

Исходник: `digital_prices/views.py:156`.

Декораторы: `require_POST`; `never_cache`; `permission_required_any('digital_prices.edit_markup', 'digital_prices.edit_cost')`.

## `/crm/pricing/digital/status/`

Имя: `pricing:digital_prices:status`.

Обработчик: `digital_prices.views.status`.

Исходник: `digital_prices/views.py:127`.

Декораторы: `never_cache`; `permission_required_all('digital_prices.view_catalog')`.

## `/crm/pricing/digital/configuration/`

Имя: `pricing:digital_prices:configuration`.

Обработчик: `digital_prices.views.configuration`.

Исходник: `digital_prices/views.py:203`.

Декораторы: `never_cache`; `sensitive_post_parameters('api_key')`; `permission_required_all('digital_prices.configure_integration')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_prices/form.html`.

## `/crm/pricing/digital/markup/<int:pk>/`

Имя: `pricing:digital_prices:markup`.

Обработчик: `digital_prices.views.markup`.

Исходник: `digital_prices/views.py:137`.

Декораторы: `require_POST`; `never_cache`; `permission_required_all('digital_prices.edit_markup')`.

## `/crm/pricing/digital/layout/<int:pk>/`

Имя: `pricing:digital_prices:layout`.

Обработчик: `digital_prices.views.layout`.

Исходник: `digital_prices/views.py:187`.

Декораторы: `never_cache`; `permission_required_all('digital_prices.edit_layout')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `digital_prices/form.html`.

## `/crm/pricing/digital/generate/`

Имя: `pricing:digital_prices:generate`.

Обработчик: `digital_prices.views.generate`.

Исходник: `digital_prices/views.py:221`.

Декораторы: `require_POST`; `permission_required_all('digital_prices.download_prices')`.

## `/crm/pricing/digital/preview/<uuid:pk>/`

Имя: `pricing:digital_prices:preview`.

Обработчик: `digital_prices.views.preview`.

Исходник: `digital_prices/views.py:234`.

Декораторы: `never_cache`; `permission_required_all('digital_prices.download_prices')`.

Прямые шаблоны: `digital_prices/preview.html`.

## `/crm/pricing/digital/png/<int:pk>/`

Имя: `pricing:digital_prices:png`.

Обработчик: `digital_prices.views.png`.

Исходник: `digital_prices/views.py:243`.

Декораторы: `never_cache`; `permission_required_all('digital_prices.download_prices')`.

## `/crm/pricing/digital/download/<uuid:pk>/`

Имя: `pricing:digital_prices:download`.

Обработчик: `digital_prices.views.download`.

Исходник: `digital_prices/views.py:253`.

Декораторы: `never_cache`; `permission_required_all('digital_prices.download_prices')`.

## `/crm/pricing/`

Имя: `pricing:list`.

Обработчик: `pricing.views.pricing_list`.

Исходник: `pricing/views.py:89`.

Декораторы: `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/list.html`.

## `/crm/pricing/cd/`

Имя: `pricing:cd_list`.

Обработчик: `pricing.views.pricing_list`.

Исходник: `pricing/views.py:89`.

Декораторы: `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/list.html`.

## `/crm/pricing/tech/`

Имя: `pricing:tech_list`.

Обработчик: `pricing.views.pricing_list`.

Исходник: `pricing/views.py:89`.

Декораторы: `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/list.html`.

## `/crm/pricing/fbs/<str:kind>/<int:pk>/`

Имя: `pricing:fbs_detail`.

Обработчик: `pricing.fbs_views.detail`.

Исходник: `pricing/fbs_views.py:24`.

Декораторы: `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/_fbs_form.html`, `pricing/fbs_detail.html`.

## `/crm/pricing/fbs/<str:kind>/<int:pk>/preview/`

Имя: `pricing:fbs_preview`.

Обработчик: `pricing.fbs_views.preview`.

Исходник: `pricing/fbs_views.py:34`.

Декораторы: `require_POST`; `permission_required_any('pricing.view_pricing')`.

## `/crm/pricing/fbs/<str:kind>/<int:pk>/save/`

Имя: `pricing:fbs_save`.

Обработчик: `pricing.fbs_views.save`.

Исходник: `pricing/fbs_views.py:54`.

Декораторы: `require_POST`; `permission_required_any('pricing.view_pricing')`.

## `/crm/pricing/avito-check/`

Имя: `pricing:avito_check`.

Обработчик: `pricing.avito_check_views.page`.

Исходник: `pricing/avito_check_views.py:55`.

Декораторы: `require_GET`; `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/avito_check_list.html`.

## `/crm/pricing/avito-check/automatic/`

Имя: `pricing:avito_check_automatic`.

Обработчик: `pricing.avito_check_views.automatic_page`.

Исходник: `pricing/avito_check_views.py:176`.

Декораторы: `require_GET`; `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/avito_check.html`, `pricing/avito_check_complete.html`.

## `/crm/pricing/avito-check/found-price/`

Имя: `pricing:avito_check_found_price`.

Обработчик: `pricing.avito_check_views.save_found_price`.

Исходник: `pricing/avito_check_views.py:111`.

Декораторы: `require_POST`; `permission_required_all('pricing.view_pricing', 'pricing.change_retail_price')`.

## `/crm/pricing/avito-check/manual-context/`

Имя: `pricing:avito_check_manual_context`.

Обработчик: `pricing.avito_check_views.manual_context`.

Исходник: `pricing/avito_check_views.py:88`.

Декораторы: `require_GET`; `never_cache`; `permission_required_all('pricing.view_pricing', 'pricing.change_retail_price')`.

## `/crm/pricing/avito-check/next/`

Имя: `pricing:avito_check_next`.

Обработчик: `pricing.avito_check_views.next_product`.

Исходник: `pricing/avito_check_views.py:203`.

Декораторы: `require_POST`; `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/avito_check.html`.

## `/crm/pricing/avito-check/check/`

Имя: `pricing:avito_check_run`.

Обработчик: `pricing.avito_check_views.check_product`.

Исходник: `pricing/avito_check_views.py:234`.

Декораторы: `require_POST`; `permission_required_any('pricing.view_pricing')`.

Прямые шаблоны: `pricing/_avito_check_results.html`.

## `/crm/pricing/product/update/`

Имя: `pricing:product_update`.

Обработчик: `pricing.views.product_prices_update`.

Исходник: `pricing/views.py:163`.

Декораторы: `require_POST`; `permission_required_any('pricing.change_retail_price', 'pricing.change_wholesale_price', 'pricing.change_yandex_market_price')`.

## `/crm/pricing/supplier/update/`

Имя: `pricing:supplier_update`.

Обработчик: `pricing.views.supplier_price_update`.

Исходник: `pricing/views.py:242`.

Декораторы: `require_POST`; `permission_required_any('pricing.change_supplier_prices')`.

## `/crm/price/`

Имя: `price:index`.

Обработчик: `price.views.price_page`.

Исходник: `price/views.py:66`.

Декораторы: `require_GET`; `permission_required_any('price.view_price_page')`.

Прямые шаблоны: `price/index.html`.

## `/crm/price/sites/`

Имя: `price:site_links`.

Обработчик: `price.views.site_links`.

Исходник: `price/views.py:112`.

Декораторы: `require_GET`; `permission_required_any('price.view_price_page')`.

Прямые шаблоны: `price/site_links.html`.

## `/crm/price/imports/`

Имя: `price:imports`.

Обработчик: `price.views.import_prices`.

Исходник: `price/views.py:83`.

Декораторы: `require_GET`; `permission_required_any('price.view_price_page')`.

Прямые шаблоны: `price/imports.html`.

## `/crm/price/settings/`

Имя: `price:settings_update`.

Обработчик: `price.views.document_settings_update`.

Исходник: `price/views.py:133`.

Декораторы: `require_POST`; `permission_required_any('price.change_document_settings')`.

## `/crm/price/retail.xlsx`

Имя: `price:retail_export`.

Обработчик: `price.views.retail_export`.

Исходник: `price/views.py:146`.

Декораторы: `require_POST`; `permission_required_any('price.generate_retail_price')`.

## `/crm/price/wholesale.xlsx`

Имя: `price:wholesale_export`.

Обработчик: `price.views.wholesale_export`.

Исходник: `price/views.py:161`.

Декораторы: `require_POST`; `permission_required_any('price.generate_wholesale_price')`.

## `/crm/price/supplier-template.xlsx`

Имя: `price:supplier_template`.

Обработчик: `price.views.supplier_template_export`.

Исходник: `price/views.py:178`.

Декораторы: `require_GET`; `permission_required_any('price.download_supplier_template')`.

## `/crm/price/supplier-template/<str:product_kind>.xlsx`

Имя: `price:supplier_template_kind`.

Обработчик: `price.views.supplier_template_export`.

Исходник: `price/views.py:178`.

Декораторы: `require_GET`; `permission_required_any('price.download_supplier_template')`.

## `/crm/price/supplier/<int:supplier_id>/template/<str:product_kind>.xlsx`

Имя: `price:supplier_template_prefilled`.

Обработчик: `price.views.supplier_template_prefilled_export`.

Исходник: `price/views.py:191`.

Декораторы: `never_cache`; `require_GET`; `permission_required_all('price.download_supplier_template', 'price.view_supplier_prices')`.

## `/crm/price/supplier/upload/`

Имя: `price:supplier_upload`.

Обработчик: `price.views.supplier_price_upload`.

Исходник: `price/views.py:206`.

Декораторы: `require_POST`; `permission_required_any('price.upload_supplier_price')`.

## `/crm/price/procurement/create/`

Имя: `price:procurement_create`.

Обработчик: `price.views.procurement_create`.

Исходник: `price/views.py:231`.

Декораторы: `require_POST`; `permission_required_any('price.create_procurement_price_list')`.

Прямые шаблоны: `price/procurement_prepare.html`.

## `/crm/price/procurement/<int:pk>/`

Имя: `price:procurement_detail`.

Обработчик: `price.views.procurement_detail`.

Исходник: `price/views.py:285`.

Декораторы: `require_GET`; `permission_required_any('price.view_price_page')`.

Прямые шаблоны: `price/procurement_detail.html`.

## `/crm/price/procurement/<int:pk>/stock.xlsx`

Имя: `price:procurement_stock_export`.

Обработчик: `price.views.procurement_stock_export`.

Исходник: `price/views.py:390`.

Декораторы: `require_GET`; `permission_required_all('price.export_procurement_price_list', 'price.view_supplier_prices')`.

## `/crm/price/procurement/<int:pk>/update/`

Имя: `price:procurement_update`.

Обработчик: `price.views.procurement_update`.

Исходник: `price/views.py:320`.

Декораторы: `require_POST`; `permission_required_any('price.change_procurement_markup', 'price.change_procurement_delivery')`.

Прямые шаблоны: `price/procurement_confirm.html`.

## `/crm/price/procurement/<int:pk>/customer.xlsx`

Имя: `price:procurement_export`.

Обработчик: `price.views.procurement_export`.

Исходник: `price/views.py:379`.

Декораторы: `require_GET`; `permission_required_any('price.export_procurement_price_list')`.

## `/crm/price/procurement/<int:pk>/customer/<str:product_kind>.xlsx`

Имя: `price:procurement_export_kind`.

Обработчик: `price.views.procurement_export`.

Исходник: `price/views.py:379`.

Декораторы: `require_GET`; `permission_required_any('price.export_procurement_price_list')`.

## `/crm/sales/by-barcode/`

Имя: `sales:scan`.

Обработчик: `sales.sale_label_views.scan`.

Исходник: `sales/sale_label_views.py:45`.

Декораторы: `permission_required_any('sales.view_sale_detail')`; `require_GET`.

## `/crm/sales/<int:pk>/label/print/`

Имя: `sales:label_print`.

Обработчик: `sales.sale_label_views.print_label`.

Исходник: `sales/sale_label_views.py:21`.

Декораторы: `never_cache`; `permission_required_any('sales.view_sale_detail')`; `require_POST`.

## `/crm/sales/<int:pk>/label/print/<uuid:request_id>/`

Имя: `sales:label_print_status`.

Обработчик: `sales.sale_label_views.print_status`.

Исходник: `sales/sale_label_views.py:37`.

Декораторы: `never_cache`; `permission_required_any('sales.view_sale_detail')`; `require_GET`.

## `/crm/sales/avito-extension/`

Имя: `sales:avito_bridge`.

Обработчик: `sales.avito_order_views.bridge`.

Исходник: `sales/avito_order_views.py:21`.

Декораторы: `never_cache`; `permission_required_any('sales.create_sale')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `sales/avito_bridge.html`.

## `/crm/sales/avito-orders/<int:pk>/create/`

Имя: `sales:avito_create`.

Обработчик: `sales.avito_order_views.create`.

Исходник: `sales/avito_order_views.py:74`.

Декораторы: `permission_required_any('sales.create_sale')`.

Прямые шаблоны: `sales/create.html`.

## `/crm/sales/partner-settlement/preview/`

Имя: `sales:settlement_preview`.

Обработчик: `sales.partner_views.settlement_preview`.

Исходник: `sales/partner_views.py:15`.

Декораторы: `never_cache`; `require_POST`; `permission_required_any('sales.create_sale', 'sales.mark_sale_paid')`.

## `/crm/sales/`

Имя: `sales:list`.

Обработчик: `sales.views.sale_list`.

Исходник: `sales/views.py:180`.

Декораторы: `permission_required_any('sales.view_sales')`.

## `/crm/sales/incomplete/`

Имя: `sales:incomplete`.

Обработчик: `sales.views.sale_list`.

Исходник: `sales/views.py:180`.

Декораторы: `permission_required_any('sales.view_sales')`.

## `/crm/sales/completed/`

Имя: `sales:completed`.

Обработчик: `sales.views.sale_completed_list`.

Исходник: `sales/views.py:192`.

Декораторы: `permission_required_all('sales.view_sales', 'sales.view_completed_sales')`.

## `/crm/sales/cancelled/`

Имя: `sales:cancelled`.

Обработчик: `sales.views.sale_cancelled_list`.

Исходник: `sales/views.py:197`.

Декораторы: `permission_required_any('sales.view_sales')`.

## `/crm/sales/market-pending/`

Имя: `sales:market_pending`.

Обработчик: `sales.notification_views.pending_orders`.

Исходник: `sales/notification_views.py:17`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('sales.view_sales')`.

Прямые шаблоны: `sales/market_pending.html`.

## `/crm/sales/market-notifications/`

Имя: `sales:market_notifications`.

Обработчик: `sales.notification_views.notification_status`.

Исходник: `sales/notification_views.py:26`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('sales.view_sales')`.

## `/crm/sales/market-notifications/<int:attention_id>/acknowledge/`

Имя: `sales:market_acknowledge`.

Обработчик: `sales.notification_views.acknowledge`.

Исходник: `sales/notification_views.py:37`.

Декораторы: `require_POST`; `never_cache`; `permission_required_all('sales.view_sales', 'yandex_market.manage_orders')`.

## `/crm/sales/<int:pk>/status/`

Имя: `sales:inline_status`.

Обработчик: `sales.views.sale_inline_status`.

Исходник: `sales/views.py:217`.

Декораторы: `require_POST`; `permission_required_any('sales.view_sales')`.

## `/crm/sales/<int:pk>/market-action/`

Имя: `sales:market_action`.

Обработчик: `sales.market_views.sale_market_action`.

Исходник: `sales/market_views.py:33`.

Декораторы: `require_POST`; `permission_required_any('sales.view_sales', 'sales.view_sale_detail')`; `permission_required_any('yandex_market.manage_orders')`.

## `/crm/sales/market-scan/`

Имя: `sales:market_scan`.

Обработчик: `sales.market_views.sale_market_scan`.

Исходник: `sales/market_views.py:114`.

Декораторы: `require_POST`; `never_cache`; `permission_required_any('sales.view_sales')`; `permission_required_any('yandex_market.print_labels')`; `permission_required_any('yandex_market.manage_orders')`.

## `/crm/sales/<int:pk>/market-print/`

Имя: `sales:market_print`.

Обработчик: `sales.market_views.sale_market_print`.

Исходник: `sales/market_views.py:131`.

Декораторы: `require_POST`; `never_cache`; `permission_required_any('sales.view_sales', 'sales.view_sale_detail')`; `permission_required_any('yandex_market.print_labels')`.

## `/crm/sales/market-print/<uuid:request_id>/`

Имя: `sales:market_print_status`.

Обработчик: `sales.market_views.sale_market_print_status`.

Исходник: `sales/market_views.py:146`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('sales.view_sales', 'sales.view_sale_detail')`; `permission_required_any('yandex_market.print_labels')`.

## `/crm/sales/market-print/<uuid:request_id>/resolve/`

Имя: `sales:print_resolve`.

Обработчик: `sales.market_views.print_resolve`.

Исходник: `sales/market_views.py:155`.

Декораторы: `require_POST`; `permission_required_any('yandex_market.print_labels')`.

## `/crm/sales/<int:pk>/market-label/`

Имя: `sales:market_label`.

Обработчик: `sales.market_views.sale_market_label`.

Исходник: `sales/market_views.py:58`.

Декораторы: `require_POST`; `never_cache`; `permission_required_any('sales.view_sales', 'sales.view_sale_detail')`; `permission_required_any('yandex_market.print_labels')`.

## `/crm/sales/<int:pk>/market-label/<int:document_id>/`

Имя: `sales:market_label_status`.

Обработчик: `sales.market_views.sale_market_label_status`.

Исходник: `sales/market_views.py:86`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('sales.view_sales', 'sales.view_sale_detail')`; `permission_required_any('yandex_market.print_labels')`.

## `/crm/sales/new/`

Имя: `sales:create`.

Обработчик: `sales.views.sale_create`.

Исходник: `sales/views.py:257`.

Декораторы: `permission_required_any('sales.create_sale')`.

Прямые шаблоны: `sales/create.html`.

## `/crm/sales/new/import-wholesale/`

Имя: `sales:import_wholesale`.

Обработчик: `sales.views.sale_wholesale_import`.

Исходник: `sales/views.py:343`.

Декораторы: `permission_required_all('sales.create_sale', 'sales.import_wholesale_price')`.

Прямые шаблоны: `sales/import_wholesale.html`.

## `/crm/sales/<int:pk>/`

Имя: `sales:detail`.

Обработчик: `sales.views.sale_detail`.

Исходник: `sales/views.py:375`.

Декораторы: `permission_required_any('sales.view_sale_detail')`.

Прямые шаблоны: `sales/detail.html`.

## `/crm/sales/<int:pk>/invoice/`

Имя: `sales:invoice`.

Обработчик: `sales.views.sale_invoice`.

Исходник: `sales/views.py:456`.

Декораторы: `require_GET`; `permission_required_any('sales.view_sale_detail')`.

## `/crm/sales/<int:pk>/edit/`

Имя: `sales:edit`.

Обработчик: `sales.views.sale_edit`.

Исходник: `sales/views.py:474`.

Декораторы: `permission_required_any('sales.edit_unpaid_postpay_sale')`.

Прямые шаблоны: `sales/edit.html`.

## `/crm/sales/<int:pk>/advance/`

Имя: `sales:advance`.

Обработчик: `sales.views.sale_advance`.

Исходник: `sales/views.py:530`.

Декораторы: `require_POST`; `permission_required_any('sales.advance_order_status')`.

## `/crm/sales/<int:pk>/payment-method/`

Имя: `sales:payment_method`.

Обработчик: `sales.views.sale_payment_method`.

Исходник: `sales/views.py:543`.

Декораторы: `require_POST`; `permission_required_any('sales.mark_sale_paid')`.

## `/crm/sales/<int:pk>/mark-paid/`

Имя: `sales:mark_paid`.

Обработчик: `sales.views.sale_mark_paid`.

Исходник: `sales/views.py:556`.

Декораторы: `require_POST`; `permission_required_any('sales.mark_sale_paid')`.

## `/crm/sales/<int:pk>/note/`

Имя: `sales:note_update`.

Обработчик: `sales.views.sale_note_update`.

Исходник: `sales/views.py:583`.

Декораторы: `require_POST`; `permission_required_any('sales.change_sale')`.

## `/crm/sales/<int:pk>/cancel/`

Имя: `sales:cancel`.

Обработчик: `sales.views.sale_cancel`.

Исходник: `sales/views.py:598`.

Декораторы: `require_POST`; `permission_required_any('sales.cancel_sale')`.

## `/crm/statistics/`

Имя: `statistics:index`.

Обработчик: `sales.statistics_views.statistics_index`.

Исходник: `sales/statistics_views.py:28`.

Декораторы: `permission_required_any('sales.view_sales_statistics')`.

Прямые шаблоны: `sales/statistics.html`.

## `/crm/statistics/export/`

Имя: `statistics:export`.

Обработчик: `sales.statistics_views.statistics_export`.

Исходник: `sales/statistics_views.py:51`.

Декораторы: `permission_required_all('sales.view_sales_statistics', 'sales.export_sales_statistics')`.

## `/crm/orders/customs/rules/`

Имя: `orders:customs_rules`.

Обработчик: `orders.customs_views.rules`.

Исходник: `orders/customs_views.py:111`.

Декораторы: `never_cache`; `require_http_methods(['GET', 'POST'])`; `permission_required_all('orders.view_customs_manifest', 'orders.manage_customs_rules')`.

Прямые шаблоны: `orders/customs_rules.html`.

## `/crm/orders/customs/rules/<int:pk>/`

Имя: `orders:customs_rule_edit`.

Обработчик: `orders.customs_views.rules`.

Исходник: `orders/customs_views.py:111`.

Декораторы: `never_cache`; `require_http_methods(['GET', 'POST'])`; `permission_required_all('orders.view_customs_manifest', 'orders.manage_customs_rules')`.

Прямые шаблоны: `orders/customs_rules.html`.

## `/crm/orders/customs/files/<uuid:pk>/`

Имя: `orders:customs_download`.

Обработчик: `orders.customs_views.download`.

Исходник: `orders/customs_views.py:95`.

Декораторы: `never_cache`; `require_GET`; `permission_required_all('orders.view_customs_manifest', 'orders.download_customs_manifest')`.

## `/crm/orders/trips/<int:pk>/customs/`

Имя: `orders:customs`.

Обработчик: `orders.customs_views.editor`.

Исходник: `orders/customs_views.py:33`.

Декораторы: `never_cache`; `require_http_methods(['GET', 'POST'])`; `permission_required_all('orders.view_customs_manifest')`.

Прямые шаблоны: `orders/customs.html`.

## `/crm/orders/trips/new/`

Имя: `orders:trip_empty_create`.

Обработчик: `orders.trip_views.trip_empty_create`.

Исходник: `orders/trip_views.py:34`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_all(*MANAGE_PERMISSIONS)`.

Прямые шаблоны: `orders/trip_empty_create.html`.

## `/crm/orders/trips/<int:pk>/orders/add/`

Имя: `orders:trip_add_orders`.

Обработчик: `orders.trip_views.trip_add_orders`.

Исходник: `orders/trip_views.py:49`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_all(*MANAGE_PERMISSIONS)`.

Прямые шаблоны: `orders/trip_add_orders.html`.

## `/crm/orders/trips/<int:pk>/arrival/`

Имя: `orders:trip_arrival`.

Обработчик: `orders.arrival_views.update_arrival`.

Исходник: `orders/arrival_views.py:47`.

Декораторы: `require_POST`; `permission_required_any('orders.generate_supplier_orders')`.

## `/crm/orders/trips/<int:pk>/finalization/`

Имя: `orders:arrival_finalization`.

Обработчик: `orders.arrival_views.finalization`.

Исходник: `orders/arrival_views.py:238`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_any('supplies.finalize_supply')`.

Прямые шаблоны: `orders/arrival_finalization.html`.

## `/crm/orders/trips/<int:pk>/finalization/auto/`

Имя: `orders:arrival_finalization_auto`.

Обработчик: `orders.arrival_views.finalization_auto`.

Исходник: `orders/arrival_views.py:263`.

Декораторы: `require_POST`; `permission_required_any('supplies.finalize_supply')`.

## `/crm/orders/trip-supplies/<int:pk>/post/`

Имя: `orders:arrival_supply_post`.

Обработчик: `orders.arrival_views.post_supply`.

Исходник: `orders/arrival_views.py:282`.

Декораторы: `require_POST`; `permission_required_any('supplies.add_supply')`.

## `/crm/orders/<int:pk>/receipt/`

Имя: `orders:arrival_receipt`.

Обработчик: `orders.arrival_views.receipt`.

Исходник: `orders/arrival_views.py:108`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_any('orders.view_order_detail')`.

Прямые шаблоны: `orders/arrival_receipt.html`.

## `/crm/orders/<int:pk>/operation/`

Имя: `orders:operation_prepare`.

Обработчик: `orders.fulfillment_views.prepare`.

Исходник: `orders/fulfillment_views.py:58`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_any('orders.view_order_detail')`.

## `/crm/orders/trips/<int:pk>/additional/`

Имя: `orders:trip_addition`.

Обработчик: `orders.trip_addition_views.addition`.

Исходник: `orders/trip_addition_views.py:92`.

Декораторы: `never_cache`; `permission_required_all(*PERMISSIONS)`.

Прямые шаблоны: `orders/trip_addition.html`.

## `/crm/orders/trips/<int:pk>/additional/search/`

Имя: `orders:trip_addition_search`.

Обработчик: `orders.trip_addition_views.product_search`.

Исходник: `orders/trip_addition_views.py:76`.

Декораторы: `never_cache`; `permission_required_all(*PERMISSIONS)`.

## `/crm/orders/trips/<int:pk>/additional/calculation/`

Имя: `orders:trip_addition_calculation`.

Обработчик: `orders.trip_addition_views.calculation`.

Исходник: `orders/trip_addition_views.py:53`.

Декораторы: `never_cache`; `require_POST`; `permission_required_all(*PERMISSIONS)`.

## `/crm/orders/`

Имя: `orders:list`.

Обработчик: `orders.views.order_list`.

Исходник: `orders/views.py:80`.

Декораторы: `require_GET`; `permission_required_any('orders.view_orders')`.

Прямые шаблоны: `orders/list.html`.

## `/crm/orders/new/`

Имя: `orders:upload`.

Обработчик: `orders.views.order_upload`.

Исходник: `orders/views.py:131`.

Декораторы: `permission_required_any('orders.create_order')`.

Прямые шаблоны: `orders/upload.html`.

## `/crm/orders/new/stock/`

Имя: `orders:stock_create`.

Обработчик: `orders.stock_order_views.stock_order_create`.

Исходник: `orders/stock_order_views.py:20`.

Декораторы: `never_cache`; `require_http_methods(['GET', 'POST'])`; `permission_required_all('orders.create_order', 'price.view_supplier_prices')`.

Прямые шаблоны: `orders/stock_create.html`.

## `/crm/orders/trips/<int:trip_pk>/stock/new/`

Имя: `orders:trip_stock_create`.

Обработчик: `orders.stock_order_views.stock_order_create`.

Исходник: `orders/stock_order_views.py:20`.

Декораторы: `never_cache`; `require_http_methods(['GET', 'POST'])`; `permission_required_all('orders.create_order', 'price.view_supplier_prices')`.

Прямые шаблоны: `orders/stock_create.html`.

## `/crm/orders/new/preview/`

Имя: `orders:preview`.

Обработчик: `orders.views.order_preview`.

Исходник: `orders/views.py:203`.

Декораторы: `permission_required_any('orders.create_order')`.

Прямые шаблоны: `orders/preview.html`.

## `/crm/orders/<int:pk>/`

Имя: `orders:detail`.

Обработчик: `orders.views.order_detail`.

Исходник: `orders/views.py:268`.

Декораторы: `require_GET`; `permission_required_any('orders.view_order_detail')`.

Прямые шаблоны: `orders/detail.html`.

## `/crm/orders/<int:pk>/delete/`

Имя: `orders:delete_unassigned`.

Обработчик: `orders.views.order_delete_unassigned`.

Исходник: `orders/views.py:343`.

Декораторы: `require_POST`; `permission_required_any('orders.edit_created_order')`.

## `/crm/orders/<int:pk>/export/`

Имя: `orders:export`.

Обработчик: `orders.views.order_export`.

Исходник: `orders/views.py:156`.

Декораторы: `never_cache`; `require_GET`; `permission_required_any('orders.view_order_detail')`.

## `/crm/orders/<int:pk>/export/suppliers/`

Имя: `orders:export_suppliers`.

Обработчик: `orders.views.order_suppliers_export`.

Исходник: `orders/views.py:173`.

Декораторы: `never_cache`; `require_GET`; `permission_required_all('orders.view_order_detail', 'price.view_supplier_prices')`.

## `/crm/orders/<int:pk>/edit/`

Имя: `orders:edit`.

Обработчик: `orders.views.order_edit`.

Исходник: `orders/views.py:355`.

Декораторы: `permission_required_any('orders.edit_created_order')`.

Прямые шаблоны: `orders/edit.html`.

## `/crm/orders/<int:pk>/items/add/`

Имя: `orders:add_items`.

Обработчик: `orders.views.order_add_items`.

Исходник: `orders/views.py:410`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_any('orders.edit_created_order')`.

Прямые шаблоны: `orders/add_items.html`.

## `/crm/orders/<int:pk>/catalog-additions/search/`

Имя: `orders:order_addition_search`.

Обработчик: `orders.order_addition_views.product_search`.

Исходник: `orders/order_addition_views.py:45`.

Декораторы: `require_GET`; `permission_required_all('orders.edit_created_order', 'price.view_supplier_prices', 'partners.view_supplier_details')`.

## `/crm/orders/<int:pk>/catalog-additions/`

Имя: `orders:add_catalog_items`.

Обработчик: `orders.order_addition_views.add_catalog_items`.

Исходник: `orders/order_addition_views.py:63`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_all('orders.edit_created_order', 'price.view_supplier_prices', 'partners.view_supplier_details')`.

Прямые шаблоны: `orders/add_catalog_items.html`.

## `/crm/orders/<int:pk>/trip/`

Имя: `orders:assign_trip`.

Обработчик: `orders.trip_views.order_trip_assign`.

Исходник: `orders/trip_views.py:89`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `permission_required_all(*MANAGE_PERMISSIONS)`.

Прямые шаблоны: `orders/trip_assign.html`.

## `/crm/orders/<int:pk>/confirm/`

Имя: `orders:confirm`.

Обработчик: `orders.views.order_confirm`.

Исходник: `orders/views.py:451`.

Декораторы: `require_POST`; `permission_required_any('orders.confirm_order')`.

## `/crm/orders/<int:pk>/receiving/`

Имя: `orders:start_receiving`.

Обработчик: `orders.views.order_start_receiving`.

Исходник: `orders/views.py:473`.

Декораторы: `require_POST`; `permission_required_any('orders.start_receiving')`.

## `/crm/orders/<int:pk>/adjust/`

Имя: `orders:adjust`.

Обработчик: `orders.views.order_adjust`.

Исходник: `orders/views.py:489`.

Декораторы: `permission_required_any('orders.edit_receiving_order')`.

Прямые шаблоны: `orders/adjust.html`.

## `/crm/orders/<int:pk>/complete/`

Имя: `orders:complete`.

Обработчик: `orders.views.order_complete`.

Исходник: `orders/views.py:513`.

Декораторы: `require_POST`; `permission_required_any('orders.complete_order')`.

## `/crm/orders/supplier-batches/create/`

Имя: `orders:supplier_batch_create`.

Обработчик: `orders.views.supplier_batch_create`.

Исходник: `orders/views.py:539`.

Декораторы: `require_POST`; `permission_required_all('orders.generate_supplier_orders', 'partners.view_supplier_details', 'orders.edit_created_order', 'price.view_supplier_prices')`.

## `/crm/orders/supplier-batches/<int:pk>/`

Имя: `orders:supplier_batch_detail`.

Обработчик: `orders.views.supplier_batch_detail`.

Исходник: `orders/views.py:546`.

Декораторы: `require_GET`; `permission_required_all('orders.generate_supplier_orders', 'partners.view_supplier_details')`.

Прямые шаблоны: `orders/supplier_batch_detail.html`.

## `/crm/orders/trips/create/`

Имя: `orders:trip_create`.

Обработчик: `orders.trip_views.trip_create`.

Исходник: `orders/trip_views.py:76`.

Декораторы: `require_POST`; `permission_required_all(*MANAGE_PERMISSIONS)`.

## `/crm/orders/trips/<int:pk>/`

Имя: `orders:trip_detail`.

Обработчик: `orders.trip_views.trip_detail`.

Исходник: `orders/trip_views.py:116`.

Декораторы: `require_GET`; `permission_required_all(*VIEW_PERMISSIONS)`.

Прямые шаблоны: `orders/trip_detail.html`.

## `/crm/orders/trips/<int:pk>/suppliers/<int:supplier_pk>/invoice/`

Имя: `orders:trip_invoice_update`.

Обработчик: `orders.trip_invoice_views.invoice_update`.

Исходник: `orders/trip_invoice_views.py:13`.

Декораторы: `require_POST`; `never_cache`; `permission_required_all(*MANAGE_PERMISSIONS)`.

## `/crm/orders/trips/<int:pk>/export/`

Имя: `orders:trip_full_export`.

Обработчик: `orders.trip_views.trip_full_export`.

Исходник: `orders/trip_views.py:220`.

Декораторы: `never_cache`; `require_GET`; `permission_required_all(*VIEW_PERMISSIONS, 'price.view_supplier_prices')`.

## `/crm/orders/trips/<int:pk>/lines/<int:line_pk>/`

Имя: `orders:trip_line_update`.

Обработчик: `orders.trip_views.trip_line_update`.

Исходник: `orders/trip_views.py:198`.

Декораторы: `require_POST`; `permission_required_all(*MANAGE_PERMISSIONS)`.

## `/crm/orders/trips/<int:pk>/lines/<int:line_pk>/price/preview/`

Имя: `orders:trip_price_preview`.

Обработчик: `orders.trip_price_views.preview`.

Исходник: `orders/trip_price_views.py:35`.

Декораторы: `require_POST`; `never_cache`; `permission_required_all(*MANAGE_PERMISSIONS)`.

## `/crm/orders/trips/<int:pk>/lines/<int:line_pk>/price/`

Имя: `orders:trip_price_update`.

Обработчик: `orders.trip_price_views.update`.

Исходник: `orders/trip_price_views.py:42`.

Декораторы: `require_POST`; `never_cache`; `permission_required_all(*MANAGE_PERMISSIONS)`.

## `/crm/orders/trips/<int:pk>/suppliers/<int:supplier_pk>/export/`

Имя: `orders:trip_export`.

Обработчик: `orders.trip_views.trip_export`.

Исходник: `orders/trip_views.py:236`.

Декораторы: `never_cache`; `require_GET`; `permission_required_all(*VIEW_PERMISSIONS)`.

## `/crm/cash/<int:warehouse_pk>/`

Имя: `cash:register`.

Обработчик: `cash.views.register_detail`.

Исходник: `cash/views.py:42`.

Декораторы: `permission_required_any('cash.view_cash_register', 'cash.view_cash_history', 'cash.view_safe')`.

Прямые шаблоны: `cash/register.html`.

## `/crm/cash/<int:warehouse_pk>/deposit/`

Имя: `cash:deposit`.

Обработчик: `cash.views.deposit`.

Исходник: `cash/views.py:116`.

Декораторы: `permission_required_any('cash.deposit_cash')`.

## `/crm/cash/<int:warehouse_pk>/collect/`

Имя: `cash:collect`.

Обработчик: `cash.views.collect`.

Исходник: `cash/views.py:123`.

Декораторы: `permission_required_any('cash.collect_cash')`.

## `/crm/cash/<int:warehouse_pk>/safe/deposit/`

Имя: `cash:safe_deposit`.

Обработчик: `cash.views.safe_deposit`.

Исходник: `cash/views.py:130`.

Декораторы: `permission_required_any('cash.deposit_safe')`.

## `/crm/cash/<int:warehouse_pk>/safe/collect/`

Имя: `cash:safe_collect`.

Обработчик: `cash.views.safe_collect`.

Исходник: `cash/views.py:139`.

Декораторы: `permission_required_any('cash.collect_safe')`.

## `/crm/cash/<int:warehouse_pk>/transfer/cash-to-safe/`

Имя: `cash:cash_to_safe`.

Обработчик: `cash.views.cash_to_safe`.

Исходник: `cash/views.py:148`.

Декораторы: `permission_required_any('cash.transfer_cash_to_safe')`.

## `/crm/cash/<int:warehouse_pk>/transfer/safe-to-cash/`

Имя: `cash:safe_to_cash`.

Обработчик: `cash.views.safe_to_cash`.

Исходник: `cash/views.py:157`.

Декораторы: `permission_required_any('cash.transfer_safe_to_cash')`.

## `/crm/creditors/`

Имя: `creditors:list`.

Обработчик: `creditors.views.creditor_list`.

Исходник: `creditors/views.py:21`.

Декораторы: `permission_required_any('creditors.view_creditors')`.

Прямые шаблоны: `creditors/list.html`.

## `/crm/creditors/operations/<int:pk>/`

Имя: `creditors:operation`.

Обработчик: `creditors.views.creditor_operation`.

Исходник: `creditors/views.py:62`.

Декораторы: `permission_required_all('creditors.view_creditors', 'creditors.view_history')`; `require_GET`.

Прямые шаблоны: `creditors/operation_detail.html`.

## `/crm/creditors/prepayment-operations/<int:pk>/`

Имя: `creditors:prepayment_operation`.

Обработчик: `creditors.views.creditor_operation`.

Исходник: `creditors/views.py:62`.

Декораторы: `permission_required_all('creditors.view_creditors', 'creditors.view_history')`; `require_GET`.

Прямые шаблоны: `creditors/operation_detail.html`.

## `/crm/creditors/new/`

Имя: `creditors:create`.

Обработчик: `creditors.views.creditor_create`.

Исходник: `creditors/views.py:37`.

Декораторы: `permission_required_any('creditors.add_creditor')`.

Прямые шаблоны: `creditors/form.html`.

## `/crm/creditors/<int:pk>/`

Имя: `creditors:detail`.

Обработчик: `creditors.views.creditor_detail`.

Исходник: `creditors/views.py:48`.

Декораторы: `permission_required_any('creditors.view_creditors')`.

Прямые шаблоны: `creditors/detail.html`.

## `/crm/creditors/<int:pk>/edit/`

Имя: `creditors:edit`.

Обработчик: `creditors.views.creditor_edit`.

Исходник: `creditors/views.py:89`.

Декораторы: `permission_required_any('creditors.change_creditor')`.

Прямые шаблоны: `creditors/form.html`.

## `/crm/creditors/<int:pk>/debt/`

Имя: `creditors:debt`.

Обработчик: `creditors.views.creditor_debt`.

Исходник: `creditors/views.py:107`.

Декораторы: `permission_required_any('creditors.change_debt')`.

Прямые шаблоны: `creditors/debt.html`.

## `/crm/creditors/<int:pk>/prepayment/`

Имя: `creditors:prepayment`.

Обработчик: `creditors.views.creditor_prepayment`.

Исходник: `creditors/views.py:130`.

Декораторы: `permission_required_any('creditors.change_debt')`.

Прямые шаблоны: `creditors/prepayment.html`.

## `/crm/creditors/<int:pk>/prepayment/transfer/`

Имя: `creditors:prepayment_transfer`.

Обработчик: `creditors.views.creditor_prepayment`.

Исходник: `creditors/views.py:130`.

Декораторы: `permission_required_any('creditors.change_debt')`.

Прямые шаблоны: `creditors/prepayment.html`.

## `/crm/nomenclature/`

Имя: `nomenclature:list`.

Обработчик: `catalog.nomenclature_views.nomenclature_list`.

Исходник: `catalog/nomenclature_views.py:65`.

Декораторы: `permission_required_any('catalog.view_nomenclature')`.

Прямые шаблоны: `nomenclature/list.html`.

## `/crm/nomenclature/cd/`

Имя: `nomenclature:cd_list`.

Обработчик: `catalog.nomenclature_views.nomenclature_list`.

Исходник: `catalog/nomenclature_views.py:65`.

Декораторы: `permission_required_any('catalog.view_nomenclature')`.

Прямые шаблоны: `nomenclature/list.html`.

## `/crm/nomenclature/tech/`

Имя: `nomenclature:tech_list`.

Обработчик: `catalog.nomenclature_views.nomenclature_list`.

Исходник: `catalog/nomenclature_views.py:65`.

Декораторы: `permission_required_any('catalog.view_nomenclature')`.

Прямые шаблоны: `nomenclature/list.html`.

## `/crm/nomenclature/new/`

Имя: `nomenclature:create`.

Обработчик: `catalog.nomenclature_views.product_create`.

Исходник: `catalog/nomenclature_views.py:174`.

Декораторы: `permission_required_any('catalog.add_cd', 'catalog.add_tech')`.

Прямые шаблоны: `nomenclature/create.html`.

## `/crm/nomenclature/bulk-delete/`

Имя: `nomenclature:bulk_delete`.

Обработчик: `catalog.nomenclature_views.product_bulk_delete`.

Исходник: `catalog/nomenclature_views.py:140`.

Декораторы: `require_POST`; `permission_required_any('catalog.view_nomenclature')`; `permission_required_any('catalog.delete_cd', 'catalog.delete_tech')`.

## `/crm/nomenclature/cd/<int:pk>/`

Имя: `nomenclature:cd_detail`.

Обработчик: `catalog.nomenclature_views.cd_detail`.

Исходник: `catalog/nomenclature_views.py:422`.

## `/crm/nomenclature/tech/<int:pk>/`

Имя: `nomenclature:tech_detail`.

Обработчик: `catalog.nomenclature_views.tech_detail`.

Исходник: `catalog/nomenclature_views.py:434`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/media/title/`

Имя: `nomenclature:product_title_image`.

Обработчик: `catalog.nomenclature_views.product_title_image`.

Исходник: `catalog/nomenclature_views.py:480`.

Декораторы: `require_GET`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/media/title/upload/`

Имя: `nomenclature:product_title_upload`.

Обработчик: `catalog.nomenclature_views.product_title_upload`.

Исходник: `catalog/nomenclature_views.py:513`.

Декораторы: `require_POST`; `permission_required_any('catalog.view_nomenclature')`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/media/title/delete/`

Имя: `nomenclature:product_title_delete`.

Обработчик: `catalog.nomenclature_views.product_title_delete`.

Исходник: `catalog/nomenclature_views.py:533`.

Декораторы: `require_POST`; `permission_required_any('catalog.view_nomenclature')`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/media/images/upload/`

Имя: `nomenclature:product_gallery_upload`.

Обработчик: `catalog.nomenclature_views.product_gallery_upload`.

Исходник: `catalog/nomenclature_views.py:550`.

Декораторы: `require_POST`; `permission_required_any('catalog.view_nomenclature')`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/media/images/<int:image_id>/`

Имя: `nomenclature:product_gallery_image`.

Обработчик: `catalog.nomenclature_views.product_gallery_image`.

Исходник: `catalog/nomenclature_views.py:495`.

Декораторы: `require_GET`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/media/images/<int:image_id>/delete/`

Имя: `nomenclature:product_gallery_delete`.

Обработчик: `catalog.nomenclature_views.product_gallery_delete`.

Исходник: `catalog/nomenclature_views.py:571`.

Декораторы: `require_POST`; `permission_required_any('catalog.view_nomenclature')`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/delete/`

Имя: `nomenclature:product_delete`.

Обработчик: `catalog.nomenclature_views.product_delete`.

Исходник: `catalog/nomenclature_views.py:591`.

Декораторы: `require_POST`; `permission_required_any('catalog.view_nomenclature')`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/barcode/generate/`

Имя: `nomenclature:barcode_generate`.

Обработчик: `catalog.nomenclature_views.barcode_generate`.

Исходник: `catalog/nomenclature_views.py:616`.

Декораторы: `require_POST`; `permission_required_any('catalog.change_cd_barcode', 'catalog.change_tech_barcode')`.

## `/crm/nomenclature/barcode/<int:barcode_id>/print/`

Имя: `nomenclature:barcode_print`.

Обработчик: `catalog.nomenclature_views.barcode_print`.

Исходник: `catalog/nomenclature_views.py:635`.

Декораторы: `require_GET`; `permission_required_any('catalog.view_nomenclature')`.

Прямые шаблоны: `nomenclature/barcode_print.html`.

## `/crm/nomenclature/<str:product_kind>/<int:pk>/barcode/print/`

Имя: `nomenclature:barcode_print`.

Обработчик: `catalog.nomenclature_views.barcode_print_legacy`.

Исходник: `catalog/nomenclature_views.py:648`.

Декораторы: `require_GET`; `permission_required_any('catalog.view_nomenclature')`.

Прямые шаблоны: `nomenclature/barcode_print.html`.

## `/crm/integrations/yandex/disk-preview/<str:token>/`

Имя: `yandex_market:disk_preview`.

Обработчик: `yandex_market.draft_views.disk_preview`.

Исходник: `yandex_market/draft_views.py:271`.

Декораторы: `guarded`; `require_GET`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/save/`

Имя: `yandex_market:draft_save`.

Обработчик: `yandex_market.draft_views.save`.

Исходник: `yandex_market/draft_views.py:123`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/category/`

Имя: `yandex_market:draft_category`.

Обработчик: `yandex_market.draft_views.category`.

Исходник: `yandex_market/draft_views.py:168`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/categories/`

Имя: `yandex_market:draft_categories`.

Обработчик: `yandex_market.draft_views.categories`.

Исходник: `yandex_market/draft_views.py:190`.

Декораторы: `guarded`.

Прямые шаблоны: `yandex_market/draft_categories.html`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/images/`

Имя: `yandex_market:draft_images`.

Обработчик: `yandex_market.draft_views.images`.

Исходник: `yandex_market/draft_views.py:215`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/disk/`

Имя: `yandex_market:draft_disk_images`.

Обработчик: `yandex_market.draft_views.disk_images`.

Исходник: `yandex_market/draft_views.py:141`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/drafts/images/<int:image_id>/`

Имя: `yandex_market:draft_image`.

Обработчик: `yandex_market.draft_views.image`.

Исходник: `yandex_market/draft_views.py:260`.

Декораторы: `guarded`; `require_GET`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/export/`

Имя: `yandex_market:draft_export`.

Обработчик: `yandex_market.draft_views.export`.

Исходник: `yandex_market/draft_views.py:291`.

Декораторы: `guarded`; `require_http_methods(['GET', 'POST'])`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/import/`

Имя: `yandex_market:draft_upload`.

Обработчик: `yandex_market.draft_views.upload`.

Исходник: `yandex_market/draft_views.py:316`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/drafts/imports/<uuid:import_id>/`

Имя: `yandex_market:draft_import`.

Обработчик: `yandex_market.draft_views.review`.

Исходник: `yandex_market/draft_views.py:348`.

Декораторы: `guarded`.

Прямые шаблоны: `yandex_market/draft_import.html`.

## `/crm/integrations/yandex/drafts/imports/<uuid:import_id>/images/<int:index>/`

Имя: `yandex_market:draft_import_image`.

Обработчик: `yandex_market.draft_views.review_image`.

Исходник: `yandex_market/draft_views.py:387`.

Декораторы: `guarded`; `require_GET`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/check/`

Имя: `yandex_market:draft_check`.

Обработчик: `yandex_market.draft_views.check`.

Исходник: `yandex_market/draft_views.py:400`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/publish/`

Имя: `yandex_market:draft_publish`.

Обработчик: `yandex_market.draft_views.publish`.

Исходник: `yandex_market/draft_views.py:408`.

Декораторы: `guarded`; `require_POST`.

Прямые шаблоны: `yandex_market/draft_publish.html`.

## `/crm/integrations/yandex/drafts/<str:kind>/<int:pk>/<int:integration_id>/status/`

Имя: `yandex_market:draft_status`.

Обработчик: `yandex_market.draft_views.status`.

Исходник: `yandex_market/draft_views.py:442`.

Декораторы: `guarded`; `require_POST`.

## `/crm/integrations/yandex/`

Имя: `yandex_market:dashboard`.

Обработчик: `yandex_market.views.dashboard`.

Исходник: `yandex_market/views.py:65`.

Декораторы: `access()`.

Прямые шаблоны: `yandex_market/dashboard.html`.

## `/crm/integrations/yandex/settings/new/`

Имя: `yandex_market:settings_new`.

Обработчик: `yandex_market.views.settings_view`.

Исходник: `yandex_market/views.py:129`.

Декораторы: `access('manage_settings')`; `sensitive_post_parameters('new_api_key')`.

Прямые шаблоны: `yandex_market/settings.html`.

## `/crm/integrations/yandex/settings/<int:pk>/`

Имя: `yandex_market:settings`.

Обработчик: `yandex_market.views.settings_view`.

Исходник: `yandex_market/views.py:129`.

Декораторы: `access('manage_settings')`; `sensitive_post_parameters('new_api_key')`.

Прямые шаблоны: `yandex_market/settings.html`.

## `/crm/integrations/yandex/settings/<int:pk>/pricing/`

Имя: `yandex_market:pricing_settings`.

Обработчик: `yandex_market.pricing_views.settings_view`.

Исходник: `yandex_market/pricing_views.py:14`.

Декораторы: `access('manage_settings')`.

Прямые шаблоны: `yandex_market/pricing_settings.html`.

## `/crm/integrations/yandex/settings/<int:pk>/disk/`

Имя: `yandex_market:disk_settings`.

Обработчик: `yandex_market.disk_views.settings_view`.

Исходник: `yandex_market/disk_views.py:81`.

Декораторы: `never_cache`; `sensitive_post_parameters('code', 'token')`; `access('manage_settings')`; `require_http_methods(['GET', 'POST'])`.

Прямые шаблоны: `yandex_market/disk_settings.html`.

## `/crm/integrations/yandex/settings/<int:pk>/check/`

Имя: `yandex_market:check`.

Обработчик: `yandex_market.views.check`.

Исходник: `yandex_market/views.py:179`.

Декораторы: `access('manage_settings', post=True)`.

## `/crm/integrations/yandex/sync/<int:pk>/`

Имя: `yandex_market:sync`.

Обработчик: `yandex_market.views.synchronize`.

Исходник: `yandex_market/views.py:188`.

Декораторы: `access('retry_sync', post=True)`.

## `/crm/integrations/yandex/offers/<int:pk>/bind/`

Имя: `yandex_market:bind`.

Обработчик: `yandex_market.views.bind`.

Исходник: `yandex_market/views.py:201`.

Декораторы: `access('bind_offer')`.

Прямые шаблоны: `yandex_market/bind.html`.

## `/crm/integrations/yandex/offers/new/`

Имя: `yandex_market:new_offer`.

Обработчик: `yandex_market.views.new_offer`.

Исходник: `yandex_market/views.py:245`.

Декораторы: `access('bind_offer', post=True)`.

## `/crm/integrations/yandex/products/<int:pk>/`

Имя: `yandex_market:connection`.

Обработчик: `yandex_market.views.connection_detail`.

Исходник: `yandex_market/views.py:258`.

Декораторы: `access()`.

Прямые шаблоны: `yandex_market/connection.html`.

## `/crm/integrations/yandex/products/<int:pk>/categories/`

Имя: `yandex_market:categories`.

Обработчик: `yandex_market.views.categories`.

Исходник: `yandex_market/views.py:153`.

Декораторы: `access('edit_content')`.

Прямые шаблоны: `yandex_market/categories.html`.

## `/crm/integrations/yandex/products/<int:pk>/action/`

Имя: `yandex_market:content_action`.

Обработчик: `yandex_market.views.content_action`.

Исходник: `yandex_market/views.py:297`.

Декораторы: `access('edit_content', post=True)`.

## `/crm/integrations/yandex/products/<int:pk>/unlink/`

Имя: `yandex_market:unlink`.

Обработчик: `yandex_market.views.unlink`.

Исходник: `yandex_market/views.py:388`.

Декораторы: `access('rebind_offer', post=True)`.

## `/crm/integrations/yandex/orders/<int:pk>/`

Имя: `yandex_market:order`.

Обработчик: `yandex_market.views.order_detail`.

Исходник: `yandex_market/views.py:396`.

Декораторы: `access()`.

Прямые шаблоны: `yandex_market/order.html`.

## `/crm/integrations/yandex/orders/<int:pk>/action/`

Имя: `yandex_market:order_action`.

Обработчик: `yandex_market.views.order_action`.

Исходник: `yandex_market/views.py:403`.

Декораторы: `access('manage_orders', post=True)`.

## `/crm/integrations/yandex/returns/<int:pk>/accept/`

Имя: `yandex_market:return_accept`.

Обработчик: `yandex_market.views.return_accept`.

Исходник: `yandex_market/views.py:419`.

Декораторы: `access('accept_return', post=True)`.

## `/crm/integrations/yandex/labels/request/`

Имя: `yandex_market:label_request`.

Обработчик: `yandex_market.views.label_request`.

Исходник: `yandex_market/views.py:429`.

Декораторы: `access('print_labels', post=True)`.

## `/crm/integrations/yandex/labels/<int:pk>/`

Имя: `yandex_market:label`.

Обработчик: `yandex_market.views.label_detail`.

Исходник: `yandex_market/views.py:445`.

Декораторы: `access('print_labels')`.

Прямые шаблоны: `yandex_market/label.html`.

## `/crm/integrations/yandex/labels/<int:pk>/file/`

Имя: `yandex_market:label_file`.

Обработчик: `yandex_market.views.label_file`.

Исходник: `yandex_market/views.py:450`.

Декораторы: `access('print_labels')`.

## `/crm/integrations/yandex/jobs/<int:pk>/retry/`

Имя: `yandex_market:retry`.

Обработчик: `yandex_market.views.retry`.

Исходник: `yandex_market/views.py:476`.

Декораторы: `access('retry_sync', post=True)`.

## `/crm/integrations/yandex/media/<uuid:public_id>/`

Имя: `yandex_market:media`.

Обработчик: `yandex_market.views.public_media`.

Исходник: `yandex_market/views.py:461`.

## `/crm/integrations/yandex/notifications/`

Имя: `yandex_market:notifications`.

Обработчик: `yandex_market.webhooks.notification`.

Исходник: `yandex_market/webhooks.py:35`.

Декораторы: `csrf_exempt`; `require_POST`.

## `/crm/integrations/updates/`

Имя: `integrations:updates`.

Обработчик: `core.update_views.updates`.

Исходник: `core/update_views.py:46`.

Декораторы: `require_http_methods(['GET', 'POST'])`; `never_cache`; `login_required`.

Прямые шаблоны: `core/updates.html`.

## `/crm/integrations/workers/`

Имя: `integrations:workers`.

Обработчик: `integrations.worker_views.workers`.

Исходник: `integrations/worker_views.py:20`.

Декораторы: `login_required`; `never_cache`; `require_GET`.

Прямые шаблоны: `integrations/workers.html`.

## `/crm/integrations/workers/status/`

Имя: `integrations:worker_status`.

Обработчик: `integrations.worker_views.worker_status`.

Исходник: `integrations/worker_views.py:35`.

Декораторы: `login_required`; `never_cache`; `require_GET`.

## `/crm/integrations/workers/restore/`

Имя: `integrations:worker_restore`.

Обработчик: `integrations.worker_views.worker_start`.

Исходник: `integrations/worker_views.py:52`.

Декораторы: `login_required`; `require_POST`.

## `/crm/integrations/workers/<str:service>/start/`

Имя: `integrations:worker_start`.

Обработчик: `integrations.worker_views.worker_start`.

Исходник: `integrations/worker_views.py:52`.

Декораторы: `login_required`; `require_POST`.

## `/crm/integrations/workers/commands/<uuid:pk>/`

Имя: `integrations:worker_command`.

Обработчик: `integrations.worker_views.worker_command`.

Исходник: `integrations/worker_views.py:71`.

Декораторы: `login_required`; `never_cache`; `require_GET`.

## `/crm/integrations/`

Имя: `integrations:api_keys`.

Обработчик: `integrations.views.api_keys`.

Исходник: `integrations/views.py:65`.

Декораторы: `permission_required_any('integrations.view_integrations')`.

Прямые шаблоны: `integrations/api_keys.html`.

## `/crm/integrations/reef/key/`

Имя: `integrations:reef_key_save`.

Обработчик: `integrations.views.reef_key_save`.

Исходник: `integrations/views.py:80`.

Декораторы: `require_POST`; `sensitive_post_parameters('api_key')`; `permission_required_any('integrations.manage_integration_credentials')`.

## `/crm/integrations/reef/check/`

Имя: `integrations:reef_check`.

Обработчик: `integrations.views.reef_connection_check`.

Исходник: `integrations/views.py:93`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_integration_credentials')`.

## `/crm/integrations/credentials/save/`

Имя: `integrations:credentials_save`.

Обработчик: `integrations.views.credentials_save`.

Исходник: `integrations/views.py:139`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_integration_credentials')`.

## `/crm/integrations/credentials/check/`

Имя: `integrations:credentials_check`.

Обработчик: `integrations.views.credentials_check`.

Исходник: `integrations/views.py:155`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_integration_credentials')`.

## `/crm/integrations/google-sheets/settings/`

Имя: `integrations:google_sheets_settings`.

Обработчик: `integrations.views.google_sheets_settings_save`.

Исходник: `integrations/views.py:105`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_integration_credentials')`.

## `/crm/integrations/google-sheets/sync/`

Имя: `integrations:google_sheets_sync`.

Обработчик: `integrations.views.google_sheets_sync`.

Исходник: `integrations/views.py:121`.

Декораторы: `require_POST`; `permission_required_any('integrations.manual_google_sheets_sync')`.

## `/crm/integrations/avito/`

Имя: `integrations:avito`.

Обработчик: `integrations.views.avito_dashboard`.

Исходник: `integrations/views.py:167`.

Декораторы: `permission_required_any('integrations.view_avito_integration')`.

Прямые шаблоны: `integrations/avito_dashboard.html`.

## `/crm/integrations/avito/actions/refresh/`

Имя: `integrations:required_actions_refresh`.

Обработчик: `integrations.views.required_actions_refresh`.

Исходник: `integrations/views.py:211`.

Декораторы: `require_POST`; `permission_required_any('integrations.manual_avito_sync')`.

## `/crm/integrations/avito/actions/count/`

Имя: `integrations:required_actions_count`.

Обработчик: `integrations.views.required_actions_count`.

Исходник: `integrations/views.py:198`.

Декораторы: `require_GET`; `never_cache`; `permission_required_any('integrations.view_avito_integration')`.

## `/crm/integrations/avito/actions/<int:pk>/status/`

Имя: `integrations:required_actions_status`.

Обработчик: `integrations.views.required_actions_status`.

Исходник: `integrations/views.py:235`.

Декораторы: `require_GET`; `permission_required_any('integrations.view_avito_integration')`.

## `/crm/integrations/avito/sync/`

Имя: `integrations:manual_sync`.

Обработчик: `integrations.views.manual_sync`.

Исходник: `integrations/views.py:248`.

Декораторы: `require_POST`; `permission_required_any('integrations.manual_avito_sync')`.

## `/crm/integrations/avito/sync/<int:pk>/status/`

Имя: `integrations:manual_sync_status`.

Обработчик: `integrations.views.manual_sync_status`.

Исходник: `integrations/views.py:269`.

Декораторы: `require_GET`; `permission_required_any('integrations.view_avito_integration')`.

## `/crm/integrations/avito/connections/`

Имя: `integrations:connections`.

Обработчик: `integrations.views.connections`.

Исходник: `integrations/views.py:291`.

Декораторы: `permission_required_any('integrations.view_avito_integration')`.

Прямые шаблоны: `integrations/connections.html`.

## `/crm/integrations/avito/connections/refresh/`

Имя: `integrations:listings_refresh`.

Обработчик: `integrations.views.listings_refresh`.

Исходник: `integrations/views.py:317`.

Декораторы: `require_POST`; `permission_required_any('integrations.manual_avito_sync')`.

## `/crm/integrations/avito/listings/<int:pk>/bind/`

Имя: `integrations:bind`.

Обработчик: `integrations.views.listing_bind`.

Исходник: `integrations/views.py:325`.

Декораторы: `permission_required_any('integrations.bind_avito_listing')`.

Прямые шаблоны: `integrations/bind.html`.

## `/crm/integrations/avito/connections/<int:pk>/rebind/`

Имя: `integrations:rebind`.

Обработчик: `integrations.views.listing_rebind`.

Исходник: `integrations/views.py:344`.

Декораторы: `permission_required_any('integrations.rebind_avito_listing')`.

Прямые шаблоны: `integrations/rebind.html`.

## `/crm/integrations/avito/connections/<int:pk>/unbind/`

Имя: `integrations:unbind`.

Обработчик: `integrations.views.listing_unbind`.

Исходник: `integrations/views.py:365`.

Декораторы: `permission_required_any('integrations.rebind_avito_listing')`; `require_POST`.

## `/crm/integrations/avito/products/<str:product_kind>/<int:pk>/`

Имя: `integrations:product_save`.

Обработчик: `integrations.views.product_profile_save`.

Исходник: `integrations/views.py:398`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_avito_product')`.

Прямые шаблоны: `integrations/product_form_error.html`.

## `/crm/integrations/avito/products/<str:product_kind>/<int:pk>/photos/`

Имя: `integrations:photo_add`.

Обработчик: `integrations.views.product_photo_add`.

Исходник: `integrations/views.py:422`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_avito_product')`.

## `/crm/integrations/avito/products/<str:product_kind>/<int:pk>/photos/<int:photo_id>/`

Имя: `integrations:photo_image`.

Обработчик: `integrations.views.product_photo_image`.

Исходник: `integrations/views.py:440`.

Декораторы: `require_GET`; `permission_required_any('integrations.manage_avito_product')`.

## `/crm/integrations/avito/products/<str:product_kind>/<int:pk>/photos/<int:photo_id>/delete/`

Имя: `integrations:photo_delete`.

Обработчик: `integrations.views.product_photo_delete`.

Исходник: `integrations/views.py:453`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_avito_product')`.

## `/crm/integrations/avito/products/<str:product_kind>/<int:pk>/photos/<int:photo_id>/move/`

Имя: `integrations:photo_move`.

Обработчик: `integrations.views.product_photo_move`.

Исходник: `integrations/views.py:467`.

Декораторы: `require_POST`; `permission_required_any('integrations.manage_avito_product')`.

## `/crm/update-health/`

Имя: `core:update_health`.

Обработчик: `core.update_health.update_health`.

Исходник: `core/update_health.py:11`.

Декораторы: `require_GET`; `never_cache`.

## `/crm/api/exchange-rates/`

Имя: `core:exchange_rates`.

Обработчик: `core.views.exchange_rates`.

Исходник: `core/views.py:15`.

Декораторы: `login_required`; `require_GET`.

## `/crm/`

Имя: `core:home`.

Обработчик: `core.views.home`.

Исходник: `core/views.py:42`.

Декораторы: `login_required`.

Прямые шаблоны: `core/no_access.html`.

## `/crm/integrations/retailer/regenerate/`

Имя: `resource_storefront:retail_regenerate`.

Обработчик: `resource_storefront.retail_views.regenerate`.

Исходник: `resource_storefront/retail_views.py:40`.

Декораторы: `require_POST`; `permission_required_any('resource_storefront.manage_retail_storefront')`.

## `/opt/`

Имя: `resource_storefront:home`.

Обработчик: `resource_storefront.views.home`.

Исходник: `resource_storefront/views.py:123`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/home.html`.

## `/opt/unavailable/`

Имя: `resource_storefront:denied`.

Обработчик: `resource_storefront.views.denied`.

Исходник: `resource_storefront/views.py:88`.

Декораторы: `require_GET`; `never_cache`.

Прямые шаблоны: `resource_storefront/unavailable.html`.

## `/opt/catalog/`

Имя: `resource_storefront:catalogue`.

Обработчик: `resource_storefront.views.catalogue`.

Исходник: `resource_storefront/views.py:152`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/catalogue.html`.

## `/opt/new/`

Имя: `resource_storefront:new`.

Обработчик: `resource_storefront.views.catalogue`.

Исходник: `resource_storefront/views.py:152`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/catalogue.html`.

## `/opt/product/<str:kind>/<int:pk>/`

Имя: `resource_storefront:product`.

Обработчик: `resource_storefront.views.product_detail`.

Исходник: `resource_storefront/views.py:193`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/product.html`, `resource_storefront/unavailable.html`.

## `/opt/product-photo/<str:kind>/<int:pk>/<int:image_id>/`

Имя: `resource_storefront:product_photo`.

Обработчик: `resource_storefront.views.product_photo`.

Исходник: `resource_storefront/views.py:513`.

Декораторы: `buyer_required`; `require_GET`.

## `/opt/content/<str:kind>/<int:pk>/`

Имя: `resource_storefront:content_asset`.

Обработчик: `resource_storefront.views.content_asset`.

Исходник: `resource_storefront/views.py:549`.

Декораторы: `buyer_required`; `require_GET`.

## `/opt/news/`

Имя: `resource_storefront:news_list`.

Обработчик: `resource_storefront.views.news_list`.

Исходник: `resource_storefront/views.py:208`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/news_list.html`.

## `/opt/news/<slug:slug>/`

Имя: `resource_storefront:news_detail`.

Обработчик: `resource_storefront.views.news_detail`.

Исходник: `resource_storefront/views.py:215`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/news_detail.html`.

## `/opt/cart/`

Имя: `resource_storefront:cart`.

Обработчик: `resource_storefront.views.cart_view`.

Исходник: `resource_storefront/views.py:263`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/cart.html`.

## `/opt/cart/add/`

Имя: `resource_storefront:cart_add`.

Обработчик: `resource_storefront.views.cart_add`.

Исходник: `resource_storefront/views.py:294`.

Декораторы: `buyer_required`; `require_POST`.

## `/opt/cart/update/<str:key>/`

Имя: `resource_storefront:cart_update`.

Обработчик: `resource_storefront.views.cart_update`.

Исходник: `resource_storefront/views.py:332`.

Декораторы: `buyer_required`; `require_POST`.

## `/opt/cart/remove/<str:key>/`

Имя: `resource_storefront:cart_remove`.

Обработчик: `resource_storefront.views.cart_remove`.

Исходник: `resource_storefront/views.py:351`.

Декораторы: `buyer_required`; `require_POST`.

## `/opt/cart/refresh/`

Имя: `resource_storefront:cart_refresh`.

Обработчик: `resource_storefront.views.cart_refresh`.

Исходник: `resource_storefront/views.py:361`.

Декораторы: `buyer_required`; `require_POST`.

## `/opt/checkout/`

Имя: `resource_storefront:checkout`.

Обработчик: `resource_storefront.views.checkout`.

Исходник: `resource_storefront/views.py:378`.

Декораторы: `buyer_required`; `require_POST`.

Прямые шаблоны: `resource_storefront/cart.html`.

## `/opt/checkout/status/`

Имя: `resource_storefront:checkout_status`.

Обработчик: `resource_storefront.views.checkout_status`.

Исходник: `resource_storefront/views.py:478`.

Декораторы: `buyer_required`; `require_GET`.

## `/opt/order/<int:sale_id>/`

Имя: `resource_storefront:success`.

Обработчик: `resource_storefront.views.order_success`.

Исходник: `resource_storefront/views.py:493`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/success.html`.

## `/opt/<str:token>/`

Имя: `resource_storefront:access`.

Обработчик: `resource_storefront.views.access`.

Исходник: `resource_storefront/views.py:94`.

Декораторы: `require_GET`; `never_cache`.

Прямые шаблоны: `resource_storefront/unavailable.html`.

## `/crm/wholesale-contacts/`

Имя: `resource_storefront:contacts`.

Обработчик: `resource_storefront.views.contacts`.

Исходник: `resource_storefront/views.py:565`.

Декораторы: `permission_required_any('resource_storefront.manage_wholesale_contacts')`; `require_GET`.

Прямые шаблоны: `resource_storefront/contacts.html`.

## `/crm/wholesale-contacts/new/`

Имя: `resource_storefront:contact_new`.

Обработчик: `resource_storefront.views.contact_save`.

Исходник: `resource_storefront/views.py:580`.

Декораторы: `permission_required_any('resource_storefront.manage_wholesale_contacts')`; `require_POST`.

## `/crm/wholesale-contacts/<int:pk>/edit/`

Имя: `resource_storefront:contact_edit`.

Обработчик: `resource_storefront.views.contact_save`.

Исходник: `resource_storefront/views.py:580`.

Декораторы: `permission_required_any('resource_storefront.manage_wholesale_contacts')`; `require_POST`.

## `/crm/wholesale-contacts/<int:pk>/link/`

Имя: `resource_storefront:link_issue`.

Обработчик: `resource_storefront.views.link_issue`.

Исходник: `resource_storefront/views.py:612`.

Декораторы: `permission_required_any('resource_storefront.manage_wholesale_contacts')`; `require_POST`.

## `/crm/wholesale-links/<int:pk>/revoke/`

Имя: `resource_storefront:link_revoke`.

Обработчик: `resource_storefront.views.link_revoke`.

Исходник: `resource_storefront/views.py:630`.

Декораторы: `permission_required_any('resource_storefront.manage_wholesale_contacts')`; `require_POST`.

## `/crm/integrations/storefront/`

Имя: `resource_storefront:manage`.

Обработчик: `resource_storefront.views.manage`.

Исходник: `resource_storefront/views.py:641`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_GET`.

Прямые шаблоны: `resource_storefront/manage.html`.

## `/crm/integrations/storefront/preview/`

Имя: `resource_storefront:preview_start`.

Обработчик: `resource_storefront.views.preview_start`.

Исходник: `resource_storefront/views.py:665`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_GET`.

## `/crm/integrations/storefront/settings/`

Имя: `resource_storefront:settings_save`.

Обработчик: `resource_storefront.views.settings_save`.

Исходник: `resource_storefront/views.py:672`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/slots/add/`

Имя: `resource_storefront:slot_add`.

Обработчик: `resource_storefront.views.slot_add`.

Исходник: `resource_storefront/views.py:708`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/products/<str:kind>/<int:pk>/publication/`

Имя: `resource_storefront:product_publication`.

Обработчик: `resource_storefront.views.product_publication`.

Исходник: `resource_storefront/views.py:729`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/slots/<int:pk>/remove/`

Имя: `resource_storefront:slot_remove`.

Обработчик: `resource_storefront.views.slot_remove`.

Исходник: `resource_storefront/views.py:760`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/news/new/`

Имя: `resource_storefront:news_new`.

Обработчик: `resource_storefront.views.news_save`.

Исходник: `resource_storefront/views.py:767`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/news/<int:pk>/edit/`

Имя: `resource_storefront:news_edit`.

Обработчик: `resource_storefront.views.news_save`.

Исходник: `resource_storefront/views.py:767`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/news/<int:pk>/unpublish/`

Имя: `resource_storefront:news_unpublish`.

Обработчик: `resource_storefront.views.news_unpublish`.

Исходник: `resource_storefront/views.py:797`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/collections/new/`

Имя: `resource_storefront:collection_new`.

Обработчик: `resource_storefront.views.collection_save`.

Исходник: `resource_storefront/views.py:807`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/collections/<int:pk>/edit/`

Имя: `resource_storefront:collection_edit`.

Обработчик: `resource_storefront.views.collection_save`.

Исходник: `resource_storefront/views.py:807`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/collections/<int:pk>/items/add/`

Имя: `resource_storefront:collection_product_add`.

Обработчик: `resource_storefront.views.collection_product_add`.

Исходник: `resource_storefront/views.py:826`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/collection-items/<int:pk>/remove/`

Имя: `resource_storefront:collection_product_remove`.

Обработчик: `resource_storefront.views.collection_product_remove`.

Исходник: `resource_storefront/views.py:843`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/news/<int:pk>/products/add/`

Имя: `resource_storefront:news_product_add`.

Обработчик: `resource_storefront.views.news_product_add`.

Исходник: `resource_storefront/views.py:850`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/crm/integrations/storefront/news-products/<str:kind>/<int:pk>/remove/`

Имя: `resource_storefront:news_product_remove`.

Обработчик: `resource_storefront.views.news_product_remove`.

Исходник: `resource_storefront/views.py:868`.

Декораторы: `permission_required_any('resource_storefront.manage_storefront')`; `require_POST`.

## `/retailer/`

Имя: `retailer:home`.

Обработчик: `resource_storefront.views.catalogue`.

Исходник: `resource_storefront/views.py:152`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/catalogue.html`.

## `/retailer/catalog/`

Имя: `retailer:catalogue`.

Обработчик: `resource_storefront.views.catalogue`.

Исходник: `resource_storefront/views.py:152`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/catalogue.html`.

## `/retailer/product/<str:kind>/<int:pk>/`

Имя: `retailer:product`.

Обработчик: `resource_storefront.views.product_detail`.

Исходник: `resource_storefront/views.py:193`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/product.html`, `resource_storefront/unavailable.html`.

## `/retailer/product-photo/<str:kind>/<int:pk>/<int:image_id>/`

Имя: `retailer:product_photo`.

Обработчик: `resource_storefront.views.product_photo`.

Исходник: `resource_storefront/views.py:513`.

Декораторы: `buyer_required`; `require_GET`.

## `/retailer/cart/`

Имя: `retailer:cart`.

Обработчик: `resource_storefront.views.cart_view`.

Исходник: `resource_storefront/views.py:263`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/cart.html`.

## `/retailer/cart/add/`

Имя: `retailer:cart_add`.

Обработчик: `resource_storefront.views.cart_add`.

Исходник: `resource_storefront/views.py:294`.

Декораторы: `buyer_required`; `require_POST`.

## `/retailer/cart/update/<str:key>/`

Имя: `retailer:cart_update`.

Обработчик: `resource_storefront.views.cart_update`.

Исходник: `resource_storefront/views.py:332`.

Декораторы: `buyer_required`; `require_POST`.

## `/retailer/cart/remove/<str:key>/`

Имя: `retailer:cart_remove`.

Обработчик: `resource_storefront.views.cart_remove`.

Исходник: `resource_storefront/views.py:351`.

Декораторы: `buyer_required`; `require_POST`.

## `/retailer/cart/refresh/`

Имя: `retailer:cart_refresh`.

Обработчик: `resource_storefront.views.cart_refresh`.

Исходник: `resource_storefront/views.py:361`.

Декораторы: `buyer_required`; `require_POST`.

## `/retailer/checkout/`

Имя: `retailer:checkout`.

Обработчик: `resource_storefront.views.checkout`.

Исходник: `resource_storefront/views.py:378`.

Декораторы: `buyer_required`; `require_POST`.

Прямые шаблоны: `resource_storefront/cart.html`.

## `/retailer/checkout/status/`

Имя: `retailer:checkout_status`.

Обработчик: `resource_storefront.views.checkout_status`.

Исходник: `resource_storefront/views.py:478`.

Декораторы: `buyer_required`; `require_GET`.

## `/retailer/order/<int:sale_id>/`

Имя: `retailer:success`.

Обработчик: `resource_storefront.views.order_success`.

Исходник: `resource_storefront/views.py:493`.

Декораторы: `buyer_required`; `require_GET`.

Прямые шаблоны: `resource_storefront/success.html`.

## `/retailer/<str:token>/`

Имя: `retailer:access`.

Обработчик: `resource_storefront.retail_views.access`.

Исходник: `resource_storefront/retail_views.py:21`.

Декораторы: `require_GET`; `sensitive_variables('token')`.

Прямые шаблоны: `resource_storefront/unavailable.html`.
