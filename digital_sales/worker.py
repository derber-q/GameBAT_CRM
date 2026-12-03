"""Независимый пассивный получатель с арендой, остановкой и фиксированным transport."""
import base64
import logging
from datetime import timedelta
from html import escape
import re
import time
from django.core.exceptions import ValidationError, ImproperlyConfigured
from django.db import transaction, close_old_connections, OperationalError, connections
from django.db.models import Q
from django.utils import timezone
from core.db_retry import retry_database_lock
from core.external_policy import require_live_operation
from integrations.worker_runtime import AlreadyRunning
from telegram_bots.client import TelegramClient, TelegramError
from telegram_bots.connection import initialize_connection
from .configuration import read_token, expected_status
from .models import DigitalBot, SupplierMessage, Supplier, AuditEvent
from .crypto import decrypt, encrypt
from .ingestion import accept_update, _refresh

MAX_FILE = 5 * 1024 * 1024
ACCESS_CHECK_SECONDS = 60
ACCESS_ERRORS = frozenset(('supplier_chat_access', 'supplier_chat_privacy'))
logger=logging.getLogger('gamebat.business')


def background_step(name,callback):
    """Сбой вспомогательного API не отключает приём Telegram-команд и их ответы."""
    try:
        return callback()
    except (TelegramError,ImproperlyConfigured,ValidationError) as error:
        logger.warning('digital_background_failed step=%s category=%s',name,
                       getattr(error,'category',type(error).__name__))
        return False


class SupplierClient(TelegramClient):
    def call(self, method, data=None, *, files=None):
        field = {'sendMessage': 'text', 'editMessageText': 'text', 'sendPhoto': 'caption',
                 'sendDocument': 'caption', 'editMessageCaption': 'caption'}.get(method)
        if field and data and not data.get('parse_mode') and not data.get('entities') and not data.get('caption_entities'):
            text = data.get(field)
            pattern = r'(?<![\w-])D-[0-9]{6,}(?![\w-])'
            if isinstance(text, str) and re.search(pattern, text):
                # Экранируем исходник целиком: реквизиты и текст покупателя остаются буквальными.
                text = re.sub(pattern, lambda match: '<code>'+match[0]+'</code>', escape(text))
                data = {**data, field: text, 'parse_mode': 'HTML'}
        return super().call(method, data, files=files)

    def download(self, file_id):
        require_live_operation('digital_file_download')
        metadata = self.call('getFile', {'file_id': file_id})
        if not isinstance(metadata, dict):
            raise TelegramError('invalid_response')
        path = metadata.get('file_path', '')
        size = metadata.get('file_size', 0)
        if (not isinstance(path, str) or not re.fullmatch(r'[A-Za-z0-9_/.-]{1,500}', path)
                or '..' in path or path.startswith('/') or type(size) is not int or not 0 <= size <= MAX_FILE):
            raise TelegramError('file_size_or_path')
        import requests
        try:
            with self._session.get(f'https://api.telegram.org/file/bot{self._token}/{path}',
                    stream=True, timeout=(5, 30), allow_redirects=False) as response:
                if response.status_code != 200:
                    raise TelegramError('download_refused')
                content = bytearray()
                for chunk in response.iter_content(65536):
                    content.extend(chunk)
                    if len(content) > MAX_FILE:
                        raise TelegramError('file_too_large')
                return bytes(content)
        except requests.RequestException:
            raise TelegramError('download_network') from None


@retry_database_lock
@transaction.atomic
def lease(owner, *, release=False):
    bot = DigitalBot.objects.select_for_update().get(pk=1)
    if bot.lease_owner and bot.lease_owner != owner and bot.lease_until and bot.lease_until > timezone.now():
        raise AlreadyRunning('Цифровой бот уже обслуживается')
    bot.lease_owner = None if release else owner
    bot.lease_until = None if release else timezone.now() + timedelta(seconds=180)
    bot.save(update_fields=['lease_owner', 'lease_until'])


