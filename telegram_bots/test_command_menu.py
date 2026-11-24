"""Единственная команда в кнопке Telegram; реальные запросы не выполняются."""
from unittest.mock import Mock
from django.test import SimpleTestCase


class CommandMenuTests(SimpleTestCase):
    def test_menu_button_contains_only_menu_command_in_private_chats(self):
        from .command_menu import configure_command_menu
        client = Mock()
        configure_command_menu(client)
        calls = client.call.call_args_list
        command_calls = [call for call in calls if call.args[0] == 'setMyCommands']
        self.assertEqual(len(command_calls), 4)
        for call in command_calls:
            self.assertEqual(call.args[1]['commands'], [{'command': 'menu', 'description': 'Открыть меню CRM'}])
        self.assertEqual({(call.args[1]['scope']['type'], call.args[1]['language_code'])
                          for call in command_calls},
                         {('default', ''), ('default', 'ru'), ('all_private_chats', ''), ('all_private_chats', 'ru')})
        client.call.assert_any_call('setChatMenuButton', {'menu_button': {'type': 'commands'}})
        self.assertFalse(any(call.args[0].startswith('send') for call in calls))
