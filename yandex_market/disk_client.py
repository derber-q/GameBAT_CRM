"""Ограниченный клиент Диска: папка приложения, неизменяемые файлы, публичные ссылки."""
import hashlib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, build_opener

from django.core.exceptions import ValidationError
from django.db import connection

from core.external_policy import require_live_operation
from .client import MarketError, NoRedirect

API = "https://cloud-api.yandex.net/v1/disk"
ROOT = "app:/ReSOURCE_Market"
SCOPES = "cloud_api:disk.app_folder login:info"
REDIRECT_URI = "https://oauth.yandex.ru/verification_code"


def request_json(url, *, method="GET", data=None, token="", content_type=None, missing_ok=False, timeout=45):
    """Не следуем перенаправлениям и не включаем ответы/реквизиты API в ошибки."""
    require_live_operation("yandex_disk")
    if connection.in_atomic_block:
        raise ValidationError("Запрос Диска нельзя выполнять внутри транзакции базы данных.")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "OAuth " + token
    if content_type:
        headers["Content-Type"] = content_type
    try:
        with build_opener(NoRedirect()).open(Request(url, data=data, headers=headers, method=method), timeout=timeout) as response:
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise MarketError("Слишком большой ответ Яндекса.", "DISK_RESPONSE")
            if response.status == 202:
                raise MarketError("Диск обрабатывает файл. Загрузка будет проверена повторно.", "DISK_PENDING", retryable=True)
            result = json.loads(body) if body else {}
            if not isinstance(result, dict):
                raise ValueError
            return result
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status == 404 and missing_ok:
            return None
        labels = {400: "Яндекс отклонил параметры запроса или код авторизации.",
            401: "Авторизация Диска истекла. Подключите аккаунт заново.",
            403: "Недостаточно прав Диска. Проверьте разрешение на папку приложения.",
            409: "Файл или папка уже существует на Диске.", 507: "На Яндекс Диске закончилось место."}
        raise MarketError(labels.get(status, "Яндекс Диск временно недоступен."), "DISK_HTTP", status=status,
            retryable=status in {409, 423, 429} or status >= 500) from None
    except (URLError, TimeoutError, OSError):
        raise MarketError("Нет ответа Яндекс Диска. Задание можно повторить.", "DISK_NETWORK", retryable=True) from None
    except (ValueError, UnicodeError):
        raise MarketError("Некорректный ответ Яндекса.", "DISK_RESPONSE") from None


def exchange_code(client_id, code, verifier):
    result = request_json("https://oauth.yandex.ru/token", method="POST", content_type="application/x-www-form-urlencoded",
        data=urlencode({"grant_type": "authorization_code", "client_id": client_id, "code": code,
            "code_verifier": verifier}).encode("ascii"))
    token = result.get("access_token")
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise MarketError("Яндекс не выдал токен Диска.", "DISK_AUTH")
    if "scope" in result and "cloud_api:disk.app_folder" not in result["scope"].split():
        raise MarketError("Не выдано разрешение на папку приложения Диска.", "DISK_SCOPE")
    return result


def account_info(token):
    result = request_json("https://login.yandex.ru/info?format=json", token=token)
    if not result.get("id") or not result.get("login"):
        raise MarketError("Яндекс не вернул имя аккаунта. Проверьте разрешение login:info.", "DISK_ACCOUNT")
    return {"uid": str(result["id"]), "login": str(result["login"])}


def share_url(value):
    parsed = urlparse(str(value or ""))
    if (parsed.scheme != "https" or parsed.hostname not in {"disk.yandex.ru", "disk.yandex.com", "yadi.sk"}
            or parsed.username or parsed.password or parsed.port not in (None, 443) or parsed.fragment
            or parsed.query or not parsed.path.startswith(("/i/", "/d/"))):
        raise ValidationError("Диск не вернул постоянную публичную ссылку на файл.")
    return value


