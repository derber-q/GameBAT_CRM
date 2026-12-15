"""Схема данных, ограничения БД и вычисляемые свойства состояния продаж.

Склад, деньги и долг проводят штатные сервисы; исторические строки сохраняют снимки."""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from catalog.models import CD, Tech
from partners.models import SalesPlatform
from warehouse.models import Warehouse
from .print_agent_models import PrintAgent  # noqa: F401
from .qr_payments import QR_FEE_RATES


def temporary_sale_id():
    return f"TMP-{uuid.uuid4().hex}"


class Sale(models.Model):
    """Продажа со снимками строк и независимыми статусами сборки/оплаты/отмены."""

    direct_delivery = models.BooleanField('Прямая отгрузка по заказу рейса', default=False, db_default=False, editable=False)
    procurement_prepaid_amount = models.DecimalField('Ранее оплачено по закупочному заказу', max_digits=20, decimal_places=2, default=0, db_default=0, editable=False)
    consignment_report_id = models.UUIDField("Отчёт площадки", null=True, blank=True, unique=True, editable=False)
    class OperationKind(models.TextChoices):
        NORMAL = "normal", "Обычная продажа"
        DIGITAL_PRODUCT = "DIGITAL_PRODUCT", "Цифровой товар"
        EXPENSE = "EXPENSE", "Расход"

    operation_kind = models.CharField("Вид операции", max_length=24, choices=OperationKind.choices, default=OperationKind.NORMAL, db_default=OperationKind.NORMAL, editable=False)
    creation_key = models.UUIDField("Ключ создания", unique=True, null=True, blank=True, editable=False)
    creation_fingerprint = models.CharField(max_length=64, blank=True, db_default="", editable=False)
    class PriceType(models.TextChoices):
        RETAIL = "retail", "Цена Avito"
        WHOLESALE = "wholesale", "Оптовая"
        YANDEX_MARKET = "yandex_market", "Яндекс Маркет"
        CONSIGNMENT = "consignment", "Реализация"

    class SaleType(models.TextChoices):
        DIGITAL = "digital", "Цифровая продажа"
        RETAIL = "retail", "Розница"
        WHOLESALE = "wholesale", "Опт"
        AVITO = "avito", "Авито"
        YANDEX_MARKET = "yandex_market", "Яндексмаркет"
        CONSIGNMENT = "consignment", "Реализация"

    class PaymentMethod(models.TextChoices):
        BANK_CARD = "bank_card", "Банковская карта"
        UNDEFINED = "undefined", "Не определён"
        CASH = "cash", "Наличные"
        CASH_POSTPAY = "cash_postpay", "Наличные — постоплата"
        BANK_ACCOUNT = "bank_account", "Банковский перевод"
        BANK_TRANSFER_POSTPAY = "bank_transfer_postpay", "Банковский перевод — постоплата"
        QR_SBP = "qr_sbp", "QR — СБП"
        QR_PAY = "qr_pay", "QR — PAY"
        QR_CARD = "qr_card", "QR — CARD"
        PARTNER_DEBT = "partner_debt", "В долг"
        PREPAYMENT_ACCOUNT = "prepayment_account", "Счёт предоплаты"

        @property
        def is_cash_payment(self):
            return self in (self.CASH, self.CASH_POSTPAY)

        @property
        def is_bank_payment(self):
            return self in (self.BANK_ACCOUNT, self.BANK_TRANSFER_POSTPAY, self.BANK_CARD) or self in QR_FEE_RATES

        @property
        def is_postpayment(self):
            return self in (self.CASH_POSTPAY, self.BANK_TRANSFER_POSTPAY)

    class OrderStatus(models.TextChoices):
        CREATED = "created", "Создан"
        ASSEMBLED = "assembled", "Собран"
        DELIVERED = "delivered", "Доставлен"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Не оплачен"
        PAID = "paid", "Оплачен"

    visible_id = models.CharField(
        "Номер продажи", max_length=40, unique=True, default=temporary_sale_id, editable=False
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="sales", verbose_name="Склад", null=True, blank=True)
    consignment_platform = models.ForeignKey(
        SalesPlatform, on_delete=models.PROTECT, related_name="sales",
        verbose_name="Площадка реализации", null=True, blank=True, editable=False,
    )
    price_type = models.CharField("Тип цены", max_length=24, choices=PriceType.choices)
    sale_type = models.CharField("Тип продажи", max_length=24, choices=SaleType.choices)
    payment_method = models.CharField("Способ оплаты", max_length=24, choices=PaymentMethod.choices)
    order_status = models.CharField(
        "Статус заказа", max_length=20, choices=OrderStatus.choices, default=OrderStatus.CREATED, editable=False
    )
    payment_status = models.CharField(
        "Статус оплаты", max_length=20, choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID, editable=False,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_sales", verbose_name="Создал",
        null=True, blank=True,
    )
    storefront_source = models.CharField("Источник", max_length=32, blank=True, default="")
    wholesale_contact = models.ForeignKey(
        "resource_storefront.WholesaleContact", null=True, blank=True, on_delete=models.PROTECT,
        related_name="sales", verbose_name="Оптовый контакт",
    )
    partner = models.ForeignKey("partners.Partner", on_delete=models.PROTECT, null=True, blank=True, related_name="sales", verbose_name="Заказчик")
    partner_name_snapshot = models.CharField("Заказчик на момент продажи", max_length=255, blank=True, db_default='')
    debt_repayment_amount = models.DecimalField("Погашение долга партнёра", max_digits=20, decimal_places=2, default=0, db_default=0, editable=False)
    debt_advance_amount = models.DecimalField("Аванс на счёте партнёра", max_digits=20, decimal_places=2, default=0, db_default=0, editable=False)
    debt_offset_amount = models.DecimalField("Взаимозачёт долга GameBAT", max_digits=20, decimal_places=2, default=0, db_default=0, editable=False)
    prepayment_used_amount = models.DecimalField("Оплачено со счёта предоплаты", max_digits=20,
        decimal_places=2, default=0, db_default=0, editable=False)
    buyer_name_snapshot = models.CharField("Контактное имя на момент заказа", max_length=160, blank=True)
    buyer_phone_snapshot = models.CharField("Основной телефон на момент заказа", max_length=40, blank=True)
    buyer_address_snapshot = models.TextField("Адрес на момент заказа", blank=True)
    buyer_extra_phone = models.CharField("Дополнительный телефон покупателя", max_length=40, blank=True)
    buyer_comment = models.TextField("Комментарий покупателя", blank=True)
    buyer_contact_methods = models.JSONField("Способы связи покупателя", default=list, blank=True)
    buyer_telegram = models.CharField("Telegram покупателя", max_length=80, blank=True)
    buyer_whatsapp = models.CharField("WhatsApp покупателя", max_length=40, blank=True)
    created_at = models.DateTimeField("Создана", auto_now_add=True)
    updated_at = models.DateTimeField("Обновлена", auto_now=True)
    completed_at = models.DateTimeField("Завершена", null=True, blank=True, editable=False)
    paid_at = models.DateTimeField("Оплата подтверждена", null=True, blank=True, editable=False)
    paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="paid_sales",
        verbose_name="Подтвердил оплату", null=True, blank=True, editable=False,
    )
    total_amount = models.DecimalField("Сумма", max_digits=20, decimal_places=2, default=0, editable=False)
    qr_fee_amount = models.DecimalField("Комиссия QR-оплаты", max_digits=20, decimal_places=2,
        default=0, db_default=0, editable=False)
    cash_received_amount = models.DecimalField(
        "Получено от покупателя", max_digits=20, decimal_places=2,
        null=True, blank=True, validators=[MinValueValidator(0)], editable=False,
    )
    extra_cash_amount = models.DecimalField(
        "Сумма сверх стоимости", max_digits=20, decimal_places=2, default=0,
        validators=[MinValueValidator(0)], editable=False,
    )
    note = models.TextField("Примечание", blank=True)
    cancelled_at = models.DateTimeField("Отменена", null=True, blank=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cancelled_sales",
        verbose_name="Отменил", null=True, blank=True, editable=False,
    )
    cancellation_comment = models.TextField("Причина отмены", blank=True, editable=False)
    refunded_amount = models.DecimalField(
        "Возвращённая сумма", max_digits=20, decimal_places=2, default=0,
        validators=[MinValueValidator(0)], editable=False,
    )

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "продажа"
        verbose_name_plural = "продажи"
        permissions = [
            ("view_sales", "Может просматривать незавершённые продажи"),
            ("view_completed_sales", "Может просматривать завершённые продажи"),
            ("view_sale_detail", "Может просматривать подробности продажи"),
            ("create_sale", "Может создавать продажи"),
            ("edit_unpaid_postpay_sale", "Может изменять неоплаченную продажу с постоплатой"),
            ("advance_order_status", "Может менять статус заказа"),
            ("mark_sale_paid", "Может подтверждать оплату продажи"),
            ("import_wholesale_price", "Может импортировать оптовый XLSX в новую продажу"),
            ("cancel_sale", "Может отменять продажи"),
            ("view_sales_statistics", "Может просматривать статистику продаж и прибыль"),
            ("export_sales_statistics", "Может экспортировать статистику продаж"),
        ]
        constraints = [
            models.CheckConstraint(condition=(
                models.Q(payment_method="prepayment_account", sale_type="wholesale", partner__isnull=False,
                    payment_status="paid", total_amount__gt=0, prepayment_used_amount=models.F("total_amount"),
                    cash_received_amount=0, extra_cash_amount=0, debt_offset_amount=0,
                    debt_repayment_amount=0, debt_advance_amount=0, procurement_prepaid_amount=0,
                    operation_kind__in=("normal", "DIGITAL_PRODUCT")) |
                (~models.Q(payment_method="prepayment_account") & models.Q(prepayment_used_amount=0))),
                name="sale_prepayment_account_valid"),
            models.CheckConstraint(condition=models.Q(warehouse__isnull=False) | models.Q(sale_type='digital'), name='sale_physical_warehouse_required'),
            models.CheckConstraint(condition=~models.Q(sale_type='digital') | models.Q(operation_kind='DIGITAL_PRODUCT', payment_method='bank_card', warehouse__isnull=True, direct_delivery=False, procurement_prepaid_amount=0, debt_offset_amount=0, debt_repayment_amount=0, debt_advance_amount=0), name='sale_digital_prepaid_contract'),
            models.CheckConstraint(condition=~models.Q(payment_method='bank_card') | models.Q(sale_type='digital'), name='sale_card_only_digital'),
            models.CheckConstraint(condition=~models.Q(direct_delivery=True) | models.Q(sale_type='wholesale', operation_kind='normal'), name='sale_direct_delivery_wholesale'),
            models.CheckConstraint(condition=models.Q(procurement_prepaid_amount__gte=0), name='sale_procurement_prepaid_nonnegative'),
            models.CheckConstraint(condition=(~models.Q(operation_kind="EXPENSE") | (models.Q(total_amount=0, extra_cash_amount=0) & (models.Q(cash_received_amount__isnull=True) | models.Q(cash_received_amount=0)))), name="expense_sale_no_revenue"),
            models.CheckConstraint(condition=~models.Q(payment_method="undefined") | models.Q(payment_status="unpaid"), name="sale_undefined_payment_unpaid"),
            models.CheckConstraint(condition=models.Q(total_amount__gte=0), name="sale_total_nonnegative"),
            models.CheckConstraint(condition=(
                models.Q(payment_method__in=tuple(QR_FEE_RATES), sale_type="retail", operation_kind="normal",
                         payment_status="paid", qr_fee_amount__gte=0, qr_fee_amount__lte=models.F("total_amount"))
                | (~models.Q(payment_method__in=tuple(QR_FEE_RATES)) & models.Q(qr_fee_amount=0))
            ), name="sale_retail_qr_payment_valid"),
            models.CheckConstraint(condition=models.Q(refunded_amount__gte=0), name="sale_refund_nonnegative"),
            models.CheckConstraint(
                condition=(
                    models.Q(cash_received_amount__isnull=True, refunded_amount__lte=models.F("total_amount"))
                    | models.Q(
                        cash_received_amount__isnull=False,
                        refunded_amount__lte=models.F("cash_received_amount"),
                    )
                ),
                name="sale_refund_not_above_received",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(cash_received_amount__isnull=True)
                    | models.Q(cash_received_amount__gte=models.F("total_amount"))
                    | models.Q(payment_method="partner_debt")
                    | (models.Q(sale_type="wholesale", partner__isnull=False, payment_status="paid",
                               operation_kind__in=('normal', 'DIGITAL_PRODUCT'), cash_received_amount__gte=0,
                               extra_cash_amount=0, debt_repayment_amount=0)
                       & models.Q(cash_received_amount__lte=models.F("total_amount") - models.F("debt_offset_amount")))
                ),
                name="sale_cash_received_not_below_total",
            ),
            models.CheckConstraint(
                condition=models.Q(extra_cash_amount__gte=0),
                name="sale_extra_cash_nonnegative",
            ),
            models.CheckConstraint(condition=models.Q(debt_offset_amount__gte=0, debt_repayment_amount__gte=0, debt_advance_amount__gte=0)
                & ~(models.Q(debt_offset_amount__gt=0) & (models.Q(debt_repayment_amount__gt=0) | models.Q(debt_advance_amount__gt=0))), name="sale_debt_amounts_valid"),
            models.CheckConstraint(condition=models.Q(debt_offset_amount=0, debt_repayment_amount=0, debt_advance_amount=0)
                | models.Q(sale_type="wholesale", partner__isnull=False, payment_status="paid", operation_kind__in=('normal', 'DIGITAL_PRODUCT')), name="sale_debt_requires_paid_partner"),
            models.CheckConstraint(condition=models.Q(debt_offset_amount=0, debt_repayment_amount=0, debt_advance_amount=0)
                | models.Q(cash_received_amount=models.F('total_amount') + models.F('debt_repayment_amount')
                    + models.F('debt_advance_amount') + models.F('extra_cash_amount') - models.F('debt_offset_amount'))
                | (models.Q(debt_repayment_amount=0, debt_advance_amount=0, extra_cash_amount=0, cash_received_amount__gte=0)
                   & models.Q(cash_received_amount__lte=models.F('total_amount') - models.F('debt_offset_amount'))),
                name='sale_partner_payment_reconciles'),
            models.CheckConstraint(condition=models.Q(debt_advance_amount=0) | models.Q(extra_cash_amount=0),
                name='sale_advance_not_extra_revenue'),
            models.CheckConstraint(condition=~models.Q(payment_method="partner_debt") | models.Q(
                sale_type="wholesale", partner__isnull=False, payment_status="paid", total_amount__gt=0,
                cash_received_amount__isnull=False, cash_received_amount=0, extra_cash_amount=0,
                debt_offset_amount=0, debt_repayment_amount=0, debt_advance_amount=0, operation_kind__in=('normal', 'DIGITAL_PRODUCT')),
                name='sale_partner_debt_valid'),
            models.CheckConstraint(
                condition=(
                    ~models.Q(payment_method="undefined")
                    | models.Q(cash_received_amount__isnull=True, extra_cash_amount=0)
                ),
                name="sale_undefined_has_no_received",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        cancelled_at__isnull=True, cancelled_by__isnull=True,
                        cancellation_comment="", refunded_amount=0,
                    )
                    | (
                        models.Q(cancelled_at__isnull=False, cancelled_by__isnull=False)
                        & ~models.Q(cancellation_comment="")
                    )
                ),
                name="sale_cancellation_fields_consistent",
            ),
        ]

    @property
    def customer_display_name(self):
        """Историческое название заказчика и текущее контактное лицо для интерфейса."""
        name = self.partner_name_snapshot or (self.partner.name if self.partner_id else '')
        contact = str(self.partner.contact_person or '').strip() if self.partner_id else ''
        return f'{name} ({contact})' if contact and contact.casefold() != name.casefold() else name

    @property
    def is_partner_debt(self):
        return self.payment_method == self.PaymentMethod.PARTNER_DEBT

    @property
    def debt_charge_amount(self):
        """Новый долг из сохранённых сумм продажи, без пересчёта по текущему балансу партнёра."""
        if self.is_partner_debt:
            return self.total_amount
        if self.payment_method == self.PaymentMethod.PREPAYMENT_ACCOUNT:
            return Decimal('0.00')
        if self.partner_id and self.sale_type == self.SaleType.WHOLESALE and self.cash_received_amount is not None:
            return max(self.total_amount - self.cash_received_amount - self.debt_offset_amount, Decimal('0.00'))
        return Decimal('0.00')

    def get_payment_status_display(self):
        if not self.is_partner_debt and self.payment_status == self.PaymentStatus.PAID and self.debt_charge_amount:
            return 'Частично оплачено, остаток в долг'
        return 'В долг' if self.is_partner_debt else self.PaymentStatus(self.payment_status).label

    @property
    def goods_amount(self):
        return self.total_amount - self.qr_fee_amount

    @property
    def is_cash_payment(self):
        return self.PaymentMethod(self.payment_method).is_cash_payment

    @property
    def is_bank_payment(self):
        return self.PaymentMethod(self.payment_method).is_bank_payment

    @property
    def is_postpayment(self):
        return self.PaymentMethod(self.payment_method).is_postpayment

    @property
    def deferred_trip_prepayment(self):
        if (not self.pk or not self.direct_delivery or self.is_cancelled or
                self.payment_status != self.PaymentStatus.UNPAID):
            return False
        from orders.models import TripOrderOperation
        try:
            operation = self.trip_operation
        except TripOrderOperation.DoesNotExist:
            return False
        return (operation.active and
            operation.calculation.get('payment_method_after_finalization') == self.PaymentMethod.PREPAYMENT_ACCOUNT)

    @property
    def can_select_payment_partner(self):
        return (
            self.sale_type == self.SaleType.WHOLESALE and not self.partner_id
            and self.is_postpayment and self.payment_status == self.PaymentStatus.UNPAID
            and not self.is_cancelled and not self.consignment_report_id
        )

    @property
    def is_completed(self):
        return (
            not self.is_cancelled
            and self.order_status == self.OrderStatus.DELIVERED
            and self.payment_status == self.PaymentStatus.PAID
        )

    @property
    def storefront_source_label(self):
        return {"resource_storefront": "Оптовый сайт", "resource_retail": "Розничный сайт"}.get(self.storefront_source, self.storefront_source)

    @property
    def buyer_contact_methods_label(self):
        labels = {"telegram": "Telegram", "whatsapp": "WhatsApp", "phone": "Звонок по телефону"}
        return ", ".join(labels.get(method, method) for method in self.buyer_contact_methods)

    @property
    def is_cancelled(self):
        return self.cancelled_at is not None

    @property
    def is_postpay_editable(self):
        return (
            not self.is_cancelled
            and self.is_postpayment
            and self.payment_status == self.PaymentStatus.UNPAID
            and self.order_status != self.OrderStatus.DELIVERED
            and not hasattr(self, "yandex_order")
        )

    @property
    def position_count(self):
        if self.sale_type == self.SaleType.CONSIGNMENT and self._related_items("consignment_items"):
            return len(self._related_items("consignment_items"))
        return sum(len(self._related_items(name)) for name in (
            "cd_items", "tech_items", "custom_items", "consignment_items",
        ))

    @property
    def total_units(self):
        if self.sale_type == self.SaleType.CONSIGNMENT and self._related_items("consignment_items"):
            return sum(item.quantity for item in self._related_items("consignment_items"))
        return sum(item.quantity for name in (
            "cd_items", "tech_items", "custom_items", "consignment_items",
        ) for item in self._related_items(name))

    def _related_items(self, name):
        cached = getattr(self, "_prefetched_objects_cache", {}).get(name)
        return cached if cached is not None else getattr(self, name).all()

    def __str__(self):
        return self.visible_id

    def save(self, *args, **kwargs):
        """Разрешает только одно служебное преобразование TMP-id в постоянный номер продажи."""
        if self.pk and self.is_completed:
            from orders.arrival import assert_document_finalized
            assert_document_finalized(self)
        if self.operation_kind == self.OperationKind.DIGITAL_PRODUCT and not str(self.note or "").strip():
            raise ValidationError("Для продажи цифрового товара необходимо заполнить примечание.")
        if self.pk:
            stored = type(self).objects.filter(pk=self.pk).values("visible_id", "completed_at", "direct_delivery", "procurement_prepaid_amount").first()
            if stored and (stored['direct_delivery'] != self.direct_delivery or stored['procurement_prepaid_amount'] != self.procurement_prepaid_amount):
                raise ValidationError('Источник продажи и ранее внесённую оплату изменять нельзя.')
            stored_id = stored["visible_id"] if stored else None
            if stored_id and not stored_id.startswith("TMP-") and stored_id != self.visible_id:
                raise ValidationError("Номер созданной продажи изменять нельзя.")
            if stored and stored["completed_at"] is not None and stored["completed_at"] != self.completed_at:
                raise ValidationError("Дату завершения продажи изменять нельзя.")
        return super().save(*args, **kwargs)


