"""Serialize and restore a mushaf as a complete Quran-book JSON document.

Export and import share this structure so a downloaded file can be uploaded
again through ``POST /mushafs/import/``. Takhtits, translations, and
recitations are omitted.
"""

from __future__ import annotations

from collections import defaultdict
from uuid import uuid7

from django.contrib.auth import get_user_model

from quran.models import (
    Ayah,
    Provenance,
    RasmOlMushaf,
    RomAyahs,
    RomSurahs,
    Status,
    Surah,
    SurahName,
    Transmission,
    Word,
    WordText,
)

User = get_user_model()

_BULK_BATCH = 1000
_VALID_STATUSES = {choice.value for choice in Status}


def export_mushaf_book(mushaf: RasmOlMushaf) -> dict:
    """Return the full core mushaf as an ordered Quran-book document.

    Queries stay constant with respect to surah, ayah, and word counts:
    mushaf, transmissions, provenance chain nodes, rom-surahs, surah names,
    rom-ayahs, words, and word texts.
    """
    mushaf = RasmOlMushaf.objects.select_related("compiler").get(pk=mushaf.pk)

    transmissions = list(
        Transmission.objects.filter(rasm_ol_mushaf=mushaf)
        .select_related("provenances")
        .order_by("-is_primary", "slug")
    )
    provenance_by_id = _load_provenance_chain(
        [
            transmission.provenances_id
            for transmission in transmissions
            if transmission.provenances_id
        ]
    )

    rom_surahs = list(
        RomSurahs.objects.filter(rasm_ol_mushaf=mushaf)
        .select_related("surah")
        .order_by("order", "surah__number")
    )
    surah_ids = [rom_surah.surah_id for rom_surah in rom_surahs]

    names_by_surah: dict = defaultdict(list)
    for name in SurahName.objects.filter(surah_id__in=surah_ids).order_by("id"):
        names_by_surah[name.surah_id].append(
            {
                "name": name.name,
                "pronunciation": name.pronunciation,
                "translation": name.translation,
                "transliteration": name.transliteration,
            }
        )

    rom_ayahs = list(
        RomAyahs.objects.filter(rom_surah__rasm_ol_mushaf=mushaf)
        .select_related("ayah")
        .order_by("rom_surah__order", "order", "ayah__number")
    )
    ayahs_by_rom_surah: dict = defaultdict(list)
    ayah_ids = []
    for rom_ayah in rom_ayahs:
        ayahs_by_rom_surah[rom_ayah.rom_surah_id].append(rom_ayah)
        ayah_ids.append(rom_ayah.ayah_id)

    words_by_ayah: dict = defaultdict(list)
    word_ids = []
    for word in Word.objects.filter(ayah_id__in=ayah_ids).order_by("ayah_id", "id"):
        words_by_ayah[word.ayah_id].append(word)
        word_ids.append(word.id)

    texts_by_word: dict = defaultdict(dict)
    for word_id, transmission_slug, text in (
        WordText.objects.filter(word_id__in=word_ids)
        .order_by("id")
        .values_list("word_id", "transmission__slug", "text")
    ):
        texts_by_word[word_id][transmission_slug] = text

    surahs = []
    for rom_surah in rom_surahs:
        surah = rom_surah.surah
        ayahs = []
        for rom_ayah in ayahs_by_rom_surah.get(rom_surah.id, []):
            ayah = rom_ayah.ayah
            ayahs.append(
                {
                    "number": ayah.number,
                    "order": rom_ayah.order,
                    "sajdah": ayah.sajdah,
                    "is_bismillah": ayah.is_bismillah,
                    "length": ayah.length,
                    "words": [
                        {"texts": dict(texts_by_word.get(word.id, {}))}
                        for word in words_by_ayah.get(ayah.id, [])
                    ],
                }
            )
        surahs.append(
            {
                "number": surah.number,
                "order": rom_surah.order,
                "period": surah.period,
                "has_bismillah": surah.has_bismillah,
                "bismillah_text": surah.bismillah_text,
                "search_terms": surah.search_terms,
                "names": names_by_surah.get(surah.id, []),
                "ayahs": ayahs,
            }
        )

    return {
        "name": mushaf.name,
        "slug": mushaf.slug,
        "status": mushaf.status,
        "is_primary": mushaf.is_primary,
        "compiler_name": mushaf.compiler.username if mushaf.compiler_id else None,
        "transmissions": [
            {
                "slug": transmission.slug,
                "name": transmission.name,
                "is_primary": transmission.is_primary,
                "provenances": _serialize_provenance(
                    provenance_by_id.get(transmission.provenances_id),
                    provenance_by_id,
                ),
            }
            for transmission in transmissions
        ],
        "surahs": surahs,
    }


