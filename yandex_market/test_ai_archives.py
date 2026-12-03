"""Негативные сценарии ZIP/JSON и подмена идентичности. Не запускались при подготовке."""
import json
import stat
import tempfile
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.test import override_settings
from django.core.files.uploadedfile import SimpleUploadedFile

from .ai_archives import _json, export_archive, inspect_archive, read_zip
from .drafts import load_draft, save_draft
from .test_card_drafts import DraftFixture
from .ai_imports import apply_import, stage_import


def zipped(files):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, value in files.items():
            if isinstance(name, str):
                # ZipInfo на Windows исправляет обратные слеши. Для негативной
                # проверки сохраняем исходное опасное имя именно внутри ZIP.
                info = ZipInfo()
                info.filename = info.orig_filename = name
                name = info
            archive.writestr(name, value)
    return output.getvalue()


class ArchiveBoundaryTests(SimpleTestCase):
    def test_zip_slip_absolute_windows_and_nested_archives(self):
        for name in ("../escape.png", "/absolute.png", "C:/file.png", "result\\images\\x.png", "result/images/nested.zip"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                read_zip(zipped({name: b"x"}))

    def test_symlink_is_rejected(self):
        info = ZipInfo("result/images/link.png")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(ValidationError):
            read_zip(zipped({info: b"/etc/passwd"}))

    def test_json_rejects_duplicate_keys_invalid_unicode_and_nan(self):
        for value in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":"\xff"}', b'{"x":"\\ud800"}'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                _json(value)

    def test_unknown_executable_is_rejected(self):
        with self.assertRaises(ValidationError):
            read_zip(zipped({"result/run.py": b"print('unsafe')"}))


class ArchiveIdentityTests(DraftFixture):
    def setUp(self):
        self.draft = save_draft(product=self.product, integration=self.integration, actor=self.actor,
            revision=0, content={"name": "Черновик"}, parameters=[], category_id=None)

    def fake_disk_archives(self):
        from django.core.files.base import ContentFile
        from .disk_client import ROOT
        self.integration.configuration = {"yandex_disk": {"uid": "123", "enabled": True, "version": "test"}}
        self.integration.save(update_fields=["configuration"])
        archives = {}

        def store(card, import_id, data):
            import hashlib
            path = ROOT + "/" + card + "/_ai_imports/" + import_id + "-" + hashlib.sha256(data).hexdigest() + ".zip"
            archives[path] = data
            return path

        def opened(name, mode="rb"):
            from .storage import parse_reference
            return ContentFile(archives[parse_reference(name)[2]], name=name)

        for replacement in (patch("yandex_market.disk_media.disk_token", return_value="fake-token"),
                patch("yandex_market.disk_client.DiskClient.store_archive", side_effect=store),
                patch("yandex_market.storage.YandexDiskStorage._open", side_effect=opened)):
            replacement.start()
            self.addCleanup(replacement.stop)

    def archive(self, **changes):
        original = read_zip(export_archive(self.draft, self.actor))
        card = {"schema_version": 1, "product": {"kind": "cd", "id": self.product.pk},
            "market_category_id": None, "content": {"name": "AI"}, "parameterValues": [], "selected_images": []}
        card.update(changes)
        original["result/card.json"] = json.dumps(card).encode()
        original["result/sources.json"] = b'{"sources":[]}'
        return zipped(original)

    def test_archive_does_not_export_financial_fields(self):
        product = _json(read_zip(export_archive(self.draft, self.actor))["product.json"])
        self.assertFalse({"cost", "wholesale_price", "yandex_desired_profit", "api_key"} & product.keys())
        self.assertIn("instructions.md", read_zip(export_archive(self.draft, self.actor)))
        self.assertTrue(product["classification_requirements"]["research_each_product"])

    def test_customs_code_requires_a_checked_classification_source(self):
        content = {"commodityCodes": [{"type": "CUSTOMS_COMMODITY_CODE", "code": "0123456789"}]}
        files = read_zip(self.archive(content=content))
        with self.assertRaisesMessage(ValidationError, "ТН ВЭД"):
            inspect_archive(zipped(files), self.draft, self.actor)
        files["result/sources.json"] = json.dumps({"sources": [{
            "page_url": "https://eec.eaeunion.org/classification/example", "checked": True,
            "applies_to": "content.commodityCodes", "note": "Источник фикстуры, сеть не используется."}]}).encode()
        result = inspect_archive(zipped(files), self.draft, self.actor)
        self.assertEqual(result["card"]["content"], content)

    @patch("yandex_market.client.YandexMarketClient.call", side_effect=AssertionError("HTTP запрещён"))
    def test_inspection_is_local_and_does_not_save_proposed_text(self, _call):
        result = inspect_archive(self.archive(), self.draft, self.actor)
        self.assertEqual(result["card"]["content"]["name"], "AI")
        self.assertEqual(load_draft(self.product, self.integration).content["name"], "Черновик")

    def test_other_product_and_unknown_version_are_rejected(self):
        for change in ({"product": {"kind": "tech", "id": self.product.pk}}, {"schema_version": 2}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                inspect_archive(self.archive(**change), self.draft, self.actor)

    def test_tampered_template_signature_is_rejected(self):
        files = read_zip(self.archive())
        product = _json(files["product.json"])
        product["template_token"] += "tampered"
        # Парсер сохраняет десятичные размеры как Decimal, как и штатный экспорт.
        files["product.json"] = json.dumps(product, default=str).encode()
        with self.assertRaises(ValidationError):
            inspect_archive(zipped(files), self.draft, self.actor)

    def test_stale_revision_is_rejected(self):
        data = self.archive()
        self.draft.revision += 1
        self.draft.save(update_fields=["revision"])
        with self.assertRaises(ValidationError):
            inspect_archive(data, self.draft, self.actor)

    def test_ai_cannot_change_price_or_choose_internal_url(self):
        with self.assertRaises(ValidationError):
            inspect_archive(self.archive(content={"yandex_market_price": "1"}), self.draft, self.actor)
        files = read_zip(self.archive())
        files["result/sources.json"] = b'{"sources":[{"page_url":"https://127.0.0.1/x","checked":false}]}'
        with self.assertRaises(ValidationError):
            inspect_archive(zipped(files), self.draft, self.actor)

    def test_apply_changes_only_selected_draft_field_and_rejects_replay(self):
        self.fake_disk_archives()
        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            item = stage_import(self.draft, self.actor, SimpleUploadedFile("result.zip", self.archive()))
            draft = apply_import(item=item, actor=self.actor, content={"name": "AI"}, parameters=[],
                accept={"name"}, image_order=[], confirmed_rights=set())
            self.assertEqual(draft.content["name"], "AI")
            self.product.refresh_from_db()
            self.assertEqual(self.product.name, "Игра")
            with self.assertRaises(ValidationError):
                apply_import(item=item, actor=self.actor, content={"name": "Повтор"}, parameters=[],
                    accept={"name"}, image_order=[], confirmed_rights=set())

    def test_failed_image_selection_rolls_back_draft_and_receipt(self):
        self.fake_disk_archives()
        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            item = stage_import(self.draft, self.actor, SimpleUploadedFile("result.zip", self.archive()))
            with self.assertRaises(ValidationError):
                apply_import(item=item, actor=self.actor, content={"name": "AI"}, parameters=[],
                    accept={"name", "images"}, image_order=["unknown"], confirmed_rights=set())
            item.refresh_from_db()
            self.assertIsNone(item.applied_at)
            self.draft.refresh_from_db()
            self.assertEqual(self.draft.content["name"], "Черновик")