def download_one(client, owner):
    event = SupplierMessage.objects.filter(attachment_state='pending').filter(
        Q(order__isnull=True) | Q(order__ignored_at__isnull=True) & ~Q(order__state='cancelled')).order_by('pk').first()
    if not event:
        return
    payload = decrypt(event.encrypted_payload)
    file = payload.get('file', {})
    try:
        if not file.get('file_id') or file.get('file_size', 0) and file['file_size'] > MAX_FILE:
            raise TelegramError('file_too_large')
        content = client.download(file['file_id'])
        payload['attachments'] = [{'name': file.get('file_name') or 'file', 'mime': file.get('mime_type') or 'application/octet-stream',
                                   'data': base64.b64encode(content).decode('ascii')}]
        encrypted, state = encrypt(payload), 'done'
    except TelegramError:
        encrypted, state = event.encrypted_payload, 'error'
    with transaction.atomic():
        bot = DigitalBot.objects.select_for_update().get(pk=1)
        if bot.lease_owner != owner or not bot.lease_until or bot.lease_until <= timezone.now():
            return
        event = SupplierMessage.objects.select_for_update().get(pk=event.pk)
        if event.attachment_state != 'pending' or event.order_id and event.order.processing_stopped:
            return  # Отмена во время сетевого запроса не должна вернуть вложение в обработку.
        event.encrypted_payload, event.attachment_state = encrypted, state
        event.save(update_fields=['encrypted_payload', 'attachment_state'])
        if event.order_id and state == 'done':
            order = event.order
            if order.review_reason == 'Ожидается безопасное сохранение вложения':
                order.review_reason = ''
                order.save(update_fields=['review_reason'])
                _refresh(order)
            # Файл мог сохраниться уже после готовности поставщика. Обновляем
            # результат заявки и кнопки, не создавая продажу и не повторяя закупку.
            from .request_matching import observe
            observe(order,event)


def _supplier_chat_error(client, me):
    """Успешный getUpdates не доказывает доступ к сообщениям настроенного поставщика."""
    chats = sorted({chat for supplier in Supplier.objects.all() for chat in supplier.chat_ids})
    if not chats:
        return ''
    current = client.call('getMe')
    if not isinstance(current, dict) or current.get('id') != me.get('id'):
        raise TelegramError('wrong_bot')
    for chat in chats:
        try:
            member = client.call('getChatMember', {'chat_id': chat, 'user_id': current['id']})
        except TelegramError as exc:
            if exc.category in ('forbidden', 'refused'):
                return 'supplier_chat_access'
            raise
        if not isinstance(member, dict):
            raise TelegramError('invalid_response')
        status = member.get('status')
        if status in ('administrator', 'creator'):
            continue
        if status != 'member' and not (status == 'restricted' and member.get('is_member') is True):
            return 'supplier_chat_access'
        if current.get('can_read_all_group_messages') is not True:
            return 'supplier_chat_privacy'
    return ''


@retry_database_lock
@transaction.atomic
def _record_poll_result(access_error):
    bot = DigitalBot.objects.select_for_update().get(pk=1)
    previous = bot.error_category
    bot.last_poll_at = timezone.now()
    bot.error_category = access_error
    if not access_error:
        bot.last_success_at = bot.last_poll_at
    if access_error and previous != access_error:
        AuditEvent.objects.create(kind='supplier_access_lost', detail=access_error)
        from .notifications import enqueue_alert
        enqueue_alert(f'supplier_access:{access_error}:{bot.next_update_id}',
            'Цифровой бот не может читать все сообщения группы поставщика. '
            'Проверьте его присутствие в группе и Privacy Mode. Приём заказов не подтверждён.')
    elif not access_error and previous in ACCESS_ERRORS:
        AuditEvent.objects.create(kind='supplier_access_restored')
    bot.save(update_fields=['last_poll_at', 'last_success_at', 'error_category'])


