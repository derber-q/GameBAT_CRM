# Карта кода для сопровождения

Гибридные закупки: `digital_sales/api_*.py`, миграция `digital_sales.0009`,
`test_api_sync.py`/`test_api_diagnostics.py`. Изоляция проверок —
`scripts/run_digital_sync_checks.py`; [контракт и установка](digital_purchase_sync.md).

Черновики новых продаж и приходов: [сохранение при навигации](document_drafts.md).

Контрольная точка: [результаты 24.11.2026](validation_20261124.md).
Предыдущая проверка: [результаты 17.11.2026](validation_20261117.md).

Цифровые продажи: `digital_sales/` — парсер, заказ, журналы балансов, Fernet,
общий Telegram-черновик, outbox и отдельный получатель. Новые Sale направляются
через `sales.services` в атомарное завершение/сторно без складских/кассовых
движений. [Контракт](digital_sales.md), [настройка](digital_sales_installation.md).
Проверки: `manage.py test digital_sales`, `digital_sales.browser_checks` с
`--settings=sales.system_browser_settings`. Полная копия обязана включать
цифровой ключ: `crm_backups.configuration`, `digital_sales.test_backup`.

Local Agent/резервирование: `local_agent/`, `crm_backups/`, сборщики
`scripts/build_local_agent.py`, `scripts/package_avito_extension.py`.
Перед изменением формата/согласованности выполнять `crm_backups.test_snapshot`,
`test_restore_business` и регрессию печати; [контракт](local_agent_design.md).
Сборки, архивы и recovery keys остаются вне Git.

Telegram сотрудников: `telegram_bots/` — доступ, меню, адаптеры прежних генераторов
оптового Excel/шаблонов поставщика, квитанции updates и очередь с отдельными
подтверждениями файлов комплекта. `run_telegram_staff_bot` встроен как `telegram_staff`
в существующий мониторинг; задания не меняют склад/продажи.
[Устройство, права и запрет Telegram в local_test](telegram_staff_bot.md).

Ручные обновления: `core/update_views.py`, `templates/core/updates.html` и
`deployment/`. Web не импортирует исполняющий Docker-адаптер. Личная SQLite менеджера
отдельна от Django, миграций бизнес-БД эта функция не добавляет. Проверки:
`core.test_updates`, `deployment.test_*`, `core.updates_browser_checks`.
CI/публикация описаны в [порядке обновления](updates.md); workflow запускается вручную.

Печать из контейнера и удалённого сервера: [контракт и проверки Print Agent](print_agent.md).
Серверный API находится в `sales/print_agent_views.py`, назначения и переходы
состояний — в `sales/print_agents.py`, автономный клиент — в `print_agent/`.
Проверки `sales.test_print_agents` и `print_agent.test_engine` подменяют принтер и
площадки; браузерная проверка `sales.print_agent_browser_checks` использует
отдельную тестовую БД. Комплект агента собирает `scripts/package_print_agent.py`.

Конфигурация окружений: `GameBAT_CRM/environments.py`, `local_test.py`, `test_guard.py`;
центральная политика внешних эффектов — `core/external_policy.py`.
[Контракт этапа A](environments_stage_a.md), [план A–F](hosting_plan.md).

Мониторинг: `integrations/worker_*.py`, `run_worker_supervisor`,
`configure_worker_monitoring`, `scripts/local_network.ps1`.
[Контракт и эксплуатация](worker_monitoring.md); OS-адаптер, heartbeat, чтение очередей
и HTTP разделены, проверки используют подменённую ОС и изолированные БД/Chromium.

Полный актуализируемый справочник модулей, функций, схемы, URL и UI: [технический навигатор](technical/README.md). Границы блокировок/повторов: [транзакции](technical/transactions.md); ограничения следующего этапа: [реестр рисков](technical/risk_register.md).

Партнёры: `partners/models.py`, `customers.py`, `excel.py`, `partner_views.py`. Расчёты продажи: `sales/partner_payments.py`, подтверждение — `sales/partner_views.py`, `static/js/partner-settlements.js`. Единая финансовая лента отчёта: `sales/partner_statistics.py`; выручка и прибыль остаются в прежнем `statistics_service.py`. Правила совместимости и тесты: [партнёры](partners.md).