SHOP_WORKER_PAYMENT_METHODS = frozenset({Sale.PaymentMethod.CASH, Sale.PaymentMethod.BANK_ACCOUNT, *QR_FEE_RATES})


class SaleItemBase(models.Model):
    is_direct_delivery = models.BooleanField('Товар прямой поставки', default=False, db_default=False, editable=False)
    trip_cost_row = models.ForeignKey('orders.TripCostRow', on_delete=models.PROTECT, null=True, blank=True, related_name='+', editable=False)
    trip_cost_slot = models.PositiveSmallIntegerField(default=0, db_default=0, editable=False)
    note = models.TextField("Примечание к строке", blank=True, default="")
    quantity = models.PositiveIntegerField("Количество")
    unit_price = models.DecimalField("Цена единицы", max_digits=20, decimal_places=2)
    unit_discount = models.DecimalField(
        "Скидка на единицу", max_digits=20, decimal_places=2, default=0,
    )
    line_total = models.DecimalField("Сумма строки", max_digits=20, decimal_places=2)
    avito_commission_enabled = models.BooleanField(
        "Учитывать комиссию Avito 0,5%", default=False, editable=False,
    )
    avito_commission_amount = models.DecimalField(
        "Комиссия Avito", max_digits=20, decimal_places=2, default=0,
        validators=[MinValueValidator(0)], editable=False,
    )
    unit_cost_snapshot = models.DecimalField(
        "Себестоимость единицы на момент продажи", max_digits=20, decimal_places=2,
        null=True, blank=True, editable=False,
    )
    product_name_snapshot = models.CharField("Название товара", max_length=255)
    article_snapshot = models.CharField("Артикул", max_length=100)

    class Meta:
        abstract = True

    @property
    def effective_unit_price(self):
        return self.unit_price - self.unit_discount

    @property
    def price_adjustment_display(self):
        sign = "+" if self.unit_discount < 0 else "−"
        return f"{sign}{abs(self.unit_discount):.2f}"

    @property
    def revenue_after_avito_commission(self):
        return self.line_total - self.avito_commission_amount

    def save(self, *args, **kwargs):
        if self.pk:
            stored = type(self).objects.filter(pk=self.pk).values(
                "unit_cost_snapshot", "avito_commission_enabled", "avito_commission_amount",
                "sale__completed_at",
                "is_direct_delivery", "trip_cost_row_id", "trip_cost_slot",
            ).first()
            if stored and any(stored[name]!=getattr(self,name) for name in ('is_direct_delivery','trip_cost_row_id','trip_cost_slot')):
                raise ValidationError('Источник строки продажи изменять нельзя.')
            if stored and stored["unit_cost_snapshot"] != self.unit_cost_snapshot and not (
                    getattr(self, '_pending_trip_cost_write', False) and self.trip_cost_row_id
                    and stored['sale__completed_at'] is None and not self.trip_cost_row.arrival.finalized):
                raise ValidationError("Историческую себестоимость продажи изменять нельзя.")
            commission_changed = stored and (
                stored["avito_commission_enabled"] != self.avito_commission_enabled
                or stored["avito_commission_amount"] != self.avito_commission_amount
            )
            if commission_changed and stored["sale__completed_at"] is not None:
                raise ValidationError("Историческую комиссию завершённой продажи изменять нельзя.")
        return super().save(*args, **kwargs)