class DiskClient:
    def __init__(self, token):
        self.token = token

    def call(self, endpoint="/resources", *, method="GET", body=None, **params):
        return request_json(API + endpoint + "?" + urlencode(params), method=method, token=self.token,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            content_type="application/json" if body is not None else None,
            missing_ok=method == "GET" and endpoint == "/resources")

    def metadata(self, path):
        return self.call(path=path, fields="type,size,sha256,md5,public_url")

    def folder(self, path):
        row = self.metadata(path)
        if row is None:
            try:
                self.call(method="PUT", path=path)
            except MarketError as exc:
                if exc.status != 409:
                    raise
            row = self.metadata(path)
        if not row or row.get("type") != "dir":
            raise ValidationError("Путь папки CRM на Диске занят файлом.")

    def _upload(self, path, data, content_type):
        row = self.metadata(path)
        if row is None:
            target = self.call("/resources/upload", path=path, overwrite="false")
            parsed = urlparse(target.get("href", ""))
            if (parsed.scheme != "https" or not re.fullmatch(r"uploader[a-z0-9-]+\.(?:dst|disk)\.yandex\.net", parsed.hostname or "")
                    or parsed.username or parsed.password or parsed.port not in (None, 443)
                    or parsed.fragment or not parsed.path.startswith("/upload-target/") or target.get("method") != "PUT"):
                raise MarketError("Диск вернул недопустимый адрес загрузки.", "DISK_UPLOAD_URL")
            request_json(target["href"], method="PUT", data=data, content_type=content_type, timeout=180)
            row = self.metadata(path)
        digest = hashlib.sha256(data).hexdigest()
        if (not row or row.get("type") != "file" or row.get("size") != len(data)
                or (row.get("sha256") != digest and not (not row.get("sha256") and row.get("md5") == hashlib.md5(data).hexdigest()))):
            raise ValidationError("Не подтверждено совпадение файла на Диске. Файл не перезаписывался.")
        return row

    def publish_image(self, card_folder, data, *, publish=True):
        if not re.fullmatch(r"GB-(?:CD|TECH)-[1-9][0-9]*", card_folder):
            raise ValidationError("Недопустимое имя папки карточки Диска.")
        if not data or len(data) > 10 * 1024 * 1024:
            raise ValidationError("Фотография Диска должна быть не больше 10 МБ.")
        digest = hashlib.sha256(data).hexdigest()
        folder = ROOT + "/" + card_folder
        path = folder + "/" + digest + ".png"
        self.folder(ROOT)
        self.folder(folder)
        row = self._upload(path, data, "image/png")
        if publish and not row.get("public_url"):
            self.call("/resources/publish", method="PUT", path=path, allow_address_access="true",
                body={"public_settings": {"accesses": [{"macros": ["all"], "rights": ["read"]}]}})
            row = self.metadata(path)
        return {"sha256": digest, "size": len(data), "path": path,
            "public_url": share_url((row or {}).get("public_url")) if publish else ""}

    def store_archive(self, card_folder, import_id, data):
        if not re.fullmatch(r"GB-(?:CD|TECH)-[1-9][0-9]*", card_folder) or not re.fullmatch(r"[0-9a-f]{32}", import_id):
            raise ValidationError("Неверная папка AI-предпросмотра.")
        if len(data) > 50 * 1024 * 1024:
            raise ValidationError("AI ZIP превышает 50 МБ.")
        folder = ROOT + "/" + card_folder
        for path in (ROOT, folder, folder + "/_ai_imports"):
            self.folder(path)
        path = folder + "/_ai_imports/" + import_id + "-" + hashlib.sha256(data).hexdigest() + ".zip"
        self._upload(path, data, "application/zip")
        return path

    def download(self, path, *, max_size, sha256):
        for attempt in range(2):
            try:
                return self._download_once(path, max_size=max_size, sha256=sha256)
            except MarketError as exc:
                if attempt or not exc.retryable or exc.code not in {"DISK_DOWNLOAD", "DISK_NETWORK"}:
                    raise

    def _download_once(self, path, *, max_size, sha256):
        target = self.call("/resources/download", path=path)
        url = target.get("href", "")
        parsed = urlparse(url)
        if (target.get("method") != "GET" or parsed.scheme != "https" or parsed.hostname not in {"downloader.dst.yandex.ru", "downloader.disk.yandex.ru"}
                or parsed.username or parsed.password or parsed.port not in (None, 443) or parsed.fragment):
            raise MarketError("Диск вернул неизвестный адрес скачивания.", "DISK_DOWNLOAD_URL")
        require_live_operation("yandex_disk")
        if connection.in_atomic_block:
            raise ValidationError("Скачивание Диска нельзя выполнять внутри транзакции.")
        headers = {"Authorization": "OAuth " + self.token}
        try:
            for attempt in range(2):
                try:
                    with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=120) as response:
                        data = response.read(max_size + 1)
                    break
                except HTTPError as exc:
                    redirect = exc.headers.get("Location", "")
                    code = exc.code
                    exc.close()
                    parsed = urlparse(redirect)
                    if (attempt or code != 302 or parsed.scheme != "https" or not (parsed.hostname or "").endswith(".storage.yandex.net")
                            or parsed.username or parsed.password or parsed.port not in (None, 443) or parsed.fragment):
                        raise MarketError("Диск не подтвердил скачивание файла.", "DISK_DOWNLOAD", retryable=code >= 500) from None
                    url, headers = redirect, {}
            if len(data) > max_size or hashlib.sha256(data).hexdigest() != sha256:
                raise ValidationError("Содержимое файла Диска не совпадает с сохранённой контрольной суммой.")
            return data
        except (URLError, TimeoutError, OSError):
            raise MarketError("Не удалось прочитать файл с Диска.", "DISK_DOWNLOAD", retryable=True) from None
