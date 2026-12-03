"""Ссылки FieldFile на Диск; старые локальные файлы доступны только для переноса."""
import re

from django.core import signing
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import Storage, default_storage
from django.urls import reverse
from django.utils.deconstruct import deconstructible

from .disk_client import ROOT, DiskClient

PREFIX = "ymdisk/"
REFERENCE = re.compile(r"ymdisk/([1-9][0-9]*)/([0-9]{1,32})/(GB-(?:CD|TECH)-[1-9][0-9]*)/((?:_ai_imports/[0-9a-f]{32}-)?[0-9a-f]{64}\.(?:png|zip))")


def is_disk_name(name):
    return str(name or "").startswith(PREFIX)


def reference_name(integration, path):
    from .disk_media import configuration
    name = f"{PREFIX}{integration.pk}/{configuration(integration)['uid']}/" + path.removeprefix(ROOT + "/")
    parse_reference(name)
    return name


def parse_reference(name):
    match = REFERENCE.fullmatch(str(name))
    if not match:
        raise ValidationError("Некорректная ссылка CRM на файл Диска.")
    integration_id, uid, card, filename = match.groups()
    archive = "/" in filename
    if archive != filename.endswith(".zip"):
        raise ValidationError("Некорректный тип файла Диска.")
    digest = filename.rsplit("/", 1)[-1].removesuffix(".zip").removesuffix(".png").split("-")[-1]
    return int(integration_id), uid, ROOT + "/" + card + "/" + filename, digest, archive


def resolve_reference(name):
    from .models import Integration
    from .disk_media import configuration, disk_token
    integration_id, uid, path, digest, archive = parse_reference(name)
    integration = Integration.objects.get(pk=integration_id)
    if str(configuration(integration).get("uid")) != uid:
        raise ValidationError("Этот файл принадлежит другому аккаунту Диска. Подключите исходный аккаунт магазина.")
    return DiskClient(disk_token(integration)), path, digest, archive


@deconstructible
class YandexDiskStorage(Storage):
    def _open(self, name, mode="rb"):
        if mode not in {"r", "rb"}:
            raise ValidationError("Файлы Диска неизменяемы; загрузите новую версию.")
        if not is_disk_name(name):
            return default_storage.open(name, mode)
        client, path, digest, archive = resolve_reference(name)
        return ContentFile(client.download(path, max_size=(50 if archive else 10) * 1024 * 1024, sha256=digest), name=name)

    def _save(self, name, content):
        raise ValidationError("Изображения Маркета нужно подготовить на Диске до записи в базу CRM.")

    def exists(self, name):
        if not is_disk_name(name):
            return default_storage.exists(name)
        client, path, _, _ = resolve_reference(name)
        return client.metadata(path) is not None

    def size(self, name):
        if not is_disk_name(name):
            return default_storage.size(name)
        client, path, _, _ = resolve_reference(name)
        return (client.metadata(path) or {}).get("size", 0)

    def url(self, name):
        if not is_disk_name(name):
            return default_storage.url(name)
        if parse_reference(name)[4]:
            raise ValidationError("AI-предпросмотр доступен только создавшему его сотруднику.")
        token = signing.dumps(name, salt="yandex-disk-preview")
        return reverse("yandex_market:disk_preview", args=[token])

    def delete(self, name):
        if not is_disk_name(name):
            default_storage.delete(name)
        # Фотографии и закрытые ZIP на Диске удаляются отдельной явной операцией.

    def path(self, name):
        if is_disk_name(name):
            raise NotImplementedError("Файл находится на Яндекс Диске.")
        return default_storage.path(name)
