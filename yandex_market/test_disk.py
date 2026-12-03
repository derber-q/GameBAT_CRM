"""Изолированные проверки структуры Диска; HTTP полностью подменён."""
import hashlib
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from .client import MarketError
from .disk_client import ROOT, DiskClient, request_json, share_url


class DiskImagesTests(SimpleTestCase):
    def setUp(self):
        self.client = DiskClient("fake-token")
        self.data = b"fake-image-for-mocked-upload"
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.path = ROOT + "/GB-CD-469/" + self.digest + ".png"
        self.row = {"type": "file", "size": len(self.data), "sha256": self.digest}
        self.public = "https://disk.yandex.ru/i/fake-image"

    @patch("yandex_market.disk_client.request_json")
    def test_upload_is_immutable_and_only_file_is_public(self, http):
        with patch.object(self.client, "folder") as folder, patch.object(self.client, "metadata",
                side_effect=[None, self.row, {**self.row, "public_url": self.public}]), patch.object(self.client, "call",
                side_effect=[{"href": "https://uploader1d.dst.yandex.net/upload-target/fake", "method": "PUT"}, {}]) as call:
            result = self.client.publish_image("GB-CD-469", self.data)
        self.assertEqual([item.args[0] for item in folder.call_args_list], [ROOT, ROOT + "/GB-CD-469"])
        self.assertEqual(result["path"], self.path)
        self.assertEqual(result["public_url"], self.public)
        self.assertEqual(call.call_args_list[0].kwargs, {"path": self.path, "overwrite": "false"})
        self.assertEqual(call.call_args_list[1].kwargs["path"], self.path)
        self.assertEqual(call.call_args_list[1].kwargs["body"], {
            "public_settings": {"accesses": [{"macros": ["all"], "rights": ["read"]}]}})
        self.assertNotIn("token", http.call_args.kwargs)

    def test_existing_identical_file_is_reused(self):
        with patch.object(self.client, "folder"), patch.object(self.client, "metadata",
                return_value={**self.row, "public_url": self.public}), patch.object(self.client, "call") as call:
            self.assertEqual(self.client.publish_image("GB-CD-469", self.data)["public_url"], self.public)
        call.assert_not_called()

    @patch("yandex_market.disk_client.request_json")
    def test_current_disk_upload_host_is_supported_without_oauth_header(self, http):
        with patch.object(self.client, "folder"), patch.object(self.client, "metadata",
                side_effect=[None, {**self.row, "public_url": self.public}]), patch.object(self.client, "call",
                return_value={"href": "https://uploader49abc.disk.yandex.net/upload-target/fake", "method": "PUT"}):
            self.client.publish_image("GB-CD-469", self.data)
        self.assertNotIn("token", http.call_args.kwargs)

    def test_conflicting_file_is_never_overwritten_or_published(self):
        with patch.object(self.client, "folder"), patch.object(self.client, "metadata",
                return_value={**self.row, "sha256": "0" * 64}), patch.object(self.client, "call") as call:
            with self.assertRaises(ValidationError):
                self.client.publish_image("GB-CD-469", self.data)
        call.assert_not_called()

    @patch("yandex_market.disk_client.request_json")
    def test_untrusted_upload_host_is_rejected(self, http):
        with patch.object(self.client, "folder"), patch.object(self.client, "metadata", return_value=None), patch.object(
                self.client, "call", return_value={"href": "https://attacker.example/upload-target/fake", "method": "PUT"}):
            with self.assertRaises(MarketError):
                self.client.publish_image("GB-CD-469", self.data)
        http.assert_not_called()

    def test_folder_cannot_escape_card_directory(self):
        with self.assertRaises(ValidationError):
            self.client.publish_image("GB-CD-469/../../private", self.data)

    def test_temporary_and_foreign_links_are_rejected(self):
        for url in ("http://disk.yandex.ru/i/test", "https://downloader.disk.yandex.ru/file/test",
                "https://disk.yandex.ru.evil.example/i/test", "https://disk.yandex.ru/i/test?expires=1"):
            with self.subTest(url=url), self.assertRaises(ValidationError):
                share_url(url)

    @override_settings(GAMEBAT_ENV="local_test")
    @patch("yandex_market.disk_client.build_opener")
    def test_local_test_cannot_call_real_api(self, opener):
        with self.assertRaises(ValidationError):
            request_json("https://cloud-api.yandex.net/v1/disk/")
        opener.assert_not_called()
