"""Export and import coverage for the mushaf book document.

``GET /mushafs/{id}/export/`` is staff-only and downloads the core Quran
book as JSON. ``import_mushaf_task`` restores that document, including
multiple transmissions, provenance chains, ordered surahs, ayahs, and
per-transmission word texts. Older single-transmission import files are
still accepted. Takhtits, translations, and recitations stay out of the
export.

The task is called with ``.run()`` so Celery does not need a broker.
Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import json
import uuid
from datetime import timedelta
from types import SimpleNamespace

from django.test import override_settings
from rest_framework import status

from core.models import File

from quran.models import (
    Ayah,
    AyahTranslation,
    Provenance,
    RasmOlMushaf,
    Recitation,
    RecitationSurah,
    RomAyahs,
    RomSurahs,
    Status,
    Surah,
    SurahName,
    Takhtit,
    Translation,
    Transmission,
    Word,
    WordText,
)
from quran.tasks import import_mushaf_task
from quran.tests.utils import QuranAPITestCase, create_user, unique


BOOK_KEYS = {
    "name",
    "slug",
    "status",
    "is_primary",
    "compiler_name",
    "transmissions",
    "surahs",
}
SURAH_KEYS = {
    "number",
    "order",
    "period",
    "has_bismillah",
    "bismillah_text",
    "search_terms",
    "names",
    "ayahs",
}
NAME_KEYS = {"name", "pronunciation", "translation", "transliteration"}
AYAH_KEYS = {"number", "order", "sajdah", "is_bismillah", "length", "words"}
TRANSMISSION_KEYS = {"slug", "name", "is_primary", "provenances"}
EXCLUDED_KEYS = {
    "takhtits",
    "takhtit",
    "translations",
    "recitations",
    "recitation",
    "translator",
    "ayah_translations",
}


def export_url(mushaf):
    return f"/mushafs/{mushaf.id}/export/"


def collect_keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        found.update(value)
        for item in value.values():
            collect_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            collect_keys(item, found)
    return found


def rewrite_book_slugs(payload, suffix):
    """Copy a book document onto unused mushaf and transmission slugs."""
    book = json.loads(json.dumps(payload))
    book["slug"] = f"{book['slug']}-{suffix}"[:50]
    slug_map = {}
    for transmission in book["transmissions"]:
        old_slug = transmission["slug"]
        new_slug = f"{old_slug}-{suffix}"[:50]
        slug_map[old_slug] = new_slug
        transmission["slug"] = new_slug
    for surah in book["surahs"]:
        for ayah in surah["ayahs"]:
            for word in ayah["words"]:
                word["texts"] = {
                    slug_map[slug]: text for slug, text in word["texts"].items()
                }
    return book


def snapshot_core_book(mushaf):
    """Read the persisted core mushaf in the same order export uses."""
    mushaf = RasmOlMushaf.objects.select_related("compiler").get(pk=mushaf.pk)
    transmissions = []
    for transmission in Transmission.objects.filter(rasm_ol_mushaf=mushaf).order_by(
        "-is_primary", "slug"
    ):
        transmissions.append(
            {
                "slug": transmission.slug,
                "name": transmission.name,
                "is_primary": transmission.is_primary,
                "provenances": snapshot_provenance(transmission.provenances),
            }
        )

    surahs = []
    rom_surahs = RomSurahs.objects.filter(rasm_ol_mushaf=mushaf).select_related(
        "surah"
    ).order_by("order", "surah__number")
    for rom_surah in rom_surahs:
        surah = rom_surah.surah
        names = [
            {
                "name": name.name,
                "pronunciation": name.pronunciation,
                "translation": name.translation,
                "transliteration": name.transliteration,
            }
            for name in SurahName.objects.filter(surah=surah).order_by("id")
        ]
        ayahs = []
        rom_ayahs = RomAyahs.objects.filter(rom_surah=rom_surah).select_related(
            "ayah"
        ).order_by("order", "ayah__number")
        for rom_ayah in rom_ayahs:
            ayah = rom_ayah.ayah
            words = []
            for word in Word.objects.filter(ayah=ayah).order_by("id"):
                texts = {
                    slug: text
                    for slug, text in WordText.objects.filter(word=word)
                    .order_by("id")
                    .values_list("transmission__slug", "text")
                }
                words.append({"texts": texts})
            ayahs.append(
                {
                    "number": ayah.number,
                    "order": rom_ayah.order,
                    "sajdah": ayah.sajdah,
                    "is_bismillah": ayah.is_bismillah,
                    "length": ayah.length,
                    "words": words,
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
                "names": names,
                "ayahs": ayahs,
            }
        )

    return {
        "name": mushaf.name,
        "slug": mushaf.slug,
        "status": mushaf.status,
        "is_primary": mushaf.is_primary,
        "compiler_name": mushaf.compiler.username if mushaf.compiler_id else None,
        "transmissions": transmissions,
        "surahs": surahs,
    }


def snapshot_provenance(provenance):
    if provenance is None:
        return None
    child = provenance.child_provenance
    return {
        "account": provenance.account.username if provenance.account_id else None,
        "role": provenance.role,
        "child_provenance": snapshot_provenance(child),
    }


def legacy_payload(*, slug, transmission_slug, compiler_name):
    return {
        "mushaf": {
            "name": "Legacy Mushaf",
            "slug": slug,
            "compiler_name": compiler_name,
            "published": False,
            "transmission": {
                "slug": transmission_slug,
                "name": "Legacy Transmission",
            },
        },
        "surahs": [
            {
                "number": 1,
                "name": "Al-Fatiha",
                "has_bismillah": True,
                "bismillah_text": "bismillah",
                "period": "makki",
                "ayahs": [
                    {
                        "number": 1,
                        "sajdah": "none",
                        "is_bismillah": True,
                        "words": [{"text": "bismi"}, {"text": "allah"}],
                    },
                    {
                        "number": 2,
                        "sajdah": "none",
                        "is_bismillah": False,
                        "words": [{"text": "alhamdu"}],
                    },
                ],
            }
        ],
    }


@override_settings(ALLOWED_HOSTS=["*"])
class MushafExportPermissionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("export-owner")
        self.reader = create_user("export-reader")
        self.staff = create_user("export-staff", is_staff=True)
        self.mushaf = RasmOlMushaf.objects.create(
            creator=self.owner,
            slug=unique("export-perm")[:50],
            name="Export permission mushaf",
            status=Status.PUBLISHED,
        )

    def test_anonymous_export_is_rejected(self):
        response = self.client.get(export_url(self.mushaf))
        # Knox TokenAuthentication supplies a WWW-Authenticate header, so an
        # unauthenticated caller is HTTP 401 rather than 403.
        self.assert_status(response, status.HTTP_401_UNAUTHORIZED, "anonymous export")

    def test_authenticated_non_staff_export_is_forbidden(self):
        self.auth(self.reader)
        response = self.client.get(export_url(self.mushaf))
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "non-staff export")

    def test_staff_export_returns_json_attachment(self):
        self.auth(self.staff)
        response = self.client.get(export_url(self.mushaf))
        self.assert_status(response, status.HTTP_200_OK, "staff export")
        self.assertTrue(
            response["Content-Type"].startswith("application/json"),
            response["Content-Type"],
        )
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="{self.mushaf.slug}.json"',
        )
        payload = json.loads(response.content)
        self.assertEqual(payload["slug"], self.mushaf.slug)
        self.assertEqual(payload["name"], self.mushaf.name)


@override_settings(ALLOWED_HOSTS=["*"])
class MushafExportPayloadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.staff = create_user("payload-staff", is_staff=True)
        self.compiler = create_user("payload-compiler")
        self.teacher = create_user("payload-teacher")
        self.student = create_user("payload-student")
        self.book = build_export_book(
            creator=self.staff,
            compiler=self.compiler,
            teacher=self.teacher,
            student=self.student,
        )
        self.auth(self.staff)

    def export_payload(self):
        response = self.client.get(export_url(self.book.mushaf))
        self.assert_status(response, status.HTTP_200_OK, "payload export")
        return json.loads(response.content)

    def test_export_includes_core_mushaf_fields(self):
        payload = self.export_payload()
        self.assertEqual(set(payload), BOOK_KEYS)
        self.assertEqual(payload["name"], self.book.mushaf.name)
        self.assertEqual(payload["slug"], self.book.mushaf.slug)
        self.assertEqual(payload["status"], Status.PUBLISHED)
        self.assertTrue(payload["is_primary"])
        self.assertEqual(payload["compiler_name"], self.compiler.username)

    def test_export_includes_transmissions_primary_flag_and_provenance_chains(self):
        payload = self.export_payload()
        self.assertEqual(
            [item["slug"] for item in payload["transmissions"]],
            [self.book.primary.slug, self.book.secondary.slug],
        )
        primary, secondary = payload["transmissions"]
        self.assertEqual(set(primary), TRANSMISSION_KEYS)
        self.assertEqual(set(secondary), TRANSMISSION_KEYS)
        self.assertEqual(primary["name"], self.book.primary.name)
        self.assertTrue(primary["is_primary"])
        self.assertEqual(
            primary["provenances"],
            {
                "account": self.teacher.username,
                "role": "teacher",
                "child_provenance": {
                    "account": self.student.username,
                    "role": "student",
                    "child_provenance": None,
                },
            },
        )
        self.assertEqual(secondary["name"], self.book.secondary.name)
        self.assertFalse(secondary["is_primary"])
        self.assertIsNone(secondary["provenances"])

    def test_export_orders_surahs_with_full_names_and_search_terms(self):
        payload = self.export_payload()
        self.assertEqual(
            [(surah["number"], surah["order"]) for surah in payload["surahs"]],
            [(2, 1), (1, 2)],
        )
        first, second = payload["surahs"]
        self.assertEqual(set(first), SURAH_KEYS)
        self.assertEqual(first["period"], "madani")
        self.assertFalse(first["has_bismillah"])
        self.assertIsNone(first["bismillah_text"])
        self.assertEqual(first["search_terms"], "baqarah cow")
        self.assertEqual(
            first["names"],
            [
                {
                    "name": "Al-Baqarah",
                    "pronunciation": "al-baqara",
                    "translation": "The Cow",
                    "transliteration": "Al-Baqarah",
                },
                {
                    "name": "Al-Baqara",
                    "pronunciation": None,
                    "translation": None,
                    "transliteration": None,
                },
            ],
        )
        self.assertEqual(set(first["names"][0]), NAME_KEYS)
        self.assertEqual(second["search_terms"], "fatiha opening")
        self.assertEqual(
            [name["name"] for name in second["names"]],
            ["Al-Fatiha", "Umm al-Kitab"],
        )

    def test_export_orders_ayahs_and_words_with_per_transmission_texts(self):
        payload = self.export_payload()
        baqarah, fatiha = payload["surahs"]
        self.assertEqual(
            [(ayah["number"], ayah["order"]) for ayah in baqarah["ayahs"]],
            [(2, 1), (1, 2)],
        )
        self.assertEqual(set(baqarah["ayahs"][0]), AYAH_KEYS)
        self.assertEqual(baqarah["ayahs"][0]["sajdah"], "none")
        self.assertFalse(baqarah["ayahs"][0]["is_bismillah"])
        self.assertEqual(
            [word["texts"] for word in baqarah["ayahs"][0]["words"]],
            [
                {
                    self.book.primary.slug: "dhalika-hafs",
                    self.book.secondary.slug: "dhalika-warsh",
                },
                {
                    self.book.primary.slug: "alkitabu-hafs",
                    self.book.secondary.slug: "alkitabu-warsh",
                },
            ],
        )
        self.assertEqual(
            [word["texts"] for word in baqarah["ayahs"][1]["words"]],
            [
                {
                    self.book.primary.slug: "alif-hafs",
                    self.book.secondary.slug: "alif-warsh",
                }
            ],
        )
        self.assertEqual(
            [(ayah["number"], ayah["order"]) for ayah in fatiha["ayahs"]],
            [(1, 1)],
        )
        self.assertTrue(fatiha["ayahs"][0]["is_bismillah"])
        self.assertEqual(
            fatiha["ayahs"][0]["words"][0]["texts"],
            {
                self.book.primary.slug: "bismi-hafs",
                self.book.secondary.slug: "bismi-warsh",
            },
        )

    def test_export_excludes_takhtits_translations_and_recitations(self):
        payload = self.export_payload()
        keys = collect_keys(payload)
        self.assertTrue(EXCLUDED_KEYS.isdisjoint(keys), keys)
        dumped = json.dumps(payload)
        self.assertNotIn("EXCLUDED-TRANSLATION-SOURCE", dumped)
        self.assertNotIn("EXCLUDED-AYAH-TRANSLATION", dumped)
        self.assertNotIn("EXCLUDED-RECITATION-LOCATION", dumped)
        self.assertNotIn(str(self.book.takhtit.id), dumped)
        self.assertNotIn(str(self.book.translation.id), dumped)
        self.assertNotIn(str(self.book.recitation.id), dumped)


@override_settings(ALLOWED_HOSTS=["*"])
class MushafExportImportRoundTripTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.staff = create_user("roundtrip-staff", is_staff=True)
        self.compiler = create_user("roundtrip-compiler")
        self.teacher = create_user("roundtrip-teacher")
        self.student = create_user("roundtrip-student")
        self.book = build_export_book(
            creator=self.staff,
            compiler=self.compiler,
            teacher=self.teacher,
            student=self.student,
        )

    def test_exported_book_round_trips_through_import_mushaf_task(self):
        original = snapshot_core_book(self.book.mushaf)
        self.auth(self.staff)
        response = self.client.get(export_url(self.book.mushaf))
        self.assert_status(response, status.HTTP_200_OK, "round-trip export")
        exported = json.loads(response.content)
        self.assertEqual(exported["transmissions"], original["transmissions"])
        self.assertEqual(exported["surahs"], original["surahs"])

        imported_payload = rewrite_book_slugs(exported, "copy")
        result = import_mushaf_task.run(imported_payload, self.staff.id)
        self.assertEqual(result, "Mushaf imported.")

        imported = RasmOlMushaf.objects.get(slug=imported_payload["slug"])
        restored = snapshot_core_book(imported)
        expected = rewrite_book_slugs(original, "copy")
        self.assertEqual(restored["name"], expected["name"])
        self.assertEqual(restored["slug"], expected["slug"])
        self.assertEqual(restored["status"], expected["status"])
        self.assertEqual(restored["is_primary"], expected["is_primary"])
        self.assertEqual(restored["compiler_name"], expected["compiler_name"])
        self.assertEqual(restored["transmissions"], expected["transmissions"])
        self.assertEqual(restored["surahs"], expected["surahs"])

    def test_legacy_single_transmission_payload_is_still_accepted(self):
        payload = legacy_payload(
            slug=unique("legacy-book")[:50],
            transmission_slug=unique("legacy-tx")[:50],
            compiler_name="legacy-compiler",
        )
        result = import_mushaf_task.run(payload, self.staff.id)
        self.assertEqual(result, "Mushaf imported.")

        mushaf = RasmOlMushaf.objects.get(slug=payload["mushaf"]["slug"])
        self.assertEqual(mushaf.name, "Legacy Mushaf")
        self.assertEqual(mushaf.status, Status.DRAFT)
        self.assertEqual(mushaf.compiler.username, "legacy-compiler")
        transmission = Transmission.objects.get(rasm_ol_mushaf=mushaf)
        self.assertEqual(transmission.slug, payload["mushaf"]["transmission"]["slug"])
        self.assertEqual(transmission.name, "Legacy Transmission")
        self.assertTrue(transmission.is_primary)

        surah = Surah.objects.get(
            rom_surahs_surah__rasm_ol_mushaf=mushaf, number=1
        )
        self.assertEqual(
            list(SurahName.objects.filter(surah=surah).values_list("name", flat=True)),
            ["Al-Fatiha"],
        )
        ayahs = list(Ayah.objects.filter(surah=surah).order_by("number"))
        self.assertEqual([ayah.number for ayah in ayahs], [1, 2])
        self.assertEqual(
            [
                list(
                    WordText.objects.filter(word__ayah=ayah)
                    .order_by("word_id")
                    .values_list("text", flat=True)
                )
                for ayah in ayahs
            ],
            [["bismi", "allah"], ["alhamdu"]],
        )


def build_export_book(*, creator, compiler, teacher, student):
    """A two-surah mushaf with two transmissions and excluded related rows."""
    mushaf = RasmOlMushaf.objects.create(
        creator=creator,
        compiler=compiler,
        slug=unique("book")[:50],
        name="Round-trip mushaf",
        status=Status.PUBLISHED,
        is_primary=True,
    )
    child = Provenance.objects.create(
        creator=creator, account=student, role="student"
    )
    provenance = Provenance.objects.create(
        creator=creator,
        account=teacher,
        role="teacher",
        child_provenance=child,
    )
    # Create the non-primary slug first so export order is not insertion order.
    secondary = Transmission.objects.create(
        creator=creator,
        rasm_ol_mushaf=mushaf,
        slug="aaa-" + unique("warsh")[:40],
        name="Warsh an Nafi",
        is_primary=False,
    )
    primary = Transmission.objects.create(
        creator=creator,
        rasm_ol_mushaf=mushaf,
        slug="zzz-" + unique("hafs")[:40],
        name="Hafs an Asim",
        provenances=provenance,
        is_primary=True,
    )

    baqarah = Surah.objects.create(
        creator=creator,
        number=2,
        period="madani",
        has_bismillah=False,
        bismillah_text=None,
        search_terms="baqarah cow",
    )
    fatiha = Surah.objects.create(
        creator=creator,
        number=1,
        period="makki",
        has_bismillah=True,
        bismillah_text="bismillah",
        search_terms="fatiha opening",
    )
    SurahName.objects.create(
        surah=baqarah,
        name="Al-Baqarah",
        pronunciation="al-baqara",
        translation="The Cow",
        transliteration="Al-Baqarah",
    )
    SurahName.objects.create(surah=baqarah, name="Al-Baqara")
    SurahName.objects.create(
        surah=fatiha,
        name="Al-Fatiha",
        pronunciation="al-fatiha",
        translation="The Opening",
        transliteration="Al-Fatihah",
    )
    SurahName.objects.create(
        surah=fatiha,
        name="Umm al-Kitab",
        pronunciation="umm-al-kitab",
        translation="Mother of the Book",
        transliteration="Umm al-Kitab",
    )

    rom_baqarah = RomSurahs.objects.create(
        creator=creator, rasm_ol_mushaf=mushaf, surah=baqarah, order=1
    )
    rom_fatiha = RomSurahs.objects.create(
        creator=creator, rasm_ol_mushaf=mushaf, surah=fatiha, order=2
    )

    baqarah_ayah_two = Ayah.objects.create(
        creator=creator,
        surah=baqarah,
        number=2,
        sajdah="none",
        is_bismillah=False,
    )
    baqarah_ayah_one = Ayah.objects.create(
        creator=creator,
        surah=baqarah,
        number=1,
        sajdah="mustahab",
        is_bismillah=False,
    )
    fatiha_ayah = Ayah.objects.create(
        creator=creator,
        surah=fatiha,
        number=1,
        sajdah="none",
        is_bismillah=True,
    )
    RomAyahs.objects.create(
        creator=creator, rom_surah=rom_baqarah, ayah=baqarah_ayah_two, order=1
    )
    RomAyahs.objects.create(
        creator=creator, rom_surah=rom_baqarah, ayah=baqarah_ayah_one, order=2
    )
    RomAyahs.objects.create(
        creator=creator, rom_surah=rom_fatiha, ayah=fatiha_ayah, order=1
    )

    add_word(
        creator,
        baqarah_ayah_two,
        {primary: "dhalika-hafs", secondary: "dhalika-warsh"},
    )
    add_word(
        creator,
        baqarah_ayah_two,
        {primary: "alkitabu-hafs", secondary: "alkitabu-warsh"},
    )
    add_word(
        creator,
        baqarah_ayah_one,
        {primary: "alif-hafs", secondary: "alif-warsh"},
    )
    word = add_word(
        creator,
        fatiha_ayah,
        {primary: "bismi-hafs", secondary: "bismi-warsh"},
    )
    # Word.save() recalculates length before WordText rows exist, so refresh
    # each ayah after the per-transmission texts are stored.
    for ayah in (baqarah_ayah_two, baqarah_ayah_one, fatiha_ayah):
        ayah.save(update_fields=["length"])

    takhtit = Takhtit.objects.create(
        creator=creator, rasm_ol_mushaf=mushaf, account=creator
    )
    translation = Translation.objects.create(
        creator=creator,
        transmission=primary,
        translator=creator,
        language="en",
        status=Status.PUBLISHED,
        source="EXCLUDED-TRANSLATION-SOURCE",
    )
    AyahTranslation.objects.create(
        creator=creator,
        translation=translation,
        ayah=fatiha_ayah,
        text="EXCLUDED-AYAH-TRANSLATION",
    )
    recitation = Recitation.objects.create(
        creator=creator,
        transmission=primary,
        reciter_account=creator,
        recitation_type="murattal",
        recitation_location="EXCLUDED-RECITATION-LOCATION",
        status=Status.PUBLISHED,
    )
    audio = File.objects.create(
        format="mp3",
        size=128,
        s3_uuid=uuid.uuid4(),
        upload_name="excluded.mp3",
        uploader=creator,
    )
    RecitationSurah.objects.create(
        recitation=recitation,
        surah=fatiha,
        file=audio,
        duration=timedelta(seconds=12),
    )

    return SimpleNamespace(
        mushaf=mushaf,
        primary=primary,
        secondary=secondary,
        takhtit=takhtit,
        translation=translation,
        recitation=recitation,
        word=word,
    )


def add_word(creator, ayah, texts_by_transmission):
    word = Word.objects.create(creator=creator, ayah=ayah)
    for transmission, text in texts_by_transmission.items():
        WordText.objects.create(
            creator=creator,
            word=word,
            transmission=transmission,
            text=text,
        )
    return word
