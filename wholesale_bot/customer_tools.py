"""Личные отчёты, покупки и балансы оптового клиента."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction

from consignment.excel import generate_consignment_xlsx
from consignment.reports import create_report_sale, import_report
from core.db_retry import retry_database_lock
from sales.models import Sale

from .models import Audit, Delivery, OrderAttention
from .services import active_customer, enqueue, operator, require_accepting


REPORT = 'Скачать список реализации'
PURCHASES = 'Мои незавершённые покупки'
BALANCE = 'Мой баланс'
REPORT_SHEET = '_resource_report'


def _scope(customer):
    return {'customer_id': customer.pk, 'partner_id': customer.partner_id, 'revision': customer.revision}


def _platform(customer):
    if not customer.partner.platform_id:
        raise ValidationError('У вашего аккаунта нет привязанной площадки реализации.')
    return customer.partner.platform


@retry_database_lock
@transaction.atomic
def issue_report(*, customer_id, event_id):
    _config, actor = operator()
    customer = active_customer(customer_id)
    platform = _platform(customer)
    if not any(actor.has_perm(f'consignment.view_{kind}consignmentstock') for kind in ('cd', 'tech')):
        raise ValidationError('Выгрузка реализации временно недоступна. Обратитесь к сотруднику ReSOURCE.')
    key = f'consignment-file:{event_id}:{platform.pk}'
    if Delivery.objects.filter(key=key).exists():
        return
    content = generate_consignment_xlsx(platform=platform, user=actor, bot_scope=_scope(customer))
    enqueue(customer, key, text=(
        'Укажите только «Количество реализованного» и отправьте XLSX обратно в этот чат. '
        'Бот создаст незавершённую продажу по заполненным строкам.'
    ), document=content, filename='ReSOURCE-Реализация.xlsx')


@retry_database_lock
@transaction.atomic
def receive_report(*, customer_id, event_id, content):
    _config, actor = operator()
    customer = active_customer(customer_id)
    platform = _platform(customer)
    event_marker = f'event={event_id};'
    if Audit.objects.filter(customer=customer, kind='consignment_sale_created', detail__startswith=event_marker).exists():
        return
    draft = import_report(
        upload=SimpleUploadedFile('report.xlsx', content),
        platform_id=platform.pk, actor=actor, bot_scope=_scope(customer),
    )
    if any(row['sold'] and Decimal(row['current_price']) != Decimal(row['price']) for row in draft['rows']):
        raise ValidationError('Вознаграждение изменилось. Скачайте новый список реализации и заполните его повторно.')
    sale = create_report_sale(
        actor=actor, draft=draft, partner_id=customer.partner_id, delivered=True,
        note='Telegram — отчёт реализации оптового бота ReSOURCE',
    )
    OrderAttention.objects.get_or_create(sale=sale)
    Audit.objects.create(customer=customer, actor=actor, kind='consignment_sale_created',
                         detail=f'{event_marker}report={draft["report_id"]};sale={sale.pk}')


@retry_database_lock
@transaction.atomic
def send_open_purchases(*, customer_id, event_id):
    require_accepting()
    customer = active_customer(customer_id)
    purchases = Sale.objects.filter(
        partner_id=customer.partner_id, cancelled_at__isnull=True,
        operation_kind=Sale.OperationKind.NORMAL,
        sale_type__in=(Sale.SaleType.WHOLESALE, Sale.SaleType.CONSIGNMENT),
    ).exclude(order_status=Sale.OrderStatus.DELIVERED, payment_status=Sale.PaymentStatus.PAID)
    lines = []
    for sale in purchases.order_by('-created_at', '-pk').iterator():
        kind = ' · Реализация' if sale.consignment_report_id or sale.sale_type == Sale.SaleType.CONSIGNMENT else ''
        lines.append(
            f'№ {sale.visible_id}{kind} · {sale.total_amount:.2f} ₽\n'
            f'Доставка: {sale.get_order_status_display()} · Оплата: {sale.get_payment_status_display()}'
        )
    text = 'Ваши незавершённые покупки\n\n' + '\n\n'.join(lines) if lines else 'У вас нет незавершённых покупок.'
    enqueue(customer, f'open-purchases:{event_id}', text=text)


@retry_database_lock
@transaction.atomic
def request_balance(*, customer_id, event_id):
    require_accepting()
    customer = active_customer(customer_id)
    # Суммы и список связанных покупателей читаются перед доставкой.
    enqueue(customer, f'customer-balance:{event_id}')


def balance_text(partner):
    creditor = partner.creditor
    debt = creditor.current_debt
    direction = 'вы должны GameBAT' if debt > 0 else 'GameBAT должен вам' if debt < 0 else 'нет задолженности'
    rows = [
        f'Ваш баланс: {debt:.2f} ₽ ({direction})',
        f'Баланс предоплат: {creditor.prepayment_balance:.2f} ₽',
    ]
    if partner.digital_buyer_id:
        rows.append(f'Баланс для цифровых покупок: {partner.digital_buyer.balance:.2f} ₽')
    return '\n'.join(rows)