Новые точки расширения каталога и закупок от 20.10.2026: [catalog_procurement_controls.md](catalog_procurement_controls.md). Проверки: `catalog.test_supplier_newness`, `price.test_supplier_newness_rounding` и `catalog/test_product_options_js.cjs`. Реальный Chromium запускается отдельно: `.venv\Scripts\python.exe manage.py test catalog.features_browser_checks --settings=catalog.newness_browser_settings`; используется отдельная тестовая БД, без запуска интеграционного worker.

## Где менять поведение

Колонка «Опубликовано на» в номенклатуре находится между артикулом и названием
для дисков и техники. `catalog.nomenclature_views._with_publication_status`
читает сохранённые статусы через `Exists`, без HTTP и запросов на каждую строку.
Логотип Авито означает, что у товара сохранена связь с объявлением, независимо
от статуса объявления и признака пропажи. Логотип Яндекс Маркета означает активную
связь с неархивной карточкой `HAS_CARD_*`. Создание карточки Маркета отображается приглушённым
логотипом с многоточием и отдельной подсказкой. Черновик без связи не считается
публикацией. Остатки, разрешение продажи и переключатель подсветки Авито не
скрывают значок существующей связи. Компонент: `templates/nomenclature/_publication_badges.html`,
стили: `static/css/nomenclature-publications.css`, проверки: `catalog.test_publication_badges`.

| Задача | Файлы для первичного изучения |
| --- | --- |
| Поля карточки, изображения и права редактирования | `catalog/models.py`, `product_fields.py`, `nomenclature_forms.py`, `nomenclature_services.py`, `product_media.py`, `nomenclature_views.py`, `admin.py` |
| Аудит товара | `catalog/audit.py`, модели `ProductChangeEvent`/`ProductFieldChange` |
| Поиск, штрихкоды, фильтры | `catalog/product_search.py`, `product_identifiers.py`, `product_filters.py`, `static/js/app.js` |
| Места хранения | `warehouse/storage_locations.py`, `storage_services.py`, локальные модели назначений |
| Остатки и перемещения | `warehouse/services.py`, `models.py` |
| Ревизия локального склада | `warehouse/revision_services.py`, `revision_views.py`, `templates/warehouse/revision.html`; отметки не меняют остатки |
| Приход и себестоимость | `supplies/services.py`, `finalization.py`, ревизии в `models.py` |
| Реализация по строкам | `consignment/services.py`, `row_actions.py`, `opening_balances.py`, `static/js/consignment-actions.js` |
| Цены и предупреждения | `pricing/services.py`, `warnings.py`, `views.py`, `static/js/pricing.js`, `pricing-scroll.js` |
| Продажи и списки | `sales/services.py`, `listing.py`, `views.py`, `_list_group.html`, `_list_row.html`, `sales-status.js` |
| Статистика | `sales/statistics_service.py`, `statistics_forms.py`, `statistics_excel.py` |
| Деньги | `cash/services.py`, `models.py`, `creditors/services.py`, `orders/services.py` |
| Прайсы | `price/services.py`, `excel.py`, `views.py`; импорт в продажу — `sales/views.py` |
| Закупочная цена рейса | `orders/trip_prices.py`, `trip_price_views.py`, `order_editing.py`; диалог — `static/js/trip-prices.js`; контракт — [trip_supplier_prices.md](trip_supplier_prices.md) |
| Avito | `integrations/client.py`, `services.py`, `queue.py`, `tasks.py`, `manual_sync.py`, `verification.py`, `required_actions.py` |
| Avito Check | `integrations/avito_check.py`, `reef_api.py`, `reef_settings.py`, `pricing/avito_check_views.py`; результат и ключ — `integrations/models.py` |
| Google Sheets | `integrations/google_sheets.py`, `google_tasks.py`, блок в `api_keys.html`, общий integration worker |
| Оптовая витрина ReSOURCE | `resource_storefront/` — доступ, выборка товаров, редактор и checkout; продажа создаётся через `sales.services.create_sale` |
| Шапка и сотрудники | `templates/base.html`, `core/context_processors.py`, `accounts/views.py`, `accounts/urls.py`, `staff_by_group.html` |