class SaleCDItem(SaleItemBase):
    """Историческая строка продажи диска: цена, скидка, комиссия, себестоимость и источник."""

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="cd_items", verbose_name="Продажа")
    cd = models.ForeignKey(CD, on_delete=models.PROTECT, related_name="sale_items", verbose_name="CD")

    class Meta:
        verbose_name = "позиция CD в продаже"
        verbose_name_plural = "позиции CD в продажах"
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="sale_cd_quantity_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="sale_cd_price_nonnegative"),
            models.CheckConstraint(
                condition=models.Q(unit_discount__lte=models.F("unit_price")),
                name="sale_cd_discount_valid",
            ),
            models.CheckConstraint(condition=models.Q(line_total__gte=0), name="sale_cd_total_nonnegative"),
            models.CheckConstraint(
                condition=(
                    models.Q(avito_commission_enabled=False, avito_commission_amount=0)
                    | models.Q(avito_commission_enabled=True, avito_commission_amount__gte=1)
                ),
                name="sale_cd_avito_commission_consistent",
            ),
        ]


class SaleTechItem(SaleItemBase):
    """Историческая строка продажи техники; текущая cost карточки её не пересчитывает."""

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="tech_items", verbose_name="Продажа")
    tech = models.ForeignKey(Tech, on_delete=models.PROTECT, related_name="sale_items", verbose_name="Техника")

    class Meta:
        verbose_name = "позиция техники в продаже"
        verbose_name_plural = "позиции техники в продажах"
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="sale_tech_quantity_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="sale_tech_price_nonnegative"),
            models.CheckConstraint(
                condition=models.Q(unit_discount__lte=models.F("unit_price")),
                name="sale_tech_discount_valid",
            ),
            models.CheckConstraint(condition=models.Q(line_total__gte=0), name="sale_tech_total_nonnegative"),
            models.CheckConstraint(
                condition=(
                    models.Q(avito_commission_enabled=False, avito_commission_amount=0)
                    | models.Q(avito_commission_enabled=True, avito_commission_amount__gte=1)
                ),
                name="sale_tech_avito_commission_consistent",
            ),
        ]


