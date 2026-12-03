"""Контракты подготовки карточек. Запуск отложен по поручению владельца."""
from decimal import Decimal
from io import BytesIO
import json
from unittest.mock import patch
from zipfile import ZipFile

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from django.urls import reverse

from accounts.models import User
from catalog.models import Brand, CD, Platform, ProductType, Tech
from warehouse.models import Warehouse
from .drafts import load_draft, save_draft
from .models import Integration, OfferConnection, RemoteOffer, SyncJob, YandexCardDraft


class CustomsCodeValidationTests(SimpleTestCase):
    def test_string_preserves_leading_zero_and_supported_lengths(self):
        from .content import validate_commodity_codes
        for code in ("0123456789", "01234567890123"):
            rows = [{"type": "CUSTOMS_COMMODITY_CODE", "code": code}]
            validate_commodity_codes(rows, require_customs=True)
            self.assertEqual(rows[0]["code"], code)

    def test_invalid_codes_and_duplicate_type_are_rejected(self):
        from .content import validate_commodity_codes
        for code in ("123", "9504 50 000 2", "１２３４５６７８９０", 1234567890):
            with self.subTest(code=code), self.assertRaises(ValidationError):
                validate_commodity_codes([{"type": "CUSTOMS_COMMODITY_CODE", "code": code}])
        row = {"type": "CUSTOMS_COMMODITY_CODE", "code": "0123456789"}
        with self.assertRaises(ValidationError):
            validate_commodity_codes([row, row])

    def test_partial_draft_can_omit_code_but_publication_cannot(self):
        from .content import validate_commodity_codes
        validate_commodity_codes([])
        with self.assertRaises(ValidationError):
            validate_commodity_codes([], require_customs=True)


class DraftFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = User.objects.create_superuser("draft-admin", password="test-only-password")
        cls.integration = Integration.objects.create(name="Магазин", business_id=1, campaign_id=2,
            fulfillment_warehouse=Warehouse.objects.create(name="Склад"), operator=cls.actor,
            checked_at=timezone.now())
        cls.product = CD.objects.create(platform=Platform.objects.create(name="PS5"), name="Игра",
            sku="DRAFT", cost=Decimal("100"))


