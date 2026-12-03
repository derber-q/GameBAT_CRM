"""Проверки внешних ссылок и отказа от локальной записи; все файлы фиктивные."""
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase

from .disk_client import ROOT
from .draft_images import prepare_images
from .storage import YandexDiskStorage, parse_reference, reference_name


class DiskStorageTests(SimpleTestCase):
    def setUp(self):
        self.digest = "a" * 64
        self.integration = SimpleNamespace(pk=1, configuration={"yandex_disk": {"uid": "123", "version": "v1", "enabled": True}})

    def test_reference_preserves_account_card_and_checksum(self):
        path = ROOT + "/GB-CD-469/" + self.digest + ".png"
        name = reference_name(self.integration, path)
        self.assertEqual(parse_reference(name), (1, "123", path, self.digest, False))

    def test_archive_reference_stays_in_private_subfolder(self):
        path = ROOT + "/GB-CD-469/_ai_imports/" + "b" * 32 + "-" + self.digest + ".zip"
        name = reference_name(self.integration, path)
        self.assertTrue(parse_reference(name)[-1])
        with self.assertRaises(ValidationError):
            YandexDiskStorage().url(name)

    def test_invalid_reference_cannot_escape_card_directory(self):
        for name in ("ymdisk/1/123/GB-CD-469/../../private.png", "ymdisk/1/123/GB-CD-469/file.zip",
                "ymdisk/1/123/GB-CD-469/_ai_imports/" + self.digest + ".png"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                parse_reference(name)

    @patch("yandex_market.storage.default_storage")
    def test_local_save_is_refused(self, local):
        with self.assertRaises(ValidationError):
            YandexDiskStorage()._save("image.png", ContentFile(b"fixture"))
        local.save.assert_not_called()

    @patch("yandex_market.storage.resolve_reference")
    def test_read_uses_verified_disk_bytes(self, resolve):
        name = reference_name(self.integration, ROOT + "/GB-CD-469/" + self.digest + ".png")
        resolve.return_value = (SimpleNamespace(download=lambda path, **kwargs: b"fixture"), "app:/verified.png", self.digest, False)
        with YandexDiskStorage().open(name) as stream:
            self.assertEqual(stream.read(), b"fixture")

    @patch("yandex_market.disk_media.disk_token", return_value="fake")
    @patch("yandex_market.disk_client.DiskClient.publish_image")
    @patch("yandex_market.draft_images.normalized_image", side_effect=[b"first", ValidationError("bad image")])
    def test_whole_batch_is_validated_before_upload(self, normalized, publish, token):
        draft = SimpleNamespace(integration=self.integration, product=SimpleNamespace(is_archived=False))
        with self.assertRaises(ValidationError):
            prepare_images(draft, [{"data": b"first"}, {"data": b"bad"}])
        publish.assert_not_called()