Пустые рейсы определяются существующим `creation_key` при ещё не заполненном `price_list`; использовать `SupplierOrderBatch.objects.trips()` / `is_trip` для отличия от прежних подборок. Первый обычный заказ закрепляет прайс; дополнительные партии используют собственные снимки и не определяют основной прайс. Контракт, сценарий и проверки: [пустые рейсы](empty_trips.md).

Адаптивная шапка использует `static/css/navigation.css` и `static/js/navigation.js`. На компьютере скрипт измеряет ширину разрешённых пользователю пунктов и переносит в «Ещё» только не поместившийся конец списка, сохраняя порядок; при расширении окна возвращает пункты обратно. Пересчёт учитывает изменение размеров шапки, курсов и загрузку шрифтов. До 760 CSS-пикселей исходные пункты и блок курсов/профиля перемещаются в модальный диалог навигации; счётчики площадок остаются в шапке. Узлы не копируются, поэтому идентификаторы часов, счётчики, формы выхода и обработчики остаются единственными. Общие стили навигации подключены после стилей страницы, чтобы прежние локальные правила переноса не разбивали шапку на строки. Проверка реального размера, возврата пунктов, переходов, клавиатуры и мобильного диалога: `manage.py test core.navigation_browser_checks --settings=sales.system_browser_settings --noinput`.

## Яндекс Маркет

`yandex_market/models.py` — состояния и ограничения; `client.py/contracts.json` — официальный API; `services.py/content.py/forms.py` — товары; `orders.py/packing.py/documents.py` — заказы и документы; `queue.py/tasks.py/signals.py` — обмен; `views.py/webhooks.py` — права и HTTP. Общий физический остаток вынесен в `warehouse/inventory.py`, приём физического возврата — в `warehouse/receipts.py`. Подробности и результаты: [отчёт](yandex_market_report.md).

Цена FBS рассчитывается в `yandex_market/fbs_pricing.py`, параметры редактируются через `pricing_forms.py`/`pricing_views.py`. Пересчёт рекомендации отслеживает `pricing_signals.py`. Общие размеры и импорт пустых полей — `product_dimensions.py`; предпросмотр и явное применение цены — `pricing/fbs_views.py`, интерфейс — `static/js/fbs-pricing.js`. Рекомендация `yandex_calculated_price` не входит в поля API-синхронизации. Пользовательский порядок работы: [расчёт цены FBS](fbs_pricing.md).

## Как вносить изменения

Сначала проверить текущий diff: в проекте часто есть несколько незакоммиченных задач. Не перезаписывать файлы целиком ради небольшой правки. Для новой бизнес-операции определить источник истины, права, транзакционную границу, аудит и влияние на Avito. Изменения данных модели требуют миграции; правки только комментариев/шаблонов — нет.

Валидация формы удобна пользователю, но критические проверки нужны и в сервисе. Суммы не передавать через `float`. Отмена/повтор запроса/устаревшая страница — нормальные сценарии, которые нельзя превращать в повторное списание.

`select_for_update()` на SQLite не даёт такой же построчной блокировки, как на PostgreSQL. Сохранять атомарность, уникальные ключи операций и существующие конкурентные тесты; не считать добавление этого вызова достаточной защитой от гонок. У реализации одноразовая квитанция является первым SQL-запросом записи.

Сетевые операции не держать внутри долгих транзакций. Новый сигнал должен учитывать откат и `on_commit`. Массовые `update`/`bulk` не воспроизводят автоматически поведение `save()` и все сигналы — это особенно важно для Avito и аудита.

## Шаблоны и JavaScript

Основной стиль — `static/css/gamebat.css`. Dropdown использует `nav-dropdown`, `nav-dropdown-trigger`, `nav-dropdown-menu` и CSS `:hover`/`:focus-within`, без отдельной реализации для `stuf`. Ссылки формируются через `{% url %}`.