class CardDraftTests(DraftFixture):
    def test_open_does_not_create_rows(self):
        draft = load_draft(self.product, self.integration)
        self.assertIsNone(draft.pk)
        self.assertEqual(draft.content["name"], "Игра")
        self.assertNotIn("vendor", draft.content)
        self.assertFalse(YandexCardDraft.objects.exists())

    @patch("yandex_market.client.YandexMarketClient.call", side_effect=AssertionError("Внешний запрос запрещён"))
    def test_partial_draft_has_no_offer_queue_or_financial_effects(self, _call):
        draft = save_draft(product=self.product, integration=self.integration, actor=self.actor,
            revision=0, content={"name": "Для Маркета"}, parameters=[], category_id=None)
        self.assertEqual(draft.revision, 1)
        self.assertFalse(RemoteOffer.objects.exists())
        self.assertFalse(OfferConnection.objects.exists())
        self.assertFalse(SyncJob.objects.exists())
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, "Игра")
        self.assertEqual(self.product.cost, Decimal("100"))

    def test_stale_save_preserves_latest(self):
        values = dict(product=self.product, integration=self.integration, actor=self.actor,
            content={"name": "Первое"}, parameters=[], category_id=None)
        save_draft(revision=0, **values)
        with self.assertRaises(ValidationError):
            save_draft(revision=0, **{**values, "content": {"name": "Устаревшее"}})
        self.assertEqual(load_draft(self.product, self.integration).content["name"], "Первое")

    def test_service_checks_permissions(self):
        actor = User.objects.create_user("draft-no-access")
        with self.assertRaises(PermissionDenied):
            save_draft(product=self.product, integration=self.integration, actor=actor,
                revision=0, content={}, parameters=[], category_id=None)

    def test_tech_seed_uses_known_brand_and_zero_stock_is_allowed(self):
        tech = Tech.objects.create(name="Контроллер", brand=Brand.objects.create(name="Известный бренд"),
            product_type=ProductType.objects.create(name="Геймпад"))
        draft = save_draft(product=tech, integration=self.integration, actor=self.actor, revision=0,
            content=load_draft(tech, self.integration).content, parameters=[], category_id=None)
        self.assertEqual(draft.content["vendor"], "Известный бренд")
        self.assertFalse(OfferConnection.objects.exists())

    def test_http_denies_edit_for_view_only_user(self):
        from django.contrib.auth.models import Permission
        actor = User.objects.create_user("draft-viewer")
        actor.user_permissions.add(*Permission.objects.filter(codename__in=["view_nomenclature", "view_integration"]))
        self.client.force_login(actor)
        response = self.client.post(reverse("yandex_market:draft_save", args=["cd", self.product.pk, self.integration.pk]), {})
        self.assertEqual(response.status_code, 403)

    def test_invalid_input_stays_in_open_editor(self):
        self.client.force_login(self.actor)
        prefix = f"ym-{self.integration.pk}"
        value = "Название" * 1000
        response = self.client.post(reverse("yandex_market:draft_save", args=["cd", self.product.pk, self.integration.pk]),
            {f"{prefix}-revision": "0", f"{prefix}-content_name": value})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.context["yandex_opened"])
        self.assertEqual(response.context["yandex_editors"][0]["form"]["content_name"].value(), value)
        self.assertFalse(YandexCardDraft.objects.exists())

    @patch("yandex_market.client.YandexMarketClient.call", side_effect=AssertionError("HTTP запрещён"))
    def test_legacy_new_offer_opens_local_editor_without_creation(self, _call):
        self.client.force_login(self.actor)
        response = self.client.post(reverse("yandex_market:new_offer"), {"integration": self.integration.pk,
            "kind": "cd", "product": self.product.pk, "confirm": "yes"})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(RemoteOffer.objects.exists())

    @patch("yandex_market.client.YandexMarketClient.call", side_effect=AssertionError("HTTP запрещён"))
    def test_export_saves_unsaved_draft_and_downloads_current_fields(self, _call):
        self.client.force_login(self.actor)
        prefix = f"ym-{self.integration.pk}"
        response = self.client.post(reverse("yandex_market:draft_export", args=["cd", self.product.pk, self.integration.pk]),
            {f"{prefix}-revision": "0", f"{prefix}-content_name": "Название из редактора"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")
        self.assertEqual(response["X-Draft-Revision"], "1")
        with ZipFile(BytesIO(b"".join(response.streaming_content))) as archive:
            data = json.loads(archive.read("product.json"))
            self.assertEqual(data["content"]["name"], "Название из редактора")
            self.assertIsNone(data["market_category_id"])
        self.assertEqual(YandexCardDraft.objects.get(cd=self.product).revision, 1)
        self.assertFalse(RemoteOffer.objects.exists())
        self.assertFalse(OfferConnection.objects.exists())
        self.assertFalse(SyncJob.objects.exists())

    def test_legacy_export_get_does_not_create_draft(self):
        self.client.force_login(self.actor)
        response = self.client.get(reverse("yandex_market:draft_export", args=["cd", self.product.pk, self.integration.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(YandexCardDraft.objects.exists())

    def test_export_does_not_overwrite_stale_revision(self):
        draft = save_draft(product=self.product, integration=self.integration, actor=self.actor,
            revision=0, content={"name": "Сохранённое"}, parameters=[], category_id=None)
        self.client.force_login(self.actor)
        prefix = f"ym-{self.integration.pk}"
        response = self.client.post(reverse("yandex_market:draft_export", args=["cd", self.product.pk, self.integration.pk]),
            {f"{prefix}-revision": "0", f"{prefix}-content_name": "Устаревшее"})
        self.assertEqual(response.status_code, 400)
        draft.refresh_from_db()
        self.assertEqual(draft.content["name"], "Сохранённое")

    def test_export_post_requires_edit_permission(self):
        from django.contrib.auth.models import Permission
        actor = User.objects.create_user("export-view-only")
        actor.user_permissions.add(*Permission.objects.filter(codename__in=["view_nomenclature", "view_integration"]))
        self.client.force_login(actor)
        response = self.client.post(reverse("yandex_market:draft_export", args=["cd", self.product.pk, self.integration.pk]), {})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(YandexCardDraft.objects.exists())