def import_mushaf_book(quran_data: dict, user, created=None) -> RasmOlMushaf:
    """Create a mushaf and its core Quran content from a book document.

    Must be called inside ``transaction.atomic()``. The mushaf row is created
    first so a later failure still leaves the caller with the new id.
    ``created``, if given, is a dict that receives ``created["mushaf"]`` as
    soon as that row exists.
    """
    metadata = _extract_mushaf_metadata(quran_data)
    compiler = _user_by_username(metadata.get("compiler_name"))
    status = metadata.get("status") or Status.DRAFT
    if status not in _VALID_STATUSES:
        raise ValueError(f"Invalid mushaf status: {status}")

    mushaf = RasmOlMushaf.objects.create(
        creator_id=user.id,
        name=metadata["name"],
        slug=metadata["slug"],
        compiler=compiler,
        status=status,
        is_primary=bool(metadata.get("is_primary")),
    )
    if created is not None:
        created["mushaf"] = mushaf

    book = normalize_mushaf_payload(quran_data)

    transmissions_by_slug = _create_transmissions(
        mushaf, user, book.get("transmissions") or []
    )
    primary_slug, fallback_slug = _length_transmission_slugs(
        book.get("transmissions") or [], transmissions_by_slug
    )

    surah_payloads = list(book.get("surahs") or [])
    surah_objs = []
    for surah_data in surah_payloads:
        surah_objs.append(
            Surah(
                id=uuid7(),
                creator_id=user.id,
                number=surah_data["number"],
                has_bismillah=surah_data.get("has_bismillah", True),
                bismillah_text=surah_data.get("bismillah_text"),
                period=surah_data.get("period"),
                search_terms=surah_data.get("search_terms"),
            )
        )
    if surah_objs:
        Surah.objects.bulk_create(surah_objs, batch_size=_BULK_BATCH)

    surah_name_objs = []
    for surah_data, surah in zip(surah_payloads, surah_objs):
        for name_data in surah_data.get("names") or []:
            name_value = (name_data.get("name") or "")[:50]
            if not name_value:
                continue
            surah_name_objs.append(
                SurahName(
                    surah=surah,
                    name=name_value,
                    pronunciation=name_data.get("pronunciation"),
                    translation=name_data.get("translation"),
                    transliteration=name_data.get("transliteration"),
                )
            )
    if surah_name_objs:
        SurahName.objects.bulk_create(surah_name_objs, batch_size=_BULK_BATCH)

    ayah_objs = []
    ayah_payloads = []
    for surah_data, surah in zip(surah_payloads, surah_objs):
        for ayah_index, ayah_data in enumerate(surah_data.get("ayahs") or [], start=1):
            words = ayah_data.get("words") or []
            ayah_objs.append(
                Ayah(
                    id=uuid7(),
                    creator_id=user.id,
                    surah=surah,
                    number=ayah_data["number"],
                    sajdah=ayah_data.get("sajdah") or "none",
                    is_bismillah=bool(ayah_data.get("is_bismillah")),
                    length=_ayah_length(words, primary_slug, fallback_slug),
                )
            )
            ayah_payloads.append((surah_data, ayah_data, ayah_index))
    if ayah_objs:
        Ayah.objects.bulk_create(ayah_objs, batch_size=_BULK_BATCH)

    word_objs = []
    word_text_objs = []
    for ayah_obj, (_surah_data, ayah_data, _ayah_index) in zip(
        ayah_objs, ayah_payloads
    ):
        for word_data in ayah_data.get("words") or []:
            word = Word(id=uuid7(), ayah=ayah_obj, creator_id=user.id)
            word_objs.append(word)
            for slug, text in _word_texts(word_data).items():
                transmission = transmissions_by_slug.get(slug)
                if transmission is None:
                    raise ValueError(
                        f"Word text references unknown transmission slug: {slug}"
                    )
                if text is None:
                    raise ValueError("Word text is missing.")
                word_text_objs.append(
                    WordText(
                        text=text,
                        word_id=word.id,
                        creator_id=user.id,
                        transmission=transmission,
                    )
                )
    if word_objs:
        Word.objects.bulk_create(word_objs, batch_size=_BULK_BATCH)
    if word_text_objs:
        WordText.objects.bulk_create(word_text_objs, batch_size=_BULK_BATCH)

    rom_surah_objs = []
    for surah_data, surah in zip(surah_payloads, surah_objs):
        rom_surah_objs.append(
            RomSurahs(
                id=uuid7(),
                creator_id=user.id,
                rasm_ol_mushaf=mushaf,
                surah=surah,
                order=surah_data.get("order", surah_data["number"]),
            )
        )
    if rom_surah_objs:
        RomSurahs.objects.bulk_create(rom_surah_objs, batch_size=_BULK_BATCH)

    rom_ayah_objs = []
    ayah_cursor = 0
    for rom_surah, surah_data in zip(rom_surah_objs, surah_payloads):
        ayah_count = len(surah_data.get("ayahs") or [])
        surah_ayahs = ayah_objs[ayah_cursor : ayah_cursor + ayah_count]
        ayah_cursor += ayah_count
        for ayah_obj, ayah_data, ayah_index in zip(
            surah_ayahs,
            surah_data.get("ayahs") or [],
            range(1, ayah_count + 1),
        ):
            rom_ayah_objs.append(
                RomAyahs(
                    id=uuid7(),
                    creator_id=user.id,
                    rom_surah=rom_surah,
                    ayah=ayah_obj,
                    order=ayah_data.get("order", ayah_index),
                )
            )
    if rom_ayah_objs:
        RomAyahs.objects.bulk_create(rom_ayah_objs, batch_size=_BULK_BATCH)

    return mushaf