«Приход» расположен первым пунктом меню «Склад». Сотруднику с одним правом `supplies.view_supply` это меню тоже доступно: основная ссылка ведёт на приходы, а остатки и перемещения скрыты и защищены прежними backend-проверками.

В блоке пользователя курсы USDT/RUB и USDT/AED расположены друг под другом рядом с датой и временем. Ссылка на админ-панель представлена компактной иконкой с `aria-label` и подсказкой; прежнее право доступа сохранено. Обновление курсов продолжает использовать существующие `data-rate-symbol` и таймер `app.js`.

В шапке CRM вместо текстового ReSOURCE и значка RS используется пользовательский PNG `static/img/resource-logo.png`, скопированный без изменения изображения. Логотип сохраняет ссылку на `core:home`, пропорции и прозрачность; ссылка имеет подпись для экранного диктора. Оформление страницы входа и favicon задаются отдельно.

В формах операций единственный склад выбирается автоматически. Django-формы используют `SingleWarehouseInitialMixin` из `warehouse/form_defaults.py`, обычные списки в шаблонах — `single_warehouse_id` из общего контекста. Правило проверяет все склады в базе, сохраняет отправленные и заранее заданные значения и отключается при появлении второго склада. К фильтрам отчётов правило не применяется.

Сворачивание привязывает кнопку к элементу по `aria-controls`, меняет `aria-expanded` и `hidden`. Ошибка в ранней инициализации общего `app.js` может отключить все последующие обработчики. Регрессия отсутствующего фильтра серии покрыта `core/test_collapse_js.cjs`.

После AJAX-замены строки продажи вызывается `window.GameBAT.attachCollapseControls()`: она подключает сворачивание новых элементов и не добавляет повторные обработчики прежним кнопкам. Состояния Маркета для продаж готовит `sales/market_controls.py` с общей загрузкой метаданных, документов и последних запросов; POST из продажи обслуживает `sales/market_views.py` через существующие сервисы очереди и документов Маркета.

Готовность к отгрузке из продажи отправляется обычной POST-формой без подтверждения. `static/js/sale-market-actions.js` делегирует подтверждение только для `data-market-action="cancel"`, используя один диалог на страницу. После подтверждения отправляется исходная форма конкретного заказа; Escape и «Не отменять» не создают запрос. Сервер требует `confirm=yes` только для отмены. У кнопок нет выпадающего меню, флажков и статического текста с номером/статусом Маркета.

`static/js/sale-market-print.js` делегирует `data-market-print` в POST `sales:market_print`, используя UUID запроса и GET `sales:market_print_status`. Браузер только наблюдает за заданием. `sales/label_printing.py` проверяет PDF 58×40 мм и печатает через Windows GDI; `run_label_print_worker` обрабатывает `MarketPrintJob`. `static/js/sale-market-scan.js` регистрируется в `window.GameBAT.registerGlobalBarcodeHandler` только для незавершённых продаж. `sales/market_fulfillment.py` хранит прогресс состава и защищает HTTP-повторы, печать и готовность. Контракт и проверяемые границы: [сборка сканером](market_scan_fulfillment.md). Старые `market_label`/`market_label_status` остаются внутренними маршрутами запроса официального PDF и не выполняют физическую печать.

AJAX-сохранение цен находится в исторически названном `pricing-scroll.js`; имя не означает, что он только восстанавливает прокрутку. Он отправляет FormData, показывает состояние и учитывает новые правки во время запроса. В модальных формах CSS `display:grid` может переопределять HTML `hidden`, поэтому проверять существующие специальные правила.

Сканер использует скорость набора и Enter; не превращать любую клавишу страницы в ввод штрихкода. Клавиатурные обработчики должны уважать обычные поля редактирования.

## Покрытие проверками

Внутреннее подтверждение заказов Маркета: `sales/notifications.py`, `notification_views.py`, модель `MarketOrderAttention` и миграция `sales.0023`. Запись появляется только внутри первой успешной транзакции автоимпорта Sale. Ручной `create_sale` отклоняет тип/цену Маркета; `create_market_sale` получает сохранённый заказ и настройки интеграции. Состояние звука не подменяет серверное подтверждение. Клиент опрашивает сервер каждые 15 секунд; `market-notification-state.js` согласует вкладки через IndexedDB, `market-notifications.js` управляет очередью и интерфейсом. Общее подключение находится в трёх partial `sales/_notification_*` для CRM и Django Admin. Контракты и ограничения: [описание](market_staff_alerts.md).

