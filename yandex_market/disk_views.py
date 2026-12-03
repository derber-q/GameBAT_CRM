"""Подключение аккаунта магазина через экранный код OAuth с PKCE."""
import base64
import hashlib
import re
import secrets
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from integrations.crypto import decrypt_secret, encrypt_secret
from .client import MarketError
from .disk_client import REDIRECT_URI, SCOPES, DiskClient, account_info, exchange_code
from .disk_media import _lock_integration, configuration, status, storage_signature
from .models import Integration
from .services import audit
from .views import access


@sensitive_variables()
def _start(request, integration, key):
    client_id = request.POST.get("client_id", "").strip()
    if not re.fullmatch(r"[a-fA-F0-9]{32}", client_id):
        raise ValidationError("Укажите ClientID вашего OAuth-приложения: 32 символа.")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    request.session[key] = {"client_id": client_id, "verifier": encrypt_secret(verifier),
        "actor": request.user.pk, "created_at": timezone.now().timestamp()}
    return redirect("https://oauth.yandex.ru/authorize?" + urlencode({"response_type": "code", "client_id": client_id,
        "redirect_uri": REDIRECT_URI, "scope": SCOPES, "force_confirm": "yes", "state": secrets.token_urlsafe(24),
        "code_challenge": challenge, "code_challenge_method": "S256"}))


def _pending(request, key):
    pending = request.session.get(key, {})
    if pending.get("actor") != request.user.pk or timezone.now().timestamp() - pending.get("created_at", 0) > 600:
        request.session.pop(key, None)
        raise ValidationError("Подключение истекло. Начните авторизацию заново.")
    return pending


@sensitive_variables()
def _exchange(request, integration, key):
    pending = _pending(request, key)
    code = request.POST.get("code", "").strip()
    if not re.fullmatch(r"(?:[0-9]{7}|[A-Za-z0-9]{16})", code) or not pending.get("verifier"):
        raise ValidationError("Введите код со страницы Яндекса целиком: 7 цифр или 16 букв и цифр.")
    result = exchange_code(pending["client_id"], code, decrypt_secret(pending["verifier"]))
    account = account_info(result["access_token"])
    if account.get("uid") == "" or not result.get("expires_in"):
        raise ValidationError("Яндекс не подтвердил срок действия доступа.")
    # Проверяем разрешение на папку приложения до включения подключения.
    DiskClient(result["access_token"]).folder("app:/")
    request.session[key] = {"client_id": pending["client_id"], "actor": request.user.pk,
        "created_at": timezone.now().timestamp(), "token": encrypt_secret(result["access_token"]),
        "expires_at": timezone.now().timestamp() + max(0, int(result["expires_in"]) - 60), **account}


def _connect(request, integration, key):
    pending = _pending(request, key)
    if (not pending.get("token") or pending.get("expires_at", 0) <= timezone.now().timestamp()
            or request.POST.get("confirm_account") != "yes"):
        raise ValidationError("Подтвердите аккаунт магазина и публикацию выбранных фотографий.")
    with transaction.atomic():
        current = _lock_integration(integration.pk, storage_signature(integration))
        current.configuration = {**current.configuration, "yandex_disk": {
            **{name: pending[name] for name in ("client_id", "token", "expires_at", "uid", "login")},
            "enabled": True, "version": secrets.token_hex(16), "checked_at": timezone.now().isoformat()}}
        current.save(update_fields=["configuration"])
        audit(current, request.user, "disk_connected", current.pk, account_uid=pending["uid"], folder="ReSOURCE_Market")
    request.session.pop(key, None)
    messages.success(request, "Яндекс Диск подключён. Для каждой карточки будет отдельная папка в ReSOURCE_Market.")


@never_cache
@sensitive_post_parameters("code", "token")
@access("manage_settings")
@require_http_methods(["GET", "POST"])
def settings_view(request, pk):
    integration = get_object_or_404(Integration, pk=pk)
    key = f"ym_disk_auth_{integration.pk}"
    error = ""
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "start":
                response = _start(request, integration, key)
                response["Referrer-Policy"] = "same-origin"
                return response
            if action == "exchange":
                _exchange(request, integration, key)
            elif action == "connect":
                _connect(request, integration, key)
                return redirect("yandex_market:disk_settings", pk=pk)
            elif action == "disconnect":
                if request.POST.get("confirm_disconnect") != "yes":
                    raise ValidationError("Подтвердите отключение Диска.")
                with transaction.atomic():
                    current = _lock_integration(pk, storage_signature(integration))
                    current.configuration = {**current.configuration, "yandex_disk": {"enabled": False}}
                    current.save(update_fields=["configuration"])
                    audit(current, request.user, "disk_disconnected", pk)
                request.session.pop(key, None)
                messages.success(request, "Диск отключён. Размещённые фотографии и ссылки сохранены.")
                return redirect("yandex_market:disk_settings", pk=pk)
            elif action == "cancel":
                request.session.pop(key, None)
            else:
                raise ValidationError("Неизвестное действие Диска.")
        except (ValidationError, MarketError) as exc:
            error = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
    pending = request.session.get(key, {})
    if pending and (pending.get("actor") != request.user.pk or timezone.now().timestamp() - pending.get("created_at", 0) > 600):
        request.session.pop(key, None)
        pending = {}
    response = render(request, "yandex_market/disk_settings.html", {"integration": integration,
        "disk": status(integration), "error": error, "client_id": configuration(integration).get("client_id", ""),
        "pending_login": pending.get("login", ""), "pending_code": bool(pending.get("verifier"))}, status=400 if error else 200)
    # no-referrer даёт Origin: null при POST по HTTP и блокирует штатный CSRF.
    # same-origin сохраняет проверку форм CRM, не раскрывая адрес внешним сайтам.
    response["Referrer-Policy"] = "same-origin"
    return response
