"""Разрывы Telegram воспроизводятся фиктивным HTTP; отправки не повторяются."""
from http.client import RemoteDisconnected
import socket
from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings

from .client import TelegramClient, TelegramError


@override_settings(GAMEBAT_ENV='local_live')
class TelegramTransportRecoveryTests(SimpleTestCase):
    def response(self, result):
        response = Mock(status_code=200)
        response.json.return_value = {'ok': True, 'result': result}
        return response

    def test_safe_read_reconnects_once_with_exact_same_offset(self):
        for method, result in (('getUpdates', [{'update_id': 12}]), ('getMe', {'id': 42})):
            with self.subTest(method=method):
                session = Mock()
                session.post.side_effect = [requests.ConnectionError(RemoteDisconnected('secret')), self.response(result)]
                client = TelegramClient('synthetic-token', session)
                data = {'offset': 12, 'timeout': 20}
                self.assertEqual(client.call(method, data), result)
                self.assertEqual(session.post.call_count, 2)
                self.assertEqual(session.post.call_args_list[0], session.post.call_args_list[1])
                session.close.assert_called_once()

    def test_owned_session_is_replaced_after_vpn_drops_connection(self):
        first, second = Mock(), Mock()
        first.post.side_effect = requests.ConnectionError('secret')
        second.post.return_value = self.response([])
        with patch('telegram_bots.client.requests.Session', side_effect=[first, second]):
            client = TelegramClient('synthetic-token')
            self.assertEqual(client.call('getUpdates', {'offset': 20, 'timeout': 20}), [])
        first.close.assert_called_once()
        second.post.assert_called_once()

    def test_repeated_outage_is_bounded_and_exposes_only_fixed_reason(self):
        session = Mock()
        session.post.side_effect = requests.ConnectionError(socket.gaierror(-2, 'secret-host'))
        with self.assertLogs('gamebat.business', level='WARNING') as logs:
            with self.assertRaises(TelegramError) as caught:
                TelegramClient('synthetic-token', session).call('getUpdates', {'offset': 20})
        self.assertEqual(session.post.call_count, 2)
        self.assertEqual(caught.exception.category, 'network')
        self.assertEqual(caught.exception.transport_reason, 'dns')
        self.assertFalse(caught.exception.uncertain)
        self.assertNotIn('secret', str(logs.output) + str(caught.exception))
        self.assertNotIn('synthetic-token', str(logs.output))

    def test_sends_and_mutations_never_retry_on_transport_failure(self):
        for method in ('sendMessage', 'sendPhoto', 'sendDocument', 'editMessageText', 'deleteMessage', 'pinChatMessage'):
            with self.subTest(method=method):
                session = Mock()
                session.post.side_effect = requests.ReadTimeout('secret')
                with self.assertRaises(TelegramError) as caught:
                    TelegramClient('synthetic-token', session).call(method, {'text': 'secret-credentials'})
                session.post.assert_called_once()
                self.assertEqual(caught.exception.uncertain, method.startswith('send'))
                self.assertEqual(caught.exception.transport_reason, 'read_timeout')

    def test_conflict_and_invalid_token_are_not_hidden_by_retry(self):
        for code in (401, 409):
            session = Mock()
            session.post.return_value.status_code = code
            session.post.return_value.json.return_value = {'ok': False, 'error_code': code}
            with self.assertRaises(TelegramError):
                TelegramClient('synthetic-token', session).call('getUpdates')
            session.post.assert_called_once()

    def test_invalid_json_is_distinguished_from_socket_failure_without_logging_body(self):
        session = Mock()
        session.post.return_value.status_code = 502
        session.post.return_value.json.side_effect = ValueError('secret-upstream-body')
        with self.assertLogs('gamebat.business', level='WARNING') as logs:
            with self.assertRaises(TelegramError) as caught:
                TelegramClient('synthetic-token', session).call('getUpdates')
        self.assertEqual(caught.exception.category, 'invalid_response')
        self.assertEqual(caught.exception.status_code, 502)
        self.assertNotIn('secret', str(logs.output))

    def test_failed_connection_chain_does_not_leak_sensitive_url(self):
        from .transport import transport_reason
        for original, reason in ((ConnectionResetError(104, 'secret'), 'connection_reset'),
                                 (RemoteDisconnected('secret'), 'connection_closed'),
                                 (requests.exceptions.SSLError('secret'), 'tls'),
                                 (requests.ConnectTimeout('secret'), 'connect_timeout')):
            with self.subTest(reason=reason):
                self.assertEqual(transport_reason(requests.ConnectionError(original)), reason)
