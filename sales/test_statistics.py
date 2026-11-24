from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import User
from catalog.models import CD, GameSeries, Platform
from partners.models import SalesPlatform
from consignment.services import record_consignment_sale, transfer_to_consignment
from warehouse.models import CDWarehouseStock, Warehouse

from .models import Sale, SaleCDItem, SaleConsignmentItem
from .services import advance_order_status, create_sale, edit_postpay_sale_items, mark_sale_paid
from .statistics_service import build_sales_statistics_report


class SalesStatisticsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("stats-admin", password="TestPassword123!")
        self.client.force_login(self.user)
        self.warehouse = Warehouse.objects.create(name="Склад отчёта")
        self.other_warehouse = Warehouse.objects.create(name="Другой склад")
        self.platform = Platform.objects.create(name="PS5")
        self.product = CD.objects.create(
            platform=self.platform, name="Игра", sku="STAT-CD", cost=1000,
            avito_price=1500, wholesale_price=1500, yandex_market_price=1500,
        )
        CDWarehouseStock.objects.create(warehouse=self.warehouse, cd=self.product, quantity=30)
        CDWarehouseStock.objects.create(warehouse=self.other_warehouse, cd=self.product, quantity=30)

    def sale(self, *, sale_type=Sale.SaleType.AVITO, payment=Sale.PaymentMethod.CASH,
             quantity=1, warehouse=None, received=None, note=""):
        from .services import _create_sale
        creator = _create_sale if sale_type == Sale.SaleType.YANDEX_MARKET else create_sale
        return creator(
            actor=self.user, warehouse_id=(warehouse or self.warehouse).pk,
            price_type=Sale.PriceType.RETAIL, sale_type=sale_type, payment_method=payment,
            lines=[{"product_type": "cd", "product_id": self.product.pk, "quantity": quantity}],
            cash_received_amount=received,
            note=note,
         partner_name='Тестовый заказчик' if sale_type == 'wholesale' else '')

    def report(self, **filters):
        return build_sales_statistics_report(filters)

    def test_snapshot_profit_overpayment_margin_markup_and_cost_immutability(self):
        sale = self.sale(quantity=3, received="5000")
        item = sale.cd_items.get()
        self.assertEqual(item.unit_cost_snapshot, Decimal("1000"))
        self.product.cost = Decimal("1400")
        self.product.save(update_fields=("cost",))
        report = self.report()
        row = report.sales[0]
        self.assertEqual((row.lines[0].revenue, row.lines[0].cost, row.lines[0].profit),
                         (Decimal("4500"), Decimal("3000"), Decimal("1475.00")))
        self.assertEqual((row.overpayment, row.actual_revenue, row.profit),
                         (Decimal("500"), Decimal("5000"), Decimal("1975.00")))
        self.assertEqual(row.commission, Decimal("25.00"))
        self.assertEqual(row.margin, Decimal("39.50"))
        self.assertEqual(row.markup, Decimal("65.83"))
        self.assertEqual(report.totals.average_check, Decimal("5000.00"))

    def test_only_completed_not_cancelled_and_completed_date_not_created_date(self):
        completed = self.sale()
        unfinished = self.sale(payment=Sale.PaymentMethod.BANK_TRANSFER_POSTPAY)
        cancelled = self.sale()
        from .services import cancel_sale
        cancel_sale(actor=self.user, sale_id=cancelled.pk, comment="Тест отмены")
        created = timezone.make_aware(datetime(2026, 9, 1, 12))
        finished = timezone.make_aware(datetime(2026, 9, 5, 12))
        Sale.objects.filter(pk=completed.pk).update(created_at=created, completed_at=finished)
        self.assertEqual([row.sale.pk for row in self.report(date_from=finished.date(), date_to=finished.date()).sales],
                         [completed.pk])
        self.assertFalse(self.report(date_from=created.date(), date_to=created.date()).sales)
        self.assertEqual(self.report().totals.sales_count, 1)
        self.assertIsNone(unfinished.completed_at)

    def test_deferred_snapshot_fixed_at_creation_and_new_postpay_line_uses_current_cost(self):
        sale = self.sale(payment=Sale.PaymentMethod.CASH_POSTPAY)
        original = sale.cd_items.get()
        self.assertEqual(original.unit_cost_snapshot, Decimal("1000"))
        second = CD.objects.create(
            platform=self.platform, name="Новая игра", sku="STAT-NEW", cost=700, avito_price=900,
        )
        CDWarehouseStock.objects.create(warehouse=self.warehouse, cd=second, quantity=5)
        self.product.cost = Decimal("1400")
        self.product.save(update_fields=("cost",))
        edit_postpay_sale_items(actor=self.user, sale_id=sale.pk, lines=[
            {"product_type": "cd", "product_id": self.product.pk, "quantity": 2},
            {"product_type": "cd", "product_id": second.pk, "quantity": 1},
        ])
        self.assertEqual(sale.cd_items.get(cd=self.product).unit_cost_snapshot, Decimal("1000"))
        self.assertEqual(sale.cd_items.get(cd=second).unit_cost_snapshot, Decimal("700"))
        mark_sale_paid(actor=self.user, sale_id=sale.pk)
        for status in (Sale.OrderStatus.ASSEMBLED, Sale.OrderStatus.DELIVERED):
            advance_order_status(actor=self.user, sale_id=sale.pk, next_status=status)
        self.assertEqual(self.report().totals.cost, Decimal("2700"))

    def test_missing_historical_cost_never_uses_current_product_cost(self):
        sale = self.sale()
        sale.cd_items.update(unit_cost_snapshot=None)
        report = self.report()
        self.assertEqual(report.totals.actual_revenue, Decimal("1500"))
        self.assertIsNone(report.totals.cost)
        self.assertIsNone(report.totals.profit)
        self.assertEqual((report.totals.missing_sales, report.totals.missing_lines), (1, 1))
        response = self.client.get(reverse("statistics:index"))
        self.assertContains(response, "Себестоимость недоступна")

    def test_multi_channel_wholesale_warehouse_and_sale_ids(self):
        avito = self.sale()
        yandex = self.sale(sale_type=Sale.SaleType.YANDEX_MARKET)
        wholesale = self.sale(sale_type=Sale.SaleType.WHOLESALE)
        other_wholesale = self.sale(sale_type=Sale.SaleType.WHOLESALE, warehouse=self.other_warehouse)
        self.assertEqual(self.report(channels=["avito", "yandex_market"]).totals.sales_count, 2)
        self.assertEqual(self.report(channels=["wholesale"]).totals.sales_count, 2)
        self.assertEqual(self.report(warehouse=self.warehouse).totals.sales_count, 3)
        self.assertEqual({row.sale.pk for row in self.report(sale_ids={avito.pk, other_wholesale.pk}).sales},
                         {avito.pk, other_wholesale.pk})
        self.assertEqual({row.key for row in self.report(channels=["avito", "yandex_market"]).channels},
                         {"avito", "yandex_market"})

    def test_product_aggregation_sort_and_time_groups(self):
        first = self.sale(quantity=2)
        second = self.sale(quantity=3)
        timestamp = timezone.make_aware(datetime(2026, 9, 5, 12))
        Sale.objects.filter(pk__in=(first.pk, second.pk)).update(completed_at=timestamp)
        report = self.report(grouping="day", product_sort="-units")
        product = report.products[0]
        self.assertEqual((product.units, product.sales_count, product.revenue, product.cost, product.profit),
                         (5, 2, Decimal("7500"), Decimal("5000"), Decimal("2463.00")))
        self.assertEqual(report.time_series[0].totals.profit, Decimal("2463.00"))
        self.assertEqual(report.time_series[0].label, "05.09.2026")
        self.assertEqual(self.report(grouping="week").time_series[0].label, "31.08.2026–06.09.2026")
        self.assertEqual(self.report(grouping="month").time_series[0].label, "Сентябрь 2026")
        self.assertEqual(len(report.chart["series"]), 3)

    def test_web_excel_same_selection_and_permissions(self):
        chosen = self.sale(note="Проверка примечания в статистике")
        self.sale(warehouse=self.other_warehouse)
        params = {"warehouse": self.warehouse.pk, "channels": "avito", "sale_ids_text": str(chosen.pk)}
        page = self.client.get(reverse("statistics:index"), params)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["report"].totals.sales_count, 1)
        self.assertContains(page, "Проверка примечания в статистике")
        excel = self.client.get(reverse("statistics:export"), params)
        self.assertEqual(excel.status_code, 200)
        workbook = load_workbook(BytesIO(excel.content), read_only=True, data_only=True)
        self.assertEqual(workbook.sheetnames,
                         ["Сводка", "Продажи", "Позиции продаж", "Товары", "Каналы", "Динамика", 'Все операции'])
        self.assertEqual(workbook["Продажи"].max_row, 2)
        self.assertEqual(workbook["Продажи"]["A2"].value, chosen.pk)
        viewer = User.objects.create_user("stats-viewer", password="TestPassword123!")
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(reverse("statistics:index")).status_code, 403)
        viewer.user_permissions.add(Permission.objects.get(codename="view_sales_statistics", content_type__app_label="sales"))
        self.assertEqual(self.client.get(reverse("statistics:index")).status_code, 200)
        self.assertEqual(self.client.get(reverse("statistics:export")).status_code, 403)

    def test_product_category_barcode_payment_and_profit_filters(self):
        series = GameSeries.objects.create(name="Серия отчёта")
        self.product.game_series = series
        self.product.barcodes.create(value="001234-STATS", product_kind="cd")
        self.product.save(update_fields=("game_series",))
        cash_sale = self.sale()
        bank_sale = self.sale(payment=Sale.PaymentMethod.BANK_ACCOUNT)
        self.assertTrue(bank_sale.is_completed)
        self.assertEqual(self.report(product_query="001234-STATS").totals.sales_count, 2)
        self.assertEqual(self.report(platform=self.platform, game_series=series).totals.sales_count, 2)
        self.assertEqual(self.report(payment_methods=[Sale.PaymentMethod.CASH]).totals.sales_count, 1)
        self.assertEqual(self.report(min_profit=Decimal("501")).totals.sales_count, 0)
        self.assertEqual(self.report(min_profit=Decimal("493.00"), max_profit=Decimal("493.00")).totals.sales_count, 2)

    def test_negative_profit_and_zero_cost_percentage_rules(self):
        self.product.cost = Decimal("1600")
        self.product.save(update_fields=("cost",))
        loss = self.sale()
        loss_row = self.report().sales[0]
        self.assertEqual(loss_row.profit, Decimal("-107.00"))
        self.assertEqual(loss_row.margin, Decimal("-7.13"))
        self.assertEqual(loss_row.markup, Decimal("-6.69"))
        self.product.cost = Decimal("0")
        self.product.save(update_fields=("cost",))
        zero = self.sale()
        zero_row = next(row for row in self.report().sales if row.sale.pk == zero.pk)
        self.assertEqual(zero_row.profit, Decimal("1493.00"))
        self.assertIsNone(zero_row.markup)

    def test_report_queries_do_not_grow_per_sale_or_item(self):
        self.sale()
        with CaptureQueriesContext(connection) as baseline:
            self.report()
        for _ in range(9):
            self.sale()
        with CaptureQueriesContext(connection) as captured:
            report = self.report()
        self.assertEqual(report.totals.sales_count, 10)
        # Независимый журнал предоплаты добавляет один общий запрос, а не запрос на продажу.
        self.assertEqual(len(captured), len(baseline))
        self.assertLessEqual(len(captured), 9)

    def test_consignment_sale_captures_cost_when_recorded(self):
        platform = SalesPlatform.objects.create(
            name="Площадка отчёта", address="Адрес", legal_entity="Юрлицо", phone_1="1",
        )
        stock = transfer_to_consignment(
            actor=self.user, warehouse_id=self.warehouse.pk, platform_id=platform.pk,
            product_type="cd", product_id=self.product.pk, quantity=2, receivable_per_unit="1500",
        )
        sale = record_consignment_sale(
            actor=self.user, product_type="cd", stock_id=stock.pk, quantity=1,
            payment_method=Sale.PaymentMethod.BANK_ACCOUNT,
        )
        self.assertEqual(sale.cd_items.get().unit_cost_snapshot, Decimal("1000"))
        self.assertEqual(self.report(channels=["consignment"]).totals.profit, Decimal("500"))

        platform.name = "Новое название площадки"
        platform.save(update_fields=("name",))
        report = self.report(channels=["consignment"])
        self.assertEqual(report.sales[0].channel_label, "Реализация · Площадка отчёта")
        self.assertEqual(report.sales[0].lines[0].consignment_platform_name, "Площадка отчёта")
        self.assertEqual(report.channels[0].label, "Реализация")
        page = self.client.get(reverse("statistics:index"), {"channels": "consignment"})
        self.assertContains(page, "Реализация · Площадка отчёта")
        self.assertContains(page, "Площадка реализации: Площадка отчёта")
        self.assertNotContains(page, "Реализация · Новое название площадки")
        self.assertNotContains(page, "Площадка реализации: Новое название площадки")
        excel = self.client.get(reverse("statistics:export"), {"channels": "consignment"})
        workbook = load_workbook(BytesIO(excel.content), read_only=True, data_only=True)
        self.assertEqual(workbook["Продажи"]["D2"].value, "Реализация · Площадка отчёта")

        # Старые продажи не содержат снимков партий: площадка известна из самой продажи.
        sale.consignment_items.all().delete()
        legacy_row = self.report(channels=["consignment"]).sales[0]
        self.assertEqual(legacy_row.channel_label, "Реализация · Новое название площадки")
        self.assertEqual(legacy_row.lines[0].consignment_platform_name, "Новое название площадки")
        self.assertEqual(legacy_row.profit, Decimal("500"))

    def test_mixed_sale_lists_all_consignment_platforms_without_duplicates(self):
        consignment_lines = []
        for index, name in enumerate(("Первая площадка", "Вторая площадка")):
            platform = SalesPlatform.objects.create(
                name=name, address="Адрес", legal_entity="Юрлицо", phone_1="1",
            )
            rewards = ("1500", "1600") if index == 0 else ("1500",)
            for reward in rewards:
                warehouse = self.other_warehouse if reward == "1600" else self.warehouse
                stock = transfer_to_consignment(
                    actor=self.user, warehouse_id=warehouse.pk, platform_id=platform.pk,
                    product_type="cd", product_id=self.product.pk, quantity=1,
                    receivable_per_unit=reward,
                )
                consignment_lines.append({
                    "product_type": "consignment", "product_kind": "cd",
                    "stock_id": stock.pk, "quantity": 1,
                })
        # Исторический снимок: новые продажи больше не допускают реализацию
        # чужих площадок, но статистика обязана читать прежние документы.
        now = timezone.now()
        sale = Sale.objects.create(visible_id='SALE-LEGACY-STATS', created_by=self.user,
            warehouse=self.warehouse, price_type='retail', sale_type='retail',
            payment_method='cash', order_status='delivered', payment_status='paid',
            completed_at=now, paid_at=now, paid_by=self.user,
            total_amount=6100, cash_received_amount=6100)
        SaleCDItem.objects.create(sale=sale, cd=self.product, quantity=1, unit_price=1500,
            line_total=1500, unit_cost_snapshot=1000, product_name_snapshot=self.product.name,
            article_snapshot=self.product.sku)
        from consignment.models import CDConsignmentStock
        for line in consignment_lines:
            stock = CDConsignmentStock.objects.get(pk=line['stock_id'])
            SaleConsignmentItem.objects.create(sale=sale, cd=self.product, product_kind='cd',
                platform=stock.platform, source_stock_id=stock.pk, quantity=1,
                unit_price=stock.receivable_per_unit, line_total=stock.receivable_per_unit,
                unit_cost_snapshot=1000, product_name_snapshot=self.product.name,
                article_snapshot=self.product.sku, platform_name_snapshot=stock.platform.name)
        with CaptureQueriesContext(connection) as captured:
            row = self.report(sale_ids={sale.pk}).sales[0]
        self.assertLessEqual(len(captured), 7)
        self.assertEqual(row.channel_label, "Розница · Реализация: Первая площадка, Вторая площадка")
        self.assertEqual(row.lines[0].consignment_platform_name, "")
        self.assertEqual([line.consignment_platform_name for line in row.lines[1:]],
                         ["Первая площадка", "Первая площадка", "Вторая площадка"])
        self.assertEqual((row.units, row.goods_total, row.cost), (4, Decimal("6100"), Decimal("4000")))

    def test_completed_at_and_historical_cost_cannot_be_edited_normally(self):
        sale = self.sale()
        original_date = sale.completed_at
        sale.completed_at = original_date + timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, "Дату завершения"):
            sale.save(update_fields=("completed_at",))
        item = sale.cd_items.get()
        item.unit_cost_snapshot = Decimal("1")
        with self.assertRaisesMessage(ValidationError, "Историческую себестоимость"):
            item.save(update_fields=("unit_cost_snapshot",))

    def test_sales_layout_shows_every_field_and_action_without_horizontal_table(self):
        sale = self.sale()
        response = self.client.get(reverse("statistics:index"))
        self.assertEqual(response.status_code, 200)
        section = response.content.decode("utf-8").split("stats-sales-section", 1)[1].split(
            "Статистика по товарам", 1,
        )[0]
        self.assertNotIn('class="table-scroll"', section)
        self.assertNotIn("stats-sales-table", section)
        for label in (
            "Склад", "Канал", "Оплата", "Стоимость товаров", "Переплата", "Выручка",
            "Себестоимость", "Прибыль", "Маржа %", "Наценка %", "Единиц / позиций",
            "Состав", "Количество", "Цена / ед.",
        ):
            self.assertIn(label, section)
        self.assertIn(f'data-stats-expand="stats-sale-{sale.pk}"', section)
        self.assertIn('form="statistics-filter-form"', section)