class SaleCustomItem(SaleItemBase):
    """Историческая строка продажи без связи с номенклатурой и складом."""

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="custom_items", verbose_name="Продажа")
    article_snapshot = models.CharField("Артикул", max_length=100, default="", blank=True)
    system_product = models.ForeignKey("catalog.SystemProduct", null=True, blank=True, on_delete=models.PROTECT, related_name="sale_items", editable=False)

    def clean(self):
        super().clean()
        if self.system_product_id:
            if self.sale.operation_kind != self.system_product_id:
                raise ValidationError("Цифровые товары и расходы необходимо оформлять отдельной продажей.")
            if self.unit_discount:
                raise ValidationError("Скидка системной позиции не используется; укажите итоговую цену.")
            if self.system_product_id == "EXPENSE" and (self.unit_price or self.line_total or self.avito_commission_amount or self.avito_commission_enabled):
                raise ValidationError("Цена и комиссия расхода должны быть равны нулю.")
        elif self.sale.operation_kind != Sale.OperationKind.NORMAL:
            raise ValidationError("Цифровые товары и расходы необходимо оформлять отдельной продажей.")

    def save(self, *args, **kwargs):
        self.clean()
        if self.pk and self.system_product_id:
            stored = type(self).objects.filter(pk=self.pk, sale__completed_at__isnull=False).values("unit_price", "quantity", "line_total", "system_product_id").first()
            if stored and any(stored[key] != getattr(self, key) for key in stored):
                raise ValidationError("Историческую строку системной операции изменять нельзя.")
        return super().save(*args, **kwargs)

    class Meta:
        verbose_name = "произвольная позиция продажи"
        verbose_name_plural = "произвольные позиции продаж"
        constraints = [
            models.CheckConstraint(condition=(~models.Q(system_product_id="EXPENSE") | models.Q(unit_price=0, unit_discount=0, line_total=0, avito_commission_enabled=False, avito_commission_amount=0)), name="expense_item_no_revenue"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="sale_custom_quantity_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="sale_custom_price_nonnegative"),
            models.CheckConstraint(
                condition=models.Q(unit_discount__lte=models.F("unit_price")),
                name="sale_custom_discount_valid",
            ),
            models.CheckConstraint(condition=models.Q(line_total__gte=0), name="sale_custom_total_nonnegative"),
            models.CheckConstraint(
                condition=(
                    models.Q(avito_commission_enabled=False, avito_commission_amount=0)
                    | models.Q(avito_commission_enabled=True, avito_commission_amount__gte=1)
                ),
                name="sale_custom_avito_commission_consistent",
            ),
            models.CheckConstraint(
                condition=models.Q(unit_cost_snapshot__isnull=False, unit_cost_snapshot__gte=0),
                name="sale_custom_cost_nonnegative",
            ),
            models.CheckConstraint(condition=~models.Q(product_name_snapshot=""), name="sale_custom_name_nonempty"),
        ]


class SaleConsignmentItem(models.Model):
    """Неизменяемый снимок партии реализации, проданной в составе обычной продажи."""

    class ProductKind(models.TextChoices):
        CD = "cd", "CD"
        TECH = "tech", "Tech"

    sale = models.ForeignKey(
        Sale, on_delete=models.PROTECT, related_name="consignment_items", verbose_name="Продажа",
    )
    product_kind = models.CharField("Тип товара", max_length=8, choices=ProductKind.choices)
    cd = models.ForeignKey(
        CD, on_delete=models.PROTECT, related_name="consignment_sale_items", null=True, blank=True,
    )
    tech = models.ForeignKey(
        Tech, on_delete=models.PROTECT, related_name="consignment_sale_items", null=True, blank=True,
    )
    platform = models.ForeignKey(
        SalesPlatform, on_delete=models.PROTECT, related_name="sale_items", verbose_name="Площадка",
    )
    source_stock_id = models.PositiveBigIntegerField("ID партии реализации")
    quantity = models.PositiveIntegerField("Количество")
    unit_price = models.DecimalField("Вознаграждение за единицу", max_digits=20, decimal_places=2)
    line_total = models.DecimalField("Сумма строки", max_digits=20, decimal_places=2)
    unit_cost_snapshot = models.DecimalField(
        "Себестоимость единицы на момент продажи", max_digits=20, decimal_places=2, editable=False,
    )
    product_name_snapshot = models.CharField("Название товара", max_length=255)
    article_snapshot = models.CharField("Артикул", max_length=100)
    platform_name_snapshot = models.CharField("Площадка", max_length=255)

    class Meta:
        verbose_name = "позиция реализации в продаже"
        verbose_name_plural = "позиции реализации в продажах"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(product_kind="cd", cd__isnull=False, tech__isnull=True)
                    | models.Q(product_kind="tech", cd__isnull=True, tech__isnull=False)
                ), name="sale_consignment_exact_product",
            ),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="sale_consignment_qty_positive"),
            models.CheckConstraint(condition=models.Q(unit_price__gte=0), name="sale_consignment_price_nonnegative"),
            models.CheckConstraint(condition=models.Q(unit_cost_snapshot__gte=0), name="sale_consignment_cost_nonnegative"),
            models.UniqueConstraint(
                fields=("sale", "product_kind", "source_stock_id"), name="unique_sale_consignment_stock",
            ),
        ]

    @property
    def product(self):
        return self.cd if self.product_kind == self.ProductKind.CD else self.tech


