from decimal import Decimal
from django.core.exceptions import ValidationError, ImproperlyConfigured
from django.test import SimpleTestCase
from cryptography.fernet import Fernet
from unittest.mock import patch
from .parser import parse, money
from .crypto import encrypt, decrypt


def checklist(rows=None, total='844', balance='11677'):
    rows = rows or '● Synthetic Game · 844 руб | #6099'
    return f'✅🧾 Чек-лист заказа 🇷🇺 | 05.11\n{rows}\n📊 Статус: ✅ Выполнено\n💳 Оплата: ✅ Получена\n💵 Итого: {total} руб | 💰Баланс: {balance} руб'


class ParserTests(SimpleTestCase):
    def test_compact_supplier_ready_header_keeps_order_and_group_size(self):
        for heading,number,count in (
            ('✅ @GameBAT_Store | #10733 готов | Показать ✅','10733',1),
            ('✅ @GameBAT_Store | #10733+2 готовы | Показать ✅','10733',3),
            ('✔️ @Synthetic_store | #00042 выполнен','00042',1),
            ('✅ Ваш заказ #10733 готов! ✅','10733',1),
            ('Заказ #10733 выполнен.','10733',1),
        ):
            with self.subTest(heading=heading):
                result=parse(heading+'\n• Игра PS — 🇹🇷 Турция, 1000 вал.\nПо вопросам: @YanPtach')
                self.assertIsNotNone(result)
                self.assertEqual(result['kind'],'goods')
                self.assertEqual(result['numbers'],[number]); self.assertEqual(result['group_count'],count)

    def test_ready_requires_positive_header_not_free_chat_or_negative_status(self):
        for value in ('✅ @GameBAT_Store | #10733 не готов | Показать ✅',
            '✅ @GameBAT_Store | #10733 готовится | Показать ✅',
            '✅ @GameBAT_Store | #10733 в работе | Показать ✅',
            '✅ @GameBAT_Store | #10733 готов к оплате ✅',
            '✅ Ваш заказ #10733 не готов', 'Ваш заказ #10733 когда будет готов?',
            'Обсуждаем: ваш заказ #10733 готов?', '> ✅ @GameBAT_Store | #10733 готов | Показать ✅',
            '@Synthetic_store | #10733 | 1011 руб | Показать',
            '⏳ @Synthetic_store | #10733 | 1011 руб | Показать ✅',
            '✅ @Synthetic_store | #10733 | 1011 руб | Показать?',
            '> ✅ @Synthetic_store | #10733 | 1011 руб | Показать ✅'):
            with self.subTest(value=value):
                self.assertNotEqual((parse(value) or {}).get('kind'),'goods')

    def test_compact_delivery_with_amount_and_show_keeps_purchase_total(self):
        parsed = parse('✅ @Synthetic_store | #00042+1 | 1 011,50 руб. | Показать ✅')
        self.assertEqual((parsed['kind'], parsed['numbers'], parsed['group_count'], parsed['goods_total']),
                         ('goods', ['00042'], 2, '1011.50'))

    def test_supplier_cancellation_preserves_number_and_is_not_goods(self):
        result = parse('❌ @GameBAT_Store | Заказ #9645 отменён\n💰 Сумма заказа возвращена на баланс')
        self.assertIsNotNone(result)
        self.assertEqual(result['kind'], 'cancelled')
        self.assertEqual(result['numbers'], ['9645'])
        self.assertIsNone(parse('Почему заказ #9645 отменён?'))

    def test_accepted_order_preserves_number_without_inventing_cost_or_readiness(self):
        result = parse('⏳ Заказ #9362 принят в работу! ⏳\n• Игра PS — тестовый товар')
        self.assertEqual(result['kind'], 'pending')
        self.assertEqual(result['numbers'], ['9362'])
        self.assertNotIn('total', result)
        self.assertNotIn('items', result)
        self.assertIsNone(parse('> ⏳ Заказ #9362 принят в работу!'))

    def test_completed_goods_can_be_purchased_on_credit(self):
        result = parse(checklist(balance='-100').replace('Оплата: ✅ Получена', 'Оплата: ⏳ Ожидается'))
        self.assertEqual(result['issues'], [])
        self.assertFalse(result['payment_received'])
        self.assertEqual(result['balance'], '-100.00')

    def test_signed_supplier_balance_in_snapshot_and_checklist(self):
        for balance, expected in [('-1 250,50', '-1250.50'), ('− 20', '-20.00'), ('+15', '15.00')]:
            with self.subTest(balance=balance):
                self.assertEqual(parse('Баланс: ' + balance + ' руб')['balance'], expected)
                result = parse(checklist(balance=balance))
                self.assertEqual(result['balance'], expected)
                self.assertEqual(result['issues'], [])

    def test_single_and_multiple_and_missing_individual_number(self):
        one = parse(checklist())
        self.assertEqual(one['numbers'], ['6099'])
        self.assertEqual(one['issues'], [])
        rows = '● Test A · 2317 руб | #6126\n● Test B · 418 руб | #6127\n● Test C · 2923 руб | #6128'
        three = parse(checklist(rows, '5658', '5939'))
        self.assertEqual(len(three['items']), 3)
        self.assertEqual(three['issues'], [])
        no_number = parse(checklist('● Account · 45 руб\n● Subscription · 4617 руб | #6139', '4662'))
        self.assertEqual(len(no_number['items']), 2)
        self.assertEqual(no_number['numbers'], ['6139'])

    def test_matching_totals_and_completed_status_are_required(self):
        for text in [checklist(total='845'), checklist().replace('Выполнено', 'Создано'),
                     'Чек-лист заказа']:
            self.assertTrue(parse(text)['issues'])

    def test_ready_group_and_free_chat(self):
        self.assertEqual(parse('✅ Ваш заказ #6128+2 ✅\nДанные ниже')['group_count'], 3)
        self.assertEqual(parse('Ваш заказ #6099 готов!')['numbers'], ['6099'])
        self.assertEqual(parse('💰 Баланс: 12 521 руб')['balance'], '12521.00')
        for value in ['Добрый вечер', 'Можно купить за 500 руб?', 'Попробуем возврат', 'x' * 40000]:
            self.assertIsNone(parse(value))

    def test_quoted_checklist_does_not_shadow_actual_ready_message(self):
        value = '> ✅🧾 Чек-лист заказа · старое сообщение #6099\n✅ Ваш заказ #6099 готов! ✅'
        self.assertEqual(parse(value)['kind'], 'goods')

    def test_money_no_float_rounding_or_nonfinite(self):
        self.assertEqual(money('1 001,20'), Decimal('1001.20'))
        for value in ['NaN', 'Infinity', '0.001', '1e19']:
            with self.assertRaises(ValidationError):
                money(value)

    def test_encryption_fails_closed_and_preserves_original(self):
        with patch('digital_sales.crypto.cipher', return_value=Fernet(Fernet.generate_key())):
            value = {'text': 'synthetic-password\nzero: 00042'}
            encrypted = encrypt(value)
            self.assertNotIn('synthetic-password', encrypted)
            self.assertEqual(decrypt(encrypted), value)
        with patch('digital_sales.crypto.cipher', return_value=Fernet(Fernet.generate_key())):
            with self.assertRaises(ImproperlyConfigured):
                decrypt(encrypted)