`sales/test_notifications.py` проверяет идемпотентность, конкурентное подтверждение, права/CSRF и отсутствие изменений учёта; `test_channels.py` — каналы, `test_market_notification_state_js.cjs` — независимые циклы. `sales.notification_browser_checks` использует отдельную тестовую БД, реальные вкладки/IndexedDB и управляемый проигрыватель для проверки времени. Внешние API в тестах не вызываются.

`accounts/tests.py`, `core/tests.py` — доступ и базовые страницы; `catalog/test_*.py` — карточки, штрихкоды, миграции и поиск; `warehouse/test_storage_locations.py` — хранение. `supplies/test_revision.py`, `test_cancellation.py`, `test_finalization.py` — пересчёт оценки; `sales/test_listing.py`, `test_cancellation.py`, `test_statistics.py` — списки, деньги, историческая прибыль. `consignment/test_row_actions.py` проверяет повторные и конкурентные запросы, `test_opening_balances.py` — ввод партий без складского списания. `integrations/tests.py`, `test_required_actions.py` подменяют внешний API.

CJS-проверки выполняют реальные скрипты в моделируемом окружении. Они не удостоверяют визуальную раскладку в браузере. Полный список команд — в `operations.md`, результаты текущей проверки — в `verification.md`.

## Известные ограничения текущего состояния

- `nav.stuf` пока доступен только суперпользователю. Сотрудник с правом статистики может открыть разрешённый прямой URL, но не увидеть ссылку в шапке. Исправление должно сохранить backend-защиту страницы сотрудников. Поставщики, партнёры и кредиторы доступны из отдельного меню «Контрагенты» по собственным правам просмотра.
- «Касса» в меню продаж ведёт к первому складу из `nav_warehouses`. Старый выпадающий выбор касс нескольких складов не перенесён. Остальные кассы доступны по штатным URL и со страниц складов; перед развитием мультисклада нужно восстановить удобный выбор, не создавая второй кассовый сервис.
- Права на создание продажи могут отсутствовать у сотрудника с доступом только к кассе; основной клик «Продажа» всё равно ведёт на форму создания и может дать 403. Сама касса в меню защищена прежним правилом.
- Восстановление из Git не возвращает секреты и медиа. Защищённые документы и фото существуют вне БД.
- Локальные рабочие скрипты из `backups/` и старые импортеры не являются идемпотентным способом разворачивания проекта. Проверять каждый отдельно и не запускать для восстановления по привычке.
- Параметры 289/489 для геймпадов Sony были разовой правкой данных; новых автоматических правил в модели нет.

Эта документационная задача фиксирует наблюдаемое состояние и не меняет перечисленные бизнес-сценарии.


Доработки реализации, повторных строк продажи, кодов PS4/PS5 и дополнительных товаров рейса: [правила, интерфейс и проверки](crm_complex_20261025.md).


## Общее прибытие и финализация рейса

С 26.10.2026 для новых документов рейса курсы и фактическая доставка фиксируются один раз. До общей финализации продажи нельзя завершить, а приходы принять. [Действующий порядок, модели и эксплуатация](trip_arrival_costs.md); [отчёт и карта проверок](trip_arrival_report_20261026.md). Старые документы не пересчитываются автоматически.
# Оптовый Telegram-бот покупателей

`wholesale_bot` переиспользует `price.excel` без изменения веб-импорта и создания
оптовых прайсов. `sales.invoice_excel.sale_invoice_document` — общий read-only
вход накладной веба и бота; не вносить в него проведение/завершение продажи.
Проверки: `manage.py test wholesale_bot`; реальный Chromium —
`manage.py test wholesale_bot.browser_checks --settings=sales.system_browser_settings`.
[Контракт, права и запуск](wholesale_telegram_bot.md).
