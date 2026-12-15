"""Автоматическая отправка накладной и стикера покупателю оптового бота."""

import json

import pymupdf
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.urls import reverse

from sales.invoice_excel import sale_invoice_document
from sales.models import Sale
from sales.sale_labels import SALE_CODE, render_label
from telegram_bots.client import TelegramError

from .models import BotConfig, Customer, Delivery


@receiver(post_save, sender=Sale, dispatch_uid='wholesale_bot_queue_new_sale')
def queue_new_sale(sender, instance, created, raw, update_fields, **kwargs):
    # Штатные сервисы сначала сохраняют TMP, затем в той же транзакции назначают номер.
    if (raw or (not created and (not update_fields or 'visible_id' not in update_fields))
            or not instance.partner_id or instance.operation_kind != Sale.OperationKind.NORMAL
            or instance.is_cancelled or not SALE_CODE.fullmatch(instance.visible_id)):
        return
    if not BotConfig.objects.filter(pk=1, enabled=True).exists():
        return
    customers = Customer.objects.filter(
        partner_id=instance.partner_id, partner__is_archived=False, status=Customer.Status.AUTHORIZED,
    )
    for customer in customers.only('pk', 'revision'):
        Delivery.objects.get_or_create(
            key=f'sale-files:{instance.pk}:{customer.pk}',
            defaults={'sale': instance, 'customer': customer, 'customer_revision': customer.revision},
        )


def send_sale_files(client, row):
    sale = row.sale
    if row.document is None or row.pickup_label is None:
        base = settings.DIGITAL_SALES_CRM_URL.rstrip('/')
        url = base + reverse('sales:detail', args=[sale.pk])
        row.filename, row.document = sale_invoice_document(sale, sale_url=url)
        with pymupdf.open(stream=render_label(sale.visible_id, url), filetype='pdf') as pdf:
            row.pickup_label = pdf[0].get_pixmap(dpi=300, alpha=False).tobytes('png')
        row.text = (
            f'Продажа № {sale.visible_id}\nСумма: {sale.total_amount:.2f} ₽\n'
            f'Оплата: {sale.get_payment_status_display()}\n\n'
            'Для самовывоза покажите этот код.'
        )
        row.save(update_fields=['filename', 'document', 'pickup_label', 'text'])
    chat_id = row.customer.telegram_id
    if row.pickup_message_id is None:
        result = client.call('sendPhoto', {'chat_id': chat_id, 'caption': row.text}, files={
            'photo': (f'{sale.visible_id}.png', bytes(row.pickup_label), 'image/png'),
        })
        message_id = result.get('message_id') if isinstance(result, dict) else None
        if type(message_id) is not int or not 0 < message_id < 2**63:
            raise TelegramError('invalid_response', uncertain=True)
        row.pickup_message_id = message_id
        row.save(update_fields=['pickup_message_id'])
    client.call('sendDocument', {
        'chat_id': chat_id, 'reply_parameters': json.dumps({'message_id': row.pickup_message_id}),
    }, files={'document': (
        row.filename, bytes(row.document), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )})
