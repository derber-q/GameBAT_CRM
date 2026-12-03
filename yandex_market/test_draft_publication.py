"""Подтверждённая сумма FBS, стабильный offerId и выключенная продажа."""
from decimal import Decimal
from unittest.mock import Mock, patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from .draft_publication import prepare_publication, publish_draft
from .content import build_content, content_fingerprint
from .drafts import save_draft
from .models import CategorySchema, OfferConnection, RemoteOffer, YandexDraftImage
from .services import sync_product
from .test_card_drafts import DraftFixture


class ContentFingerprintTests(SimpleTestCase):
    def test_key_order_and_decimal_precision_do_not_change_confirmation(self):
        first = {"name": "Товар", "weightDimensions": {"weight": Decimal("0.1200"), "length": Decimal("23.000")}}
        second = {"weightDimensions": {"length": 23, "weight": Decimal("0.12")}, "name": "Товар"}
        self.assertEqual(content_fingerprint(first), content_fingerprint(second))

    def test_changed_text_dimension_or_picture_order_invalidates_confirmation(self):
        original = {"name": "Товар", "weight": Decimal("0.12"), "pictures": ["first", "second"]}
        for key, value in (("name", "Другой товар"), ("weight", Decimal("0.13")), ("pictures", ["second", "first"])):
            with self.subTest(field=key):
                self.assertNotEqual(content_fingerprint(original), content_fingerprint({**original, key: value}))

    def test_large_decimal_is_not_rounded_by_current_decimal_context(self):
        first = {"value": Decimal("10000000000000000000000000001.0000")}
        second = {"value": Decimal("10000000000000000000000000002.0000")}
        self.assertNotEqual(content_fingerprint(first), content_fingerprint(second))


@override_settings(YANDEX_MARKET_PUBLIC_URL="https://crm.example.com")
class DraftPublicationTests(DraftFixture):
    def setUp(self):
        self.integration.enabled = True
        self.integration.configuration = {"fbs_pricing": {"tax_rate": "6", "payment_rate": "1"},
            "yandex_disk": {"enabled": True, "uid": "123", "version": "test"}}
        self.integration.save()
        token_patch = patch("yandex_market.disk_media.disk_token", return_value="fake-token")
        token_patch.start()
        self.addCleanup(token_patch.stop)
        self.product.yandex_desired_profit = Decimal("100")
        self.product.length_cm = self.product.width_cm = self.product.height_cm = Decimal("10")
        self.product.save()
        CategorySchema.objects.create(category_id=50, placement_rate=Decimal("10"), schema={"parameters": []})
        self.draft = save_draft(product=self.product, integration=self.integration, actor=self.actor, revision=0,
            content={"name": "Игра", "description": "Проверенное описание", "vendor": "Подтверждённый издатель",
                "commodityCodes": [{"type": "CUSTOMS_COMMODITY_CODE", "code": "0123456789"}]}, parameters=[], category_id=50)
        from .disk_client import ROOT
        from .storage import reference_name
        path = ROOT + f"/GB-CD-{self.product.pk}/" + "a" * 64 + ".png"
        name = reference_name(self.integration, path)
        YandexDraftImage.objects.create(draft=self.draft, image=name, rights_confirmed_by=self.actor,
            source={"yandex_disk": {"path": path, "sha256": "a" * 64, "name": name, "version": "test",
                "public_url": "https://disk.yandex.ru/i/test-photo"}})

    def test_new_card_is_queued_without_enabling_sale(self):
        client = Mock()
        client.call.return_value = {"result": {"offerMappings": []}}
        result = prepare_publication(self.draft, self.actor)
        self.assertTrue(result["ok"], result["errors"])
        with patch("yandex_market.draft_publication.product_after_commit"):
            sent = publish_draft(self.draft, self.actor, result["token"], client=client)
        link = sent["connection"]
        approved = link.last_sent_state["creation_confirmed"]
        self.assertEqual(approved["hash_version"], 2)
        link.refresh_from_db()
        self.assertEqual(approved["content_hash"], content_fingerprint(build_content(link)))
        self.assertFalse(link.sell_on_yandex)
        self.assertEqual(link.remote_offer.offer_id, f"GB-CD-{self.product.pk}")
        self.product.refresh_from_db()
        self.assertEqual(self.product.yandex_market_price, result["calculation"]["final_price"])

    def test_changed_cost_invalidates_confirmation_before_http(self):
        result = prepare_publication(self.draft, self.actor)
        self.product.cost += 1
        self.product.save(update_fields=["cost"])
        self.draft.cd = self.product
        client = Mock()
        with self.assertRaises(ValidationError):
            publish_draft(self.draft, self.actor, result["token"], client=client)
        client.call.assert_not_called()
        self.assertFalse(RemoteOffer.objects.exists())

    def test_missing_profit_prevents_creation(self):
        self.product.yandex_desired_profit = None
        self.product.save(update_fields=["yandex_desired_profit"])
        self.draft.cd = self.product
        self.assertFalse(prepare_publication(self.draft, self.actor)["ok"])
        self.assertFalse(OfferConnection.objects.exists())

    def test_missing_customs_code_prevents_publication(self):
        self.draft.content.pop("commodityCodes")
        result = prepare_publication(self.draft, self.actor)
        self.assertFalse(result["ok"])
        self.assertTrue(any("ТН ВЭД" in error for error in result["errors"]))
        self.assertFalse(OfferConnection.objects.exists())

    def test_content_of_existing_card_can_sync_with_sale_off(self):
        remote = RemoteOffer.objects.create(integration=self.integration, offer_id="existing", remote_stock=0)
        link = OfferConnection.objects.create(integration=self.integration, remote_offer=remote, cd=self.product,
            sell_on_yandex=False, content={"name": "Новое имя"}, dirty_fields=["name"])
        client = Mock()
        sync_product(link.pk, client=client)
        self.assertIn("updateOfferMappings", [call.args[0] for call in client.call.call_args_list])
        self.assertNotIn("updateBusinessPrices", [call.args[0] for call in client.call.call_args_list])