def _extract_mushaf_metadata(quran_data: dict) -> dict:
    if not isinstance(quran_data, dict):
        raise ValueError("Mushaf import payload must be a JSON object.")
    if _is_book_payload(quran_data):
        mushaf = quran_data.get("mushaf")
        source = mushaf if isinstance(mushaf, dict) and "name" in mushaf else quran_data
        return {
            "name": source["name"],
            "slug": source["slug"],
            "status": source.get("status") or Status.DRAFT,
            "is_primary": bool(source.get("is_primary")),
            "compiler_name": source.get("compiler_name"),
        }
    mushaf_data = quran_data["mushaf"]
    return {
        "name": mushaf_data["name"],
        "slug": mushaf_data["slug"],
        "status": "published" if mushaf_data.get("published") is True else "draft",
        "is_primary": False,
        "compiler_name": mushaf_data.get("compiler_name"),
    }


def normalize_mushaf_payload(quran_data: dict) -> dict:
    """Accept the book document, including a nested ``mushaf`` object.

    Older import files used a single ``transmission``, a ``published`` flag,
    a surah ``name``, and words shaped as ``{"text": "..."}``. Those files
    are rewritten into the book document so existing uploads still import.
    """
    if not isinstance(quran_data, dict):
        raise ValueError("Mushaf import payload must be a JSON object.")

    if _is_book_payload(quran_data):
        return _canonical_book_payload(quran_data)
    return _legacy_payload_to_book(quran_data)


def _is_book_payload(quran_data: dict) -> bool:
    if "transmissions" in quran_data:
        return True
    mushaf = quran_data.get("mushaf")
    if isinstance(mushaf, dict) and ("transmissions" in mushaf or "status" in mushaf):
        return True
    if "status" in quran_data and "surahs" in quran_data:
        return True
    return False