class MarketPicking(models.Model):
    order = models.OneToOneField('yandex_market.OrderMetadata', on_delete=models.PROTECT, related_name='picking')
    required = models.JSONField(default=dict)
    scanned = models.JSONField(default=dict)
    completed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class MarketScanEvent(models.Model):
    request_id = models.UUIDField(unique=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    barcode = models.CharField(max_length=100)
    order = models.ForeignKey('yandex_market.OrderMetadata', on_delete=models.PROTECT, null=True)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class MarketPrintJob(models.Model):
    request_id = models.UUIDField(default=uuid.uuid4, unique=True)
    order = models.ForeignKey('yandex_market.OrderMetadata', on_delete=models.PROTECT, related_name='print_jobs')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    ready_after_print = models.BooleanField(default=False)
    state = models.CharField(max_length=24, default='pending')
    document = models.ForeignKey('yandex_market.LabelDocument', on_delete=models.PROTECT, null=True)
    refresh_job = models.ForeignKey('yandex_market.SyncJob', on_delete=models.PROTECT, null=True, related_name='+')
    boxes_job = models.ForeignKey('yandex_market.SyncJob', on_delete=models.PROTECT, null=True, related_name='+')
    ready_job = models.ForeignKey('yandex_market.SyncJob', on_delete=models.PROTECT, null=True, related_name='+')
    printer_name = models.CharField(max_length=200)
    print_backend = models.CharField(max_length=12, default='native', db_default='native')
    agent = models.ForeignKey('sales.PrintAgent', on_delete=models.PROTECT, null=True, editable=False)
    agent_claim = models.UUIDField(null=True, editable=False)
    agent_claimed_at = models.DateTimeField(null=True, editable=False)
    document_digest = models.CharField(max_length=64, blank=True, default='', db_default='', editable=False)
    printer_job_id = models.PositiveIntegerField(null=True)
    spooled_at = models.DateTimeField(null=True)
    printed_at = models.DateTimeField(null=True)
    last_error = models.TextField(blank=True)
    lease = models.UUIDField(null=True)
    leased_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['order'], condition=models.Q(ready_after_print=True),
                      name='one_market_automatic_print_per_order')]


