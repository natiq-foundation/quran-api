"""Provider-pluggable messenger mini-app authentication.

Each provider implements ``verify(init_data)`` plus user extraction. Adding
Telegram later is a new adapter registered in ``PROVIDERS``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl

import requests
from django.conf import settings
from django.db import IntegrityError, transaction

from account.models import CustomUser, MessengerAccount, UserName

logger = logging.getLogger(__name__)

DEFAULT_INIT_DATA_MAX_AGE_SECONDS = 86400
EITAA_REMOTE_VERIFY_URL = "https://eitaayar.ir/api/app/verify"
EITAA_REMOTE_VERIFY_TIMEOUT_SECONDS = 5
AUTH_DATE_FUTURE_SKEW_SECONDS = 60


class MessengerAuthError(Exception):
    """initData is missing, malformed, tampered, or stale."""


class MessengerConfigError(Exception):
    """Required messenger auth configuration is missing."""


@dataclass(frozen=True)
class MessengerIdentity:
    provider: str
    external_id: str
    first_name: str
    last_name: str
    language_code: str
    username_hint: str


def _setting_or_env(name: str, default: Any = None) -> Any:
    if hasattr(settings, name):
        value = getattr(settings, name)
        if value is not None and value != "":
            return value
    env_value = os.environ.get(name)
    if env_value is not None and env_value != "":
        return env_value
    return default


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_init_data(init_data: str) -> dict[str, str]:
    if not isinstance(init_data, str) or not init_data.strip():
        raise MessengerAuthError("Invalid messenger authentication data.")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    except ValueError as exc:
        raise MessengerAuthError("Invalid messenger authentication data.") from exc
    if not pairs:
        raise MessengerAuthError("Invalid messenger authentication data.")
    return dict(pairs)


def build_data_check_string(fields: dict[str, str]) -> str:
    pairs = [f"{key}={value}" for key, value in fields.items() if key != "hash"]
    pairs.sort()
    return "\n".join(pairs)


def webapp_hmac_hex(app_token: str, data_check_string: str) -> str:
    secret_key = hmac.new(
        b"WebAppData", app_token.encode("utf-8"), hashlib.sha256
    ).digest()
    return hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def hashes_match(expected: str, received: str) -> bool:
    if not expected or not received:
        return False
    try:
        return hmac.compare_digest(expected.lower(), received.lower())
    except (TypeError, ValueError):
        return False


def reject_stale_auth_date(fields: dict[str, str], max_age_seconds: int) -> None:
    raw = fields.get("auth_date")
    if raw is None or raw == "":
        raise MessengerAuthError("Invalid messenger authentication data.")
    try:
        auth_date = int(raw)
    except (TypeError, ValueError) as exc:
        raise MessengerAuthError("Invalid messenger authentication data.") from exc
    now = int(time.time())
    if auth_date > now + AUTH_DATE_FUTURE_SKEW_SECONDS:
        raise MessengerAuthError("Invalid messenger authentication data.")
    if now - auth_date > max_age_seconds:
        raise MessengerAuthError("Invalid messenger authentication data.")


def parse_user_object(fields: dict[str, str]) -> dict[str, Any]:
    raw = fields.get("user")
    if not raw:
        raise MessengerAuthError("Invalid messenger authentication data.")
    try:
        user = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise MessengerAuthError("Invalid messenger authentication data.") from exc
    if not isinstance(user, dict) or user.get("id") in (None, ""):
        raise MessengerAuthError("Invalid messenger authentication data.")
    return user


def client_ip(request) -> str:
    if request is None:
        return ""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR") or ""


class MessengerProvider:
    name: str = ""

    def verify(self, init_data: str, request=None) -> dict[str, str]:
        raise NotImplementedError

    def extract_user(self, fields: dict[str, str]) -> MessengerIdentity:
        raise NotImplementedError

    def authenticate(self, init_data: str, request=None) -> MessengerIdentity:
        fields = self.verify(init_data, request=request)
        return self.extract_user(fields)


class EitaaProvider(MessengerProvider):
    name = MessengerAccount.EITAA

    def _app_token(self) -> str:
        token = _setting_or_env("EITAA_APP_TOKEN", "")
        if not token:
            raise MessengerConfigError("Messenger authentication is not configured.")
        return str(token)

    def _max_age_seconds(self) -> int:
        return _as_int(
            _setting_or_env(
                "EITAA_INIT_DATA_MAX_AGE_SECONDS", DEFAULT_INIT_DATA_MAX_AGE_SECONDS
            ),
            DEFAULT_INIT_DATA_MAX_AGE_SECONDS,
        )

    def _remote_verify_enabled(self) -> bool:
        return _as_bool(_setting_or_env("EITAA_REMOTE_VERIFY", False))

    def verify(self, init_data: str, request=None) -> dict[str, str]:
        token = self._app_token()
        fields = parse_init_data(init_data)
        received_hash = fields.get("hash", "")
        expected = webapp_hmac_hex(token, build_data_check_string(fields))
        if not hashes_match(expected, received_hash):
            raise MessengerAuthError("Invalid messenger authentication data.")
        reject_stale_auth_date(fields, self._max_age_seconds())
        parse_user_object(fields)
        if self._remote_verify_enabled():
            self._remote_verify(token, received_hash, client_ip(request))
        return fields

    def _remote_verify(self, token: str, received_hash: str, ip: str) -> None:
        try:
            response = requests.post(
                EITAA_REMOTE_VERIFY_URL,
                json={"token": token, "hash": received_hash, "ip": ip},
                timeout=EITAA_REMOTE_VERIFY_TIMEOUT_SECONDS,
            )
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Eitaa remote hash verification failed: %s", exc)
            raise MessengerAuthError("Invalid messenger authentication data.") from exc
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise MessengerAuthError("Invalid messenger authentication data.")

    def extract_user(self, fields: dict[str, str]) -> MessengerIdentity:
        user = parse_user_object(fields)
        external_id = str(user["id"])
        first_name = str(user.get("first_name") or "").strip()
        last_name = str(user.get("last_name") or "").strip()
        language_code = str(user.get("language_code") or "").strip()
        return MessengerIdentity(
            provider=self.name,
            external_id=external_id,
            first_name=first_name,
            last_name=last_name,
            language_code=language_code,
            username_hint=f"{self.name}_{external_id}",
        )


PROVIDERS: dict[str, MessengerProvider] = {
    EitaaProvider.name: EitaaProvider(),
}


def get_provider(name: str) -> MessengerProvider | None:
    return PROVIDERS.get(name)


def display_name_from_identity(identity: MessengerIdentity) -> str:
    parts = [part for part in (identity.first_name, identity.last_name) if part]
    name = " ".join(parts).strip()
    if name:
        return name[:255]
    return identity.username_hint[:255]


def _language_code(identity: MessengerIdentity) -> str:
    code = identity.language_code or "und"
    return code[:3]


def _upsert_user_name(
    user: CustomUser, name_type: str, text: str, language: str, is_primary: bool
) -> None:
    text = (text or "").strip()
    existing = (
        UserName.objects.filter(user=user, type=name_type)
        .order_by("created_at")
        .first()
    )
    if not text:
        if existing:
            existing.delete()
        return
    if existing:
        changed = False
        if existing.text != text:
            existing.text = text
            changed = True
        if existing.language != language:
            existing.language = language
            changed = True
        if is_primary and not existing.is_primary:
            existing.is_primary = True
            changed = True
        if changed:
            existing.save()
        return
    UserName.objects.create(
        user=user,
        language=language,
        type=name_type,
        text=text,
        is_primary=is_primary,
    )


def refresh_identity_names(user: CustomUser, identity: MessengerIdentity) -> None:
    display_name = display_name_from_identity(identity)
    if user.display_name != display_name:
        user.display_name = display_name
        user.save(update_fields=["display_name"])
    language = _language_code(identity)
    _upsert_user_name(
        user, UserName.GIVEN_NAME, identity.first_name, language, is_primary=True
    )
    _upsert_user_name(
        user, UserName.FAMILY_NAME, identity.last_name, language, is_primary=False
    )


def _create_user_for_identity(identity: MessengerIdentity) -> CustomUser:
    user = CustomUser(
        username=identity.username_hint[:150],
        display_name=display_name_from_identity(identity),
        email="",
    )
    user.set_unusable_password()
    user.save()
    MessengerAccount.objects.create(
        user=user,
        provider=identity.provider,
        external_id=identity.external_id,
    )
    refresh_identity_names(user, identity)
    return user


def get_or_create_messenger_user(identity: MessengerIdentity) -> CustomUser:
    account = (
        MessengerAccount.objects.select_related("user")
        .filter(provider=identity.provider, external_id=identity.external_id)
        .first()
    )
    if account is not None:
        refresh_identity_names(account.user, identity)
        return account.user

    try:
        with transaction.atomic():
            return _create_user_for_identity(identity)
    except IntegrityError:
        account = (
            MessengerAccount.objects.select_related("user")
            .filter(provider=identity.provider, external_id=identity.external_id)
            .first()
        )
        if account is None:
            raise
        refresh_identity_names(account.user, identity)
        return account.user
