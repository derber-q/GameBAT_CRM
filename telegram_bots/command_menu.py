"""Постоянная кнопка команд Telegram открывает существующее меню CRM."""


def configure_command_menu(client):
    """Настройка идемпотентна и не отправляет сообщения сотрудникам."""
    commands = [{'command': 'menu', 'description': 'Открыть меню CRM'}]
    for scope in ('default', 'all_private_chats'):
        for language in ('', 'ru'):
            client.call('setMyCommands', {'commands': commands, 'scope': {'type': scope},
                                          'language_code': language})
    client.call('setChatMenuButton', {'menu_button': {'type': 'commands'}})
