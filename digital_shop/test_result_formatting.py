"""Оформление выдачи не меняет реквизиты и не обходит проверку конфиденциальности."""
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from .public import result_payload


class ResultFormattingTests(SimpleTestCase):
    def test_account_sections_are_spaced_and_credentials_are_preserved(self):
        value = ('✅ Заказ №D-000001\nПочта PlayStation: sample@example.invalid\n'
            'Пароль PlayStation: A<&>_123!\nРезервные коды: ABC123\nXYZ789\n'
            '2FA: SYNTHETIC-2FA\nПароль почты: Mail_456!\nДата рождения PSN: 01.01.2000\n'
            'Резервная почта: backup@example.invalid\nПароль резервной почты: Backup_789!')
        payload = result_payload(value)
        self.assertIn('\n\nРезервные коды:\nABC123\nXYZ789\n\n2FA:\nSYNTHETIC-2FA', payload['text'])
        self.assertIn('\n\nПароль почты: Mail_456!\nДата рождения PSN: 01.01.2000', payload['text'])
        self.assertIn('\n\nРезервная почта: backup@example.invalid\nПароль резервной почты: Backup_789!', payload['text'])
        self.assertIn('Пароль PlayStation: A<&>_123!', payload['text'])
        self.assertNotIn('parse_mode', payload)
        self.assertEqual(result_payload(payload['text']), payload)

    def test_pre_entity_copies_only_result_and_uses_utf16_offsets(self):
        payload = result_payload('✅ Заказ №D-000001\nКод: ABC-0123')
        self.assertEqual(len(payload['entities']), 1)
        entity = payload['entities'][0]
        self.assertEqual(entity['type'], 'pre')
        encoded = payload['text'].encode('utf-16-le')
        copied = encoded[entity['offset']*2:(entity['offset']+entity['length'])*2].decode('utf-16-le')
        self.assertEqual(copied, 'Код: ABC-0123')

    def test_password_spacing_and_literal_markup_are_not_changed(self):
        payload = result_payload('✅ Игра\nЛогин: sample@example.invalid\nПароль:  keep <b>& spaces  ')
        self.assertTrue(payload['text'].endswith('Пароль:  keep <b>& spaces  '))
        self.assertNotIn('parse_mode', payload)

    def test_supplier_and_financial_data_are_blocked_before_presentation(self):
        for private in ('PanYanStore', 'Pan Yan Store', 'YanStore', 'ПанЯн', '@YanPtach',
                'Продавец: Private Vendor', 'Имя продавца: Private Vendor', 'Seller: Private Vendor',
                'Себестоимость: 100', 'Закупка: 100', 'Наценка: 20', 'cost: 100', 'markup: 20',
                'Цена поставщика: 100', 'Цена: 100', 'Стоимость: 100', 'Итого: 100',
                'Price: 100', 'Total: 100', 'Balance: -100',
                '100 руб', '100 ₽', '100 AED', 'https://supplier.invalid'):
            with self.subTest(private=private), self.assertRaises(ValidationError):
                result_payload('✅ Заказ\nЛогин: sample@example.invalid\nПароль: test\n' + private)

    def test_plain_completion_does_not_need_copyable_credentials(self):
        self.assertNotIn('entities', result_payload('✅ Заказ №D-000001\nЗаказ выполнен.'))

    def test_size_limit_is_checked_after_formatting(self):
        with self.assertRaises(ValidationError):
            result_payload('✅ Заказ\nКод: ' + 'X'*4000)