def _canonical_book_payload(quran_data: dict) -> dict:
    mushaf = quran_data.get("mushaf")
    if isinstance(mushaf, dict) and "name" in mushaf:
        book = {
            "name": mushaf["name"],
            "slug": mushaf["slug"],
            "status": mushaf.get("status") or Status.DRAFT,
            "is_primary": bool(mushaf.get("is_primary")),
            "compiler_name": mushaf.get("compiler_name"),
            "transmissions": list(
                mushaf.get("transmissions") or quran_data.get("transmissions") or []
            ),
            "surahs": list(quran_data.get("surahs") or mushaf.get("surahs") or []),
        }
    else:
        book = {
            "name": quran_data["name"],
            "slug": quran_data["slug"],
            "status": quran_data.get("status") or Status.DRAFT,
            "is_primary": bool(quran_data.get("is_primary")),
            "compiler_name": quran_data.get("compiler_name"),
            "transmissions": list(quran_data.get("transmissions") or []),
            "surahs": list(quran_data.get("surahs") or []),
        }
    book["surahs"] = [_canonical_surah(surah) for surah in book["surahs"]]
    return book


def _canonical_surah(surah_data: dict) -> dict:
    names = surah_data.get("names")
    if names is None and surah_data.get("name"):
        names = [{"name": surah_data["name"]}]
    ayahs = []
    for ayah_index, ayah_data in enumerate(surah_data.get("ayahs") or [], start=1):
        ayahs.append(
            {
                "number": ayah_data["number"],
                "order": ayah_data.get("order", ayah_index),
                "sajdah": ayah_data.get("sajdah") or "none",
                "is_bismillah": bool(ayah_data.get("is_bismillah")),
                "length": ayah_data.get("length"),
                "words": [
                    {"texts": _word_texts(word_data)}
                    for word_data in (ayah_data.get("words") or [])
                ],
            }
        )
    return {
        "number": surah_data["number"],
        "order": surah_data.get("order", surah_data["number"]),
        "period": surah_data.get("period"),
        "has_bismillah": surah_data.get("has_bismillah", True),
        "bismillah_text": surah_data.get("bismillah_text"),
        "search_terms": surah_data.get("search_terms"),
        "names": list(names or []),
        "ayahs": ayahs,
    }


def _legacy_payload_to_book(quran_data: dict) -> dict:
    mushaf_data = quran_data["mushaf"]
    transmission = mushaf_data["transmission"]
    transmission_slug = transmission["slug"]
    published = "published" if mushaf_data.get("published") is True else "draft"

    surahs = []
    ayah_order = 0
    for surah_data in quran_data["surahs"]:
        ayahs = []
        for ayah_data in surah_data["ayahs"]:
            ayah_order += 1
            words = []
            for word in ayah_data.get("words") or []:
                words.append({"texts": {transmission_slug: word["text"]}})
            ayahs.append(
                {
                    "number": ayah_data["number"],
                    "order": ayah_order,
                    "sajdah": ayah_data.get("sajdah") or "none",
                    "is_bismillah": bool(ayah_data.get("is_bismillah")),
                    "words": words,
                }
            )
        names = []
        if surah_data.get("name"):
            names.append({"name": surah_data["name"]})
        surahs.append(
            {
                "number": surah_data["number"],
                "order": surah_data["number"],
                "period": surah_data.get("period"),
                "has_bismillah": surah_data.get("has_bismillah", True),
                "bismillah_text": surah_data.get("bismillah_text"),
                "search_terms": surah_data.get("search_terms"),
                "names": names,
                "ayahs": ayahs,
            }
        )

    return {
        "name": mushaf_data["name"],
        "slug": mushaf_data["slug"],
        "status": published,
        "is_primary": False,
        "compiler_name": mushaf_data.get("compiler_name"),
        "transmissions": [
            {
                "slug": transmission_slug,
                "name": transmission["name"],
                "is_primary": True,
                "provenances": None,
            }
        ],
        "surahs": surahs,
    }