class MarketOrderAttention(models.Model):
    """Оповещение сотрудника об отдельном событии по заказу Маркета."""
    class Kind(models.TextChoices):
        NEW = 'new', 'Заказ Яндекса'
        CANCELLED = 'cancelled', 'Отмена заказа Яндекса'
        RETURNED = 'returned', 'Возврат заказа Яндекса'

    order = models.ForeignKey('yandex_market.OrderMetadata', on_delete=models.PROTECT,
        related_name='attention_events', verbose_name='Заказ Маркета')
    kind = models.CharField('Вид события', max_length=10, choices=Kind.choices, default=Kind.NEW)
    notification_started_at = models.DateTimeField('Начало оповещений', default=timezone.now, editable=False)
    acknowledged_at = models.DateTimeField('Принят сотрудником', null=True, blank=True, editable=False)
    acknowledged_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='acknowledged_market_orders', editable=False)

    class Meta:
        verbose_name = 'внутреннее подтверждение заказа Маркета'
        verbose_name_plural = 'внутренние подтверждения заказов Маркета'
        indexes = [models.Index(fields=['acknowledged_at', 'notification_started_at'], name='market_attention_pending')]
        constraints = [models.CheckConstraint(condition=(
            models.Q(acknowledged_at__isnull=True, acknowledged_by__isnull=True)
            | models.Q(acknowledged_at__isnull=False, acknowledged_by__isnull=False)
        ), name='market_attention_ack_complete'),
            models.UniqueConstraint(fields=['order', 'kind'], name='market_attention_order_kind_unique')]

    @property
    def label(self):
        return f'{self.get_kind_display()} №{self.order.order_id}'

    @property
    def ack_label(self):
        return 'Заказ принят' if self.kind == self.Kind.NEW else 'Подтвердить'


from .avito_order_models import AvitoBrowserOrder, AvitoShippingPrintJob  # noqa: E402,F401
from .sale_label_models import SaleLabelPrintJob  # noqa: E402,F401
