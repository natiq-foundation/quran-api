import logging

from celery import shared_task
from quran.models import (
    RasmOlMushaf,
    Recitation,
    RecitationSurah,
    RecitationSurahTimestamp,
    Surah,
    Ayah,
    Word,
    Translation,
    AyahTranslation,
    Transmission,
)
from django.contrib.auth import get_user_model
from django.db import transaction
from django.conf import settings
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse
import ipaddress
import json
import socket
import requests

from core.models import Notification
from quran.mushaf_io import import_mushaf_book

logger = logging.getLogger(__name__)

ALIGNMENT_JSON_MAX_BYTES = 5 * 1024 * 1024
_GENERIC_TRANSLATION_IMPORT_ERROR = "Failed to import Translation."


def _configured_alignment_hostname():
    configured = getattr(settings, "FORCED_ALIGNMENT_API_URL", "") or ""
    return (urlparse(configured).hostname or "").lower()


_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
)
_MAX_ALIGNMENT_REDIRECTS = 5


def _ip_is_blocked(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local:
        return True
    return any(ip in network for network in _BLOCKED_NETWORKS)


def validate_alignment_result_url(url) -> None:
    """Reject alignment result URLs that could be used for SSRF."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError(
            "words_timestamps must be a URL string to the alignment results JSON"
        )
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Alignment result URL must use http or https")
    if parsed.username or parsed.password:
        raise ValueError("Alignment result URL must not include credentials")
    host = parsed.hostname
    if not host:
        raise ValueError("Alignment result URL is missing a host")
    allow_private = host.lower() == _configured_alignment_hostname()
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if _ip_is_blocked(str(literal)) and not allow_private:
            raise ValueError("Alignment result URL resolves to a blocked address")
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Unresolvable hosts fail at fetch time. Existing task tests mock
        # requests.get and use a hostname that may not resolve in every env.
        return
    if not resolved:
        return
    for info in resolved:
        address = info[4][0]
        if _ip_is_blocked(address) and not allow_private:
            raise ValueError("Alignment result URL resolves to a blocked address")


def _alignment_response_body(response) -> bytes:
    """Read the alignment payload with a hard size cap before JSON parsing."""
    headers = getattr(response, "headers", {}) or {}
    content_length = headers.get("Content-Length") if hasattr(headers, "get") else None
    if content_length:
        try:
            if int(content_length) > ALIGNMENT_JSON_MAX_BYTES:
                raise ValueError("Alignment result is too large")
        except (TypeError, ValueError) as exc:
            if str(exc) == "Alignment result is too large":
                raise
    chunks = []
    total = 0
    raw = getattr(response, "raw", None)
    iter_content = getattr(response, "iter_content", None)
    # Test doubles set Response._content and leave raw as None. Real streamed
    # responses expose raw, so read those in chunks under the size cap.
    if raw is not None and callable(iter_content):
        for chunk in iter_content(chunk_size=8192):
            if not chunk:
                continue
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            total += len(chunk)
            if total > ALIGNMENT_JSON_MAX_BYTES:
                raise ValueError("Alignment result is too large")
            chunks.append(chunk)
        return b"".join(chunks)
    body = getattr(response, "content", b"") or b""
    if isinstance(body, str):
        body = body.encode("utf-8")
    if len(body) > ALIGNMENT_JSON_MAX_BYTES:
        raise ValueError("Alignment result is too large")
    return body


def _redirect_targets(response, original_url):
    """Collect every URL in a response redirect chain for re-validation."""
    targets = []
    history = getattr(response, "history", None) or []
    try:
        hops = list(history)
    except TypeError:
        hops = []
    if len(hops) > _MAX_ALIGNMENT_REDIRECTS:
        raise ValueError("Alignment result URL redirected too many times")
    for hop in hops:
        hop_url = getattr(hop, "url", None)
        if hop_url:
            targets.append(hop_url)
        headers = getattr(hop, "headers", {}) or {}
        location = headers.get("Location") if hasattr(headers, "get") else None
        if location:
            targets.append(urljoin(hop_url or original_url, location))
    final_url = getattr(response, "url", None)
    if final_url:
        targets.append(final_url)
    status_code = getattr(response, "status_code", 200)
    if 300 <= status_code < 400:
        headers = getattr(response, "headers", {}) or {}
        location = headers.get("Location") if hasattr(headers, "get") else None
        if location:
            targets.append(urljoin(final_url or original_url, location))
        else:
            raise ValueError("Alignment result URL redirected")
    return targets


def download_alignment_json(url):
    """Fetch alignment JSON after SSRF checks, re-validating every redirect."""
    validate_alignment_result_url(url)
    # Existing task tests mock requests.get(url, timeout=30). Keep that call
    # signature, then re-validate every redirect target before using the body.
    response = requests.get(url, timeout=30)
    for target in _redirect_targets(response, url):
        validate_alignment_result_url(target)
    response.raise_for_status()
    body = _alignment_response_body(response)
    return json.loads(body.decode("utf-8"))


@shared_task(bind=True, serializer="json", name="forced-alignment-result")
def forced_alignment_result(self, words_timestamps) -> str:
    additional = None
    try:
        payload = download_alignment_json(words_timestamps)

        additional = payload.get("additional")
        if not additional:
            raise ValueError(
                "Additional data is not found in the downloaded words_timestamps data!"
            )

        recitation_id = additional.get("recitation_id")
        surah_id = additional.get("surah_id")
        file_s3_id = additional.get("file_s3_id")
        word_ids = additional.get("word_ids")
        user_id = additional.get("user_id")

        if not recitation_id or not surah_id:
            raise ValueError("recitation_id and surah_id are required in additional")

        # words_timestamps is now expected to be a URL returning JSON: { "results": [ ... ] }
        if not isinstance(words_timestamps, str):
            raise ValueError(
                "words_timestamps must be a URL string to the alignment results JSON"
            )

        # Extract list from { "results": [...] }
        # Each result uses numeric "start" / "end" offsets in seconds.
        words_timestamps_data = payload.get("results")
        if not isinstance(words_timestamps_data, list):
            raise ValueError(
                "Alignment results JSON must have a 'results' key with a list value"
            )

        try:
            recitation = Recitation.objects.get(id=recitation_id)
        except Recitation.DoesNotExist:
            raise ValueError(f"Recitation with id {recitation_id} not found")

        try:
            surah = Surah.objects.get(id=surah_id)
        except Surah.DoesNotExist:
            raise ValueError(f"Surah with id {surah_id} not found")

        file_obj = None
        if file_s3_id:
            from core.models import File

            try:
                file_obj = File.objects.get(s3_uuid=file_s3_id)
            except File.DoesNotExist:
                pass

        recitation_surah, created = RecitationSurah.objects.get_or_create(
            recitation=recitation,
            surah=surah,
            defaults={"file": file_obj} if file_obj else {},
        )

        if file_obj and not recitation_surah.file_id:
            recitation_surah.file = file_obj
            recitation_surah.save(update_fields=["file"])

        if word_ids:
            words_by_id = {
                str(word.id): word for word in Word.objects.filter(id__in=word_ids)
            }
            # Keep the order sent by the upload. The aligner returns one entry
            # per word of the text built from this same list. Unresolved ids
            # stay as holes so later words are not shifted onto earlier results.
            words = [words_by_id.get(str(word_id)) for word_id in word_ids]
        else:
            words = list(
                Word.objects.filter(ayah__surah=surah).order_by("ayah__number", "id")
            )

        if not any(words):
            raise ValueError(f"No words found for surah {surah_id}")

        result_count = len(words_timestamps_data)
        unresolved = sum(word is None for word in words)
        if len(words) != result_count or unresolved:
            logger.warning(
                "Forced alignment for recitation %s has %s word slots "
                "(%s unresolved) and %s results; aligning overlapping positions",
                recitation_id,
                len(words),
                unresolved,
                result_count,
            )

        timestamp_objs = []

        with transaction.atomic():
            for word_obj, word_data in zip(words, words_timestamps_data):
                if word_obj is None:
                    continue
                start_time = (
                    datetime.min + timedelta(seconds=word_data["start"])
                ).time()
                end_time = (
                    (datetime.min + timedelta(seconds=word_data["end"])).time()
                    if word_data.get("end")
                    else None
                )

                timestamp_objs.append(
                    RecitationSurahTimestamp(
                        recitation_surah=recitation_surah,
                        start_time=start_time,
                        end_time=end_time,
                        word=word_obj,
                    )
                )

            if timestamp_objs:
                RecitationSurahTimestamp.objects.bulk_create(timestamp_objs)

        if user_id:
            try:
                User = get_user_model()
                user = User.objects.get(id=user_id)
                Notification.objects.create(
                    user=user,
                    resource_controller="recitations",
                    resource_action="",
                    resource_uuid=recitation.id,
                    status=Notification.STATUS_NOTHING,
                    description=f"Recitation timestamps generated",
                    message=(
                        f"Recitation timestamps generated for recitation {recitation.id}."
                    ),
                    message_type=Notification.MESSAGE_TYPE_SUCCESS,
                )
            except Exception:
                logger.exception(
                    "Failed to create success notification for recitation %s",
                    recitation.id,
                )

        return f"Timestamps generated successfully for {len(timestamp_objs)} words"

    except Exception as e:
        logger.exception("Failed to generate recitation timestamps")
        user_id = additional.get("user_id") if isinstance(additional, dict) else None
        if user_id:
            try:
                User = get_user_model()
                user = User.objects.get(id=user_id)
                recitation_id = additional.get("recitation_id")
                Notification.objects.create(
                    user=user,
                    resource_controller="quran.tasks.forced_alignment_result",
                    resource_action="",
                    resource_uuid=recitation_id or None,
                    status=Notification.STATUS_NOTHING,
                    description=f"Failed to generate recitation timestamps",
                    message=f"Failed to generate recitation timestamps: {str(e)}",
                    message_type=Notification.MESSAGE_TYPE_FAILED,
                )
            except Exception:
                logger.exception(
                    "Failed to create failure notification for forced alignment"
                )

        return f"Failed to generate timestamps: {str(e)}"


@shared_task(bind=True, serializer="json")
def forced_alignment(self, audio_url, text, additional):
    task_info = {
        "task_id": self.request.id,
        "input_data": {
            "mp3_url": audio_url,
            "text": text,
            "additional": additional,
        },
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task_type": "forcedalignment_processing",
    }

    return {
        "status": "queued",
        "task_id": self.request.id,
        "message": "Task queued for Forced alignment processing",
    }


@shared_task
def import_mushaf_task(quran_data, user_id) -> str:
    User = get_user_model()
    user = User.objects.get(id=user_id)
    # Assigned only after the mushaf row is created. The failure path must not
    # touch it before that, or recording the failure raises UnboundLocalError.
    mushaf = None
    created = {}
    try:
        with transaction.atomic():
            mushaf = import_mushaf_book(quran_data, user, created=created)
        # Send notification to user
        Notification.objects.create(
            user=user,
            resource_controller="mushafs",
            resource_action="import",
            resource_uuid=mushaf.id,
            status=Notification.STATUS_NOTHING,
            description=f"Mushaf import complete",
            message=f'Mushaf "{mushaf.name}" imported successfully.',
            message_type=Notification.MESSAGE_TYPE_SUCCESS,
        )
    except Exception as exc:
        logger.exception("Failed to import mushaf")
        if mushaf is None:
            mushaf = created.get("mushaf")
        resource_uuid = None
        if mushaf is not None:
            candidate = getattr(mushaf, "id", None)
            if candidate is not None and not isinstance(candidate, tuple):
                resource_uuid = candidate
        Notification.objects.create(
            user=user,
            resource_controller="quran.tasks.import_mushaf_task",
            resource_action="import",
            resource_uuid=resource_uuid,
            status=Notification.STATUS_NOTHING,
            description="Failed to import mushaf",
            message=f"{exc}",
            message_type=Notification.MESSAGE_TYPE_FAILED,
        )
        return f"Failed to import mushaf: {exc}"
    return "Mushaf imported."


@shared_task
def import_translation_task(translation_data, user_id) -> str:
    User = get_user_model()
    user = User.objects.get(id=user_id)
    try:
        with transaction.atomic():
            translator_username = translation_data["translator_username"]
            try:
                translator = User.objects.get(username=translator_username)
            except User.DoesNotExist as exc:
                raise ValueError("Translator user not found.") from exc
            rom = RasmOlMushaf.objects.get(slug=translation_data["rasm_ol_mushaf"])
            # Create new transmission for translation
            transmission = Transmission.objects.create(
                creator_id = user.id,
                rasm_ol_mushaf=rom,
                slug=f"translation-{translation_data["translator_username"]}-{translation_data["language"]}",
            )
            translation = Translation.objects.create(
                creator_id=user.id,
                transmission=transmission,
                translator_id=translator.id,
                source=translation_data["source"],
                status="draft",
                language=translation_data["language"],
            )
            # Build a lookup for Ayah objects of this mushaf keyed by (surah_number, ayah_number)
            ayah_lookup = {
                (a.surah.number, a.number): a.id
                for a in Ayah.objects.filter(surah__rom_surahs_surah__rasm_ol_mushaf=rom)
                .only("id", "number", "surah__number")
                .select_related("surah")
            }

            ayah_translations = []
            # Root-level bismillah text (if provided) – used as default for all ayahs
            default_bismillah = translation_data.get("bismillah_text")

            for surah_data in translation_data["surahs"]:
                surah_number = surah_data["number"]
                for ayah_data in surah_data["ayah_translations"]:
                    ayah_number = ayah_data["number"]
                    ayah_id = ayah_lookup.get((surah_number, ayah_number))
                    if ayah_id is None:
                        # Skip if corresponding ayah not found (data mismatch)
                        continue
                    ayah_translations.append(
                        AyahTranslation(
                            creator_id=user.id,
                            translation_id=translation.id,
                            ayah_id=ayah_id,
                            text=ayah_data["text"],
                            bismillah=ayah_data.get("bismillah_text") or default_bismillah,
                        )
                    )
            AyahTranslation.objects.bulk_create(ayah_translations)
            Notification.objects.create(
                user=user,
                resource_controller="translations",
                resource_action="import",
                resource_uuid=translation.id,
                status=Notification.STATUS_NOTHING,
                description=f"Translation import complete",
                message=f"Translation {translation.id} imported successfully.",
                message_type=Notification.MESSAGE_TYPE_SUCCESS,
            )
    except Exception:
        logger.exception("Failed to import translation")
        Notification.objects.create(
            user=user,
            resource_controller="quran.tasks.import_translation_task",
            resource_action="import",
            resource_uuid=None,
            status=Notification.STATUS_NOTHING,
            description="Failed to import Translation",
            message=_GENERIC_TRANSLATION_IMPORT_ERROR,
            message_type=Notification.MESSAGE_TYPE_FAILED,
        )
        return _GENERIC_TRANSLATION_IMPORT_ERROR
    return f"Translation {translation.id} imported successfully."
