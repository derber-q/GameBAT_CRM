"""Bot API: повтор чтения после разрыва; отправки с неизвестным результатом не повторяются."""
import json
import logging
from pathlib import Path
import requests
from django.conf import settings
from core.external_policy import require_live_operation
from .transport import transport_reason

logger = logging.getLogger('gamebat.business')


class TelegramError(Exception):
    def __init__(self, category, *, uncertain=False, method='', status_code=None, transport_reason=''):
        self.category, self.uncertain = category, uncertain
        self.method = method
        self.status_code = status_code if type(status_code) is int else None
        self.transport_reason = transport_reason
        super().__init__('Telegram: ' + category)


class TelegramClient:
    # Повторяется ровно тот же offset. Отправки, правки и финансовые команды
    # отсутствуют в списке: после обрыва их результат может быть неизвестен.
    READ_METHODS = frozenset(('getMe', 'getWebhookInfo', 'getUpdates', 'getFile',
                             'getChatMember', 'getChat', 'getMyCommands', 'getChatMenuButton'))
    METHODS = frozenset(['getMe', 'getWebhookInfo', 'getUpdates', 'sendMessage', 'sendDocument', 'sendPhoto', 'answerCallbackQuery', 'editMessageText', 'editMessageCaption', 'editMessageReplyMarkup', 'getFile', 'getChatMember', 'getChat', 'pinChatMessage', 'unpinChatMessage', 'deleteMessage', 'setMyCommands', 'getMyCommands', 'setChatMenuButton', 'getChatMenuButton'])

    def __init__(self, token, session=None):
        require_live_operation('telegram_client')
        self._token = token
        self._owns_session = session is None
        self._session = session or requests.Session()

    def _request(self, method, data, files, sending):
        attempts = 2 if method in self.READ_METHODS else 1
        for attempt in range(1, attempts + 1):
            try:
                return self._session.post(f'https://api.telegram.org/bot{self._token}/{method}',
                    json=data if files is None else None, data=data if files else None, files=files,
                    timeout=(5, 65 if sending else 30 if method == 'getUpdates' else 12), allow_redirects=False)
            except requests.RequestException as exc:
                category = 'timeout' if isinstance(exc, requests.Timeout) else 'network'
                reason = transport_reason(exc)
                retry = attempt < attempts
                logger.warning('telegram_transport_failed method=%s category=%s reason=%s attempt=%s retry=%s',
                               method, category, reason, attempt, retry)
                # После смены VPN-маршрута прежний пул TCP может быть непригоден.
                # Новый запрос чтения получает новое соединение, не ждёт backoff worker.
                self._session.close()
                if self._owns_session:
                    self._session = requests.Session()
                if not retry:
                    raise TelegramError(category, uncertain=sending, method=method,
                                        transport_reason=reason) from None

    def call(self, method, data=None, *, files=None):
        require_live_operation('telegram_api')
        if method not in self.METHODS:
            raise ValueError('Недопустимый метод Telegram')
        sending = method in ('sendDocument', 'sendPhoto', 'sendMessage')
        response = self._request(method, data, files, sending)
        try:
            payload = response.json()
        except ValueError:
            logger.warning('telegram_response_invalid method=%s http_status=%s', method, response.status_code)
            raise TelegramError('invalid_response', uncertain=sending, method=method,
                                status_code=response.status_code) from None
        if not isinstance(payload, dict) or not payload.get('ok'):
            if (method == 'unpinChatMessage' and isinstance(payload, dict) and payload.get('error_code') == 400
                    and any(reason in str(payload.get('description', '')).lower()
                            for reason in ('message to unpin not found', 'message is not pinned', 'message not found'))):
                return True  # Известного закрепа уже нет: повтор завершает то же действие.
            editing = method in ('editMessageText', 'editMessageCaption', 'editMessageReplyMarkup')
            if (editing and isinstance(payload, dict) and payload.get('error_code') == 400
                    and any(reason in str(payload.get('description', '')).lower()
                            for reason in ('message to edit not found', "message can't be edited"))):
                raise TelegramError('message_missing', method=method, status_code=response.status_code) from None
            if (editing and isinstance(payload, dict)
                    and payload.get('error_code') == 400 and 'message is not modified' in str(payload.get('description', '')).lower()):
                return {'message_id': data['message_id']}
            code = payload.get('error_code', response.status_code) if isinstance(payload, dict) else response.status_code
            category = {401: 'unauthorized', 403: 'forbidden', 409: 'conflict', 429: 'rate_limited'}.get(code, 'refused')
            if code == 400 and isinstance(payload, dict):
                description = str(payload.get('description', '')).lower()
                # Только фиксированные категории: описание Telegram может содержать секреты.
                for fragment, reason in (
                    ('chat not found', 'chat_not_found'), ('chat was upgraded', 'chat_migrated'),
                    ("can't parse entities", 'caption_format'), ('caption is too long', 'caption_too_long'),
                    ('photo_invalid_dimensions', 'invalid_image'), ('image_process_failed', 'invalid_image'),
                    ('not enough rights', 'send_permission'), ('need administrator rights', 'send_permission'),
                ):
                    if fragment in description:
                        category = reason
                        break
            raise TelegramError(category, uncertain=sending and (not isinstance(code, int) or code >= 500),
                                method=method, status_code=response.status_code)
        if not 200 <= response.status_code < 300 or 'result' not in payload:
            raise TelegramError('invalid_response', uncertain=sending, method=method, status_code=response.status_code)
        return payload['result']

    def message(self, chat_id, text, reply_markup=None):
        data = {'chat_id': chat_id, 'text': text}
        if reply_markup:
            data['reply_markup'] = reply_markup
        return self.call('sendMessage', data)

    def document(self, chat_id, filename, content):
        return self.call('sendDocument', {'chat_id': chat_id},
            files={'document': (filename, content, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')})

    def menu_photo(self, chat_id, caption, reply_markup):
        """Отправляет баннер сразу с inline-кнопками одним запросом Telegram."""
        content = (Path(settings.BASE_DIR) / 'static/img/staff-bot-logo.png').read_bytes()
        return self.call('sendPhoto', {'chat_id': chat_id, 'caption': caption,
            'reply_markup': json.dumps(reply_markup)},
            files={'photo': ('resource-logo.png', content, 'image/png')})

    def photo(self, chat_id, filename, content, *, caption='', parse_mode=None):
        if type(chat_id) is not int or chat_id <= 0 or not bytes(content).startswith(b'\x89PNG\r\n\x1a\n') or len(content) >= 10*1024*1024:
            raise ValueError('Требуется личный получатель и PNG допустимого размера')
        data = {'chat_id': chat_id}
        if caption:
            data['caption'] = caption
        if parse_mode:
            data['parse_mode'] = parse_mode
        return self.call('sendPhoto', data, files={'photo': (filename, content, 'image/png')})

    def image_document(self, chat_id, filename, content, *, caption='', parse_mode=None):
        """Высокий PNG без ограничения размеров фотографии и без перекодирования."""
        if type(chat_id) is not int or chat_id <= 0 or not bytes(content).startswith(b'\x89PNG\r\n\x1a\n') or len(content) >= 50*1024*1024:
            raise ValueError('Требуется личный получатель и PNG допустимого размера')
        data = {'chat_id': chat_id}
        if caption:
            data['caption'] = caption
        if parse_mode:
            data['parse_mode'] = parse_mode
        return self.call('sendDocument', data, files={'document': (filename, content, 'image/png')})

    def close(self):
        self._session.close()