def _load_provenance_chain(root_ids) -> dict:
    provenance_by_id = {}
    pending = {root_id for root_id in root_ids if root_id}
    while pending:
        rows = list(Provenance.objects.filter(id__in=pending).select_related("account"))
        pending = set()
        for row in rows:
            provenance_by_id[row.id] = row
            child_id = row.child_provenance_id
            if child_id and child_id not in provenance_by_id:
                pending.add(child_id)
    return provenance_by_id


def _serialize_provenance(provenance, provenance_by_id, seen=None):
    if provenance is None:
        return None
    seen = seen if seen is not None else set()
    if provenance.id in seen:
        return None
    seen.add(provenance.id)
    child = None
    if provenance.child_provenance_id:
        child = provenance_by_id.get(provenance.child_provenance_id)
    account = provenance.account.username if provenance.account_id else None
    return {
        "account": account,
        "role": provenance.role,
        "child_provenance": _serialize_provenance(child, provenance_by_id, seen),
    }


def _create_provenance_chain(provenance_data, user):
    if not provenance_data:
        return None
    child = _create_provenance_chain(provenance_data.get("child_provenance"), user)
    account = _user_by_username(provenance_data.get("account"))
    if account is None:
        raise ValueError("Provenance account username is required.")
    return Provenance.objects.create(
        creator_id=user.id,
        account=account,
        role=provenance_data["role"],
        child_provenance=child,
    )


def _create_transmissions(mushaf, user, transmissions_data) -> dict:
    # Create non-primary rows first so Transmission.save() can promote the
    # first row, then let an explicit primary demote siblings without
    # violating unique_primary_transmission_per_mushaf.
    ordered = sorted(
        enumerate(transmissions_data),
        key=lambda item: (bool(item[1].get("is_primary")), item[0]),
    )
    transmissions_by_slug = {}
    for _index, transmission_data in ordered:
        provenances = _create_provenance_chain(
            transmission_data.get("provenances"), user
        )
        transmission = Transmission.objects.create(
            creator_id=user.id,
            rasm_ol_mushaf=mushaf,
            slug=transmission_data["slug"],
            name=transmission_data["name"],
            provenances=provenances,
            is_primary=bool(transmission_data.get("is_primary")),
        )
        transmissions_by_slug[transmission.slug] = transmission
    return transmissions_by_slug


def _length_transmission_slugs(transmissions_data, transmissions_by_slug):
    primary_slug = None
    fallback_slug = None
    for transmission_data in transmissions_data:
        slug = transmission_data.get("slug")
        if slug not in transmissions_by_slug:
            continue
        if fallback_slug is None:
            fallback_slug = slug
        if transmission_data.get("is_primary"):
            primary_slug = slug
            break
    if primary_slug is None:
        for transmission in transmissions_by_slug.values():
            if transmission.is_primary:
                primary_slug = transmission.slug
                break
    if fallback_slug is None and transmissions_by_slug:
        fallback_slug = next(iter(transmissions_by_slug))
    return primary_slug, fallback_slug


def _ayah_length(words, primary_slug, fallback_slug) -> int:
    parts = []
    for word in words:
        texts = _word_texts(word)
        text = None
        if primary_slug:
            text = texts.get(primary_slug)
        if not text and fallback_slug:
            text = texts.get(fallback_slug)
        if not text and texts:
            text = next((value for value in texts.values() if value), None)
        if text:
            parts.append(text)
    if not parts:
        return 0
    return len(" ".join(parts))


def _word_texts(word_data) -> dict:
    if not isinstance(word_data, dict):
        raise ValueError("Each word must be an object.")
    texts = word_data.get("texts")
    if isinstance(texts, dict):
        return texts
    if isinstance(texts, list):
        keyed = {}
        for item in texts:
            slug = item.get("transmission") or item.get("slug")
            if not slug:
                raise ValueError("Word text is missing a transmission slug.")
            keyed[slug] = item.get("text")
        return keyed
    if "text" in word_data:
        slug = word_data.get("transmission") or word_data.get("slug")
        if slug:
            return {slug: word_data["text"]}
        return {"": word_data["text"]}
    return {}


def _user_by_username(username):
    if not username:
        return None
    user, _created = User.objects.get_or_create(username=username)
    return user
