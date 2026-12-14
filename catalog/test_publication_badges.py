"""Публикации определяются удалённым статусом, независимо от остатков и подсветки."""
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from integrations.models import AvitoProductProfile, AvitoRemoteListing, AvitoListingConnection
from warehouse.models import Warehouse
from yandex_market.models import Integration, RemoteOffer, OfferConnection, YandexCardDraft
from .models import CD
from .test_nomenclature import NomenclatureDataMixin, permission


class PublicationBadgeTests(NomenclatureDataMixin, TestCase):
    def setUp(self):
        self.create_products()
        self.user = User.objects.create_user('publication-reader')
        self.user.user_permissions.add(permission('view_nomenclature'))
        self.client.force_login(self.user)
        self.integration = Integration.objects.create(
            business_id=100, campaign_id=200, operator=self.user,
            fulfillment_warehouse=Warehouse.objects.create(name='Склад публикаций'),
        )

    def link_market(self, product, status, **changes):
        remote = RemoteOffer.objects.create(integration=self.integration,
            offer_id=f'test-{product._meta.model_name}-{product.pk}', card_status=status)
        return OfferConnection.objects.create(integration=self.integration, remote_offer=remote,
            **{product._meta.model_name: product}, **changes)

    def link_avito(self, product, status='active', **changes):
        profile = AvitoProductProfile.objects.create(**{product._meta.model_name: product}, sell_on_avito=False)
        remote = AvitoRemoteListing.objects.create(avito_item_id=product.pk + (1000 if product == self.tech else 0), status=status, **changes)
        return AvitoListingConnection.objects.create(profile=profile, remote_listing=remote)

    def test_published_icons_for_both_product_kinds_even_without_stock_and_sale_flag(self):
        for product in (self.cd, self.tech):
            self.link_market(product, 'HAS_CARD_CAN_UPDATE', sell_on_yandex=False)
            self.link_avito(product)
        response = self.client.get(reverse('nomenclature:list'), {'avito_highlight': '0'})
        self.assertContains(response, 'aria-label="Яндекс Маркет: карточка создана"', count=2)
        self.assertContains(response, 'aria-label="Авито: связано с объявлением"', count=2)
        self.assertNotContains(response, 'publication-badge-pending')

    def test_avito_badge_shows_for_any_saved_listing_link(self):
        YandexCardDraft.objects.create(integration=self.integration, cd=self.cd)
        self.link_market(self.cd, 'HAS_CARD_CAN_UPDATE', active=False)
        self.link_avito(self.cd, status='closed')
        archived = self.link_market(self.tech, 'HAS_CARD_CAN_NOT_UPDATE')
        archived.remote_offer.archived = True
        archived.remote_offer.save(update_fields=['archived'])
        self.link_avito(self.tech, missing_since=timezone.now())
        response = self.client.get(reverse('nomenclature:list'), {'avito_highlight': '0'})
        self.assertContains(response, 'aria-label="Авито: связано с объявлением"', count=2)
        self.assertNotContains(response, 'aria-label="Нет подтверждённых публикаций"')

    def test_pending_market_card_has_distinct_accessible_status(self):
        self.link_market(self.cd, 'NO_CARD_PROCESSING')
        response = self.client.get(reverse('nomenclature:cd_list'))
        self.assertContains(response, 'publication-badge-pending')
        self.assertContains(response, 'aria-label="Яндекс Маркет: карточка создаётся"')
        self.assertNotContains(response, 'aria-label="Яндекс Маркет: карточка создана"')

    def test_query_count_does_not_grow_with_number_of_products(self):
        url = reverse('nomenclature:list')
        with CaptureQueriesContext(connection) as initial:
            self.client.get(url)
        for number in range(8):
            product = CD.objects.create(name=f'Дополнительная игра {number}', platform=self.ps5)
            self.link_market(product, 'HAS_CARD_CAN_UPDATE')
            self.link_avito(product)
        with CaptureQueriesContext(connection) as expanded:
            response = self.client.get(url)
        self.assertEqual(len(expanded), len(initial))
        self.assertContains(response, 'aria-label="Яндекс Маркет: карточка создана"', count=8)
