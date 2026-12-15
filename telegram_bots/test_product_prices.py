from decimal import Decimal

from django.contrib.auth.models import Permission
from django.test import TestCase

from accounts.models import User
from catalog.models import CD, Platform
from consignment.models import CDConsignmentStock
from partners.models import SalesPlatform
from warehouse.models import CDWarehouseStock, Warehouse

from .handlers import accept_update
from .menu import PRODUCT_PRICES
from .models import StaffBot, StaffBotAccess
from .product_prices import CANCEL, MATCH_WHOLESALE, PICK, REWARDS


class StaffProductPricesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('price-editor')
        for qualified in ('telegram_bots.use_staff_bot', *PRODUCT_PRICES.permissions):
            app, codename = qualified.split('.')
            self.user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
        self.bot = StaffBot.objects.create(enabled=True)
        StaffBotAccess.objects.create(bot=self.bot, user=self.user, allowed=True, telegram_user_id=101)
        self.product = CD.objects.create(name='Человек Паук PS5', sku='CD-001',
            platform=Platform.objects.create(name='PS5'), cost=1200, wholesale_price=2000, avito_price=2400)
        self.stock = CDWarehouseStock.objects.create(
            cd=self.product, warehouse=Warehouse.objects.create(name='Основной'), quantity=2,
        )
        self.update_id = 0

    def send(self, value, *, callback=False, repeat=False):
        if not repeat:
            self.update_id += 1
        sender = {'id': 101}
        message = {'from': sender, 'chat': {'id': 101, 'type': 'private'}}
        data = ({'callback_query': {'from': sender, 'message': message, 'data': value}}
                if callback else {'message': {**message, 'text': value}})
        return accept_update(self.bot.pk, {'update_id': self.update_id, **data})

    def search(self, query):
        reply = self.send(query)
        return [button['callback_data'] for row in reply['reply_markup']['inline_keyboard']
                for button in row if button['callback_data'].startswith(PICK)]

    def button(self, reply, prefix):
        button, = [button['callback_data'] for row in reply['reply_markup']['inline_keyboard']
                   for button in row if button['callback_data'].startswith(prefix)]
        return button

    def consignment_lots(self):
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label='consignment', codename='change_consignment_reward'))
        regular = SalesPlatform.objects.create(name='iTech')
        playbox = SalesPlatform.objects.create(name='PlayBox')
        return [CDConsignmentStock.objects.create(cd=self.product, warehouse=self.stock.warehouse,
                    platform=platform, lot_key=str(index), quantity=1, receivable_per_unit=amount)
                for index, (platform, amount) in enumerate(((regular, 100), (regular, 200), (playbox, 300)))]

    def select_product(self):
        self.send(PRODUCT_PRICES.code, callback=True)
        choice, = self.search('Паук')
        return self.send(choice, callback=True)

    def test_partial_search_refreshes_buttons_and_updates_prices_with_actor(self):
        self.send(PRODUCT_PRICES.code, callback=True)
        first, = self.search('ПАУ')
        self.assertEqual(self.search('нет такого товара'), [])
        self.assertIn('устарел', self.send(first, callback=True)['text'])
        choice, = self.search('челов ps5')
        selected = self.send(choice, callback=True)['text']
        for amount in ('1200.00', '2000.00', '2400.00'):
            self.assertIn(amount, selected)
        self.assertIn('неотрицательные', self.send('-2000 2500')['text'])
        self.assertIn('сохранены', self.send('2300,50 2900')['text'])
        self.assertIsNone(self.send('2300,50 2900', repeat=True))
        self.product.refresh_from_db()
        self.assertEqual(self.product.wholesale_price, Decimal('2300.50'))
        self.assertEqual(self.product.avito_price, Decimal('2900.00'))
        self.assertEqual(self.product.cost, Decimal('1200.00'))
        self.assertEqual(self.product.change_events.get().actor, self.user)

    def test_cancel_and_revoked_price_permission_block_updates(self):
        self.send(PRODUCT_PRICES.code, callback=True)
        self.assertIn('отменены', self.send(CANCEL, callback=True)['text'])
        self.send(PRODUCT_PRICES.code, callback=True)
        choice, = self.search('Паук')
        self.send(choice, callback=True)
        self.assertIn('отменены', self.send('/cancel')['text'])
        self.assertIn('Откройте /menu', self.send('3000 3500')['text'])

        self.send(PRODUCT_PRICES.code, callback=True)
        choice, = self.search('CD-001')
        self.send(choice, callback=True)
        self.user.user_permissions.remove(Permission.objects.get(
            content_type__app_label='pricing', codename='change_retail_price'))
        self.assertIn('нет разрешения', self.send('3000 3500')['text'])
        self.product.refresh_from_db()
        self.assertEqual(self.product.wholesale_price, Decimal('2000.00'))
        self.assertFalse(self.product.change_events.exists())

    def test_search_only_shows_physical_stock_and_rechecks_selected_product(self):
        sold_out = CD.objects.create(name='Паук без остатка', platform=self.product.platform)
        CDWarehouseStock.objects.create(cd=sold_out, warehouse=self.stock.warehouse, quantity=0)
        extra_stock = CDWarehouseStock.objects.create(
            cd=self.product, warehouse=Warehouse.objects.create(name='Второй'), quantity=1,
        )
        self.send(PRODUCT_PRICES.code, callback=True)
        choice, = self.search('Паук')
        for stock in (self.stock, extra_stock):
            stock.quantity = 0
            stock.save(update_fields=['quantity'])
        self.assertIn('больше не доступен', self.send(choice, callback=True)['text'])
        self.assertEqual(self.search('Паук'), [])

    def test_manual_rewards_show_order_and_keep_all_lots(self):
        lots = self.consignment_lots()
        choice = self.button(self.select_product(), REWARDS)
        prompt = self.send(choice, callback=True)['text']
        self.assertIn('1. iTech — 100.00, 200.00', prompt)
        self.assertIn('2. PlayBox — 300.00', prompt)
        self.assertIn('Укажите 2', self.send('400')['text'])
        self.assertIn('сохранены', self.send('400 500,50')['text'])
        for stock, amount in zip(lots, ('400', '400', '500.50'), strict=True):
            stock.refresh_from_db()
            self.assertEqual(stock.receivable_per_unit, Decimal(amount))
            self.assertEqual(stock.quantity, 1)
        self.assertEqual(self.product.change_events.filter(actor=self.user).count(), 3)

    def test_wholesale_offer_requires_separate_playbox_amount_and_can_be_cancelled(self):
        regular, second, playbox = self.consignment_lots()
        self.select_product()
        offer = self.send('2300 2900')
        prompt = self.send(self.button(offer, MATCH_WHOLESALE), callback=True)
        self.assertIn('300.00', prompt['text'])
        self.send('/cancel')
        regular.refresh_from_db()
        playbox.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(regular.receivable_per_unit, Decimal('100'))
        self.assertEqual(playbox.receivable_per_unit, Decimal('300'))
        self.assertEqual(self.product.wholesale_price, Decimal('2300'))

        self.select_product()
        offer = self.send('2400 2900')
        self.send(self.button(offer, MATCH_WHOLESALE), callback=True)
        self.assertIn('сохранены', self.send('2200')['text'])
        for stock, amount in ((regular, '2400'), (second, '2400'), (playbox, '2200')):
            stock.refresh_from_db()
            self.assertEqual(stock.receivable_per_unit, Decimal(amount))