def run_polling(owner, stop, *, client_factory=SupplierClient, once=False, health=None):
    require_live_operation('digital_polling')
    if expected_status() != 'required':
        return
    token = read_token()
    lease(owner)
    client = client_factory(token)
    try:
        bot = DigitalBot.objects.get(pk=1)
        me = initialize_connection(client, bot.username, stop, once=once, renew=lambda: lease(owner),
            health=health, keep_running=lambda: expected_status() == 'required')
        if me is None:
            return
        from .chat_balances import process_command, publish_one, recover_publications
        from digital_prices.dispatch import recover_dispatches, ensure_latest_dispatches, publish_one as publish_price
        from digital_shop.telegram import process_one as process_shop_message
        from digital_shop.execution import process_one as process_purchase, publish_result, recover_results, poll_orders
        from digital_shop.models import ChatEvent, PurchaseIntent
        from . import request_delivery
        from .request_models import CustomerRequestMessage
        from .request_service import config as request_config, ensure_staff as ensure_request_staff
        request_delivery.recover(owner)
        if request_config():
            ensure_request_staff()
            request_delivery.refresh_existing_cards()
            request_delivery.configure_commands(client)
            request_delivery.ensure_menus()
        recover_results()
        for event in ChatEvent.objects.filter(state='processing'):
            event.state, event.encrypted_payload = 'uncertain', ''
            event.save(update_fields=['state', 'encrypted_payload'])
        from digital_shop.models import Cart
        for cart in Cart.objects.filter(state='quote_pending'):
            cart.state = 'credentials'
            cart.save(update_fields=['state'])
        failures = 0
        background_index = 0
        next_access_check, access_error = 0, ''
        while not stop.is_set() and expected_status() == 'required':
            close_old_connections()
            lease(owner)
            try:
                # Один исполнитель: незавершённый этап прошлого цикла мог остаться
                # после ошибки БД уже после сетевой отправки. Не отправляем его вслепую.
                request_delivery.recover(owner)
                bot = DigitalBot.objects.get(pk=1)
                from .models import BalanceChatCommand, BalanceChatPublication
                from digital_prices.models import BuyerPriceDispatch
                busy = (BalanceChatCommand.objects.filter(state='queued').exists() or BalanceChatPublication.objects.filter(state='queued').exists()
                        or BuyerPriceDispatch.objects.filter(state__in=('queued', 'pinning')).exists()
                        or CustomerRequestMessage.objects.filter(state='queued').exists()
                        or ChatEvent.objects.filter(state='queued').exists()
                        or PurchaseIntent.objects.filter(state__in=['queued', 'uncertain', 'processing', 'submitting']).exists())
                updates = client.call('getUpdates', {'offset': bot.next_update_id, 'timeout': 1 if busy else 20, 'limit': 30,
                                                     'allowed_updates': ['message', 'edited_message', 'my_chat_member', 'callback_query']})
                if not isinstance(updates, list):
                    raise TelegramError('invalid_response')
                for update in updates:
                    if stop.is_set():
                        break
                    lease(owner)
                    accept_update(update, owner=owner)
                    callback=update.get('callback_query') or {}
                    if str(callback.get('data','')).startswith('dr:'):
                        try: client.call('answerCallbackQuery',{'callback_query_id':callback['id']})
                        except TelegramError: pass
                # Сначала отвечаем на только что полученные команды. Карточки сотрудников
                # не задерживают приглашение покупателя и отправку принятого заказа.
                request_delivery.drain(client,owner,renew=lambda:lease(owner))
                recover_publications()
                recover_dispatches()
                ensure_latest_dispatches()
                from .api_worker import sync_one
                from .supplier_operations import process_pending as process_supplier_receipts
                steps=(
                    ('shop_message',lambda:process_shop_message(client,renew=lambda:lease(owner))),
                    ('poll_orders',lambda:poll_orders(renew=lambda:lease(owner))),
                    ('sync_api',lambda:sync_one(renew=lambda:lease(owner))),
                    ('purchase',lambda:process_purchase(renew=lambda:lease(owner))),
                    ('shop_result',lambda:publish_result(client)),
                    ('balance_command',lambda:process_command(client,me.get('id'))),
                    ('balance_publication',lambda:publish_one(client,owner=owner,bot_id=me.get('id'))),
                    ('price_publication',lambda:publish_price(client,owner=owner,bot_id=me.get('id'),renew=lambda:lease(owner))),
                    ('supplier_receipts',lambda:process_supplier_receipts()),
                )
                # Между двумя чтениями Telegram — только один фоновый этап,
                # чтобы цепочка API/рассылок не отнимала у команд несколько минут.
                name,step=steps[background_index % len(steps)]
                background_index+=1
                if not stop.is_set():
                    lease(owner)
                    background_step(name,step)
                download_one(client, owner)
                if time.monotonic() >= next_access_check:
                    access_error = _supplier_chat_error(client, me)
                    next_access_check = time.monotonic() + ACCESS_CHECK_SECONDS
                _record_poll_result(access_error)
                if health:
                    health.progress(verified=not access_error, error=access_error)
                failures = 0
            except (TelegramError, ImproperlyConfigured, ValidationError) as exc:
                bot = DigitalBot.objects.get(pk=1)
                bot.error_category = getattr(exc, 'category', 'configuration')
                bot.last_poll_at = timezone.now()
                bot.save(update_fields=['error_category', 'last_poll_at'])
                if health:
                    health.progress(verified=False, error=bot.error_category)
                failures = min(failures + 1, 6)
                # Продолжаем пассивный приём после временного сбоя сети, сохраняя offset.
                if bot.error_category in ('wrong_bot', 'unauthorized', 'conflict', 'webhook', 'configuration'):
                    return  # Автономный цикл повторит проверку личности и перечитает токен.
                if not once:
                    stop.wait(min(60, 5 * 2**failures))
            except OperationalError:
                if health:
                    health.progress(verified=False, error='database')
                if not once:
                    stop.wait(2)
            if once:
                break
    except TelegramError as exc:
        bot = DigitalBot.objects.get(pk=1)
        bot.error_category = exc.category
        bot.save(update_fields=['error_category'])
        if health:
            health.progress(verified=False, error=exc.category)
        # Не ждём вмешательства в вечном blocked-цикле: после освобождения
        # аренды командный цикл повторит подключение, без повторной закупки.
    finally:
        client.close()
        lease(owner, release=True)
        connections.close_all()
