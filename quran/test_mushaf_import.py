"""Import tests for import_mushaf_task.

The task is called with .run() so Celery does not need a broker.
"""

import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Notification
from quran.models import (
    Ayah,
    RasmOlMushaf,
    RomAyahs,
    RomSurahs,
    Surah,
    SurahName,
    Transmission,
    Word,
    WordText,
)
from quran.tasks import import_mushaf_task

User = get_user_model()


def mushaf_payload(
    *,
    slug="sample-mushaf",
    transmission_slug="sample-transmission",
    compiler_name="sample-compiler",
    ayahs=None,
):
    if ayahs is None:
        ayahs = [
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
        ]
    return {
        "mushaf": {
            "name": "Sample Mushaf",
            "slug": slug,
            "compiler_name": compiler_name,
            "published": False,
            "transmission": {
                "slug": transmission_slug,
                "name": "Sample Transmission",
            },
        },
        "surahs": [
            {
                "number": 1,
                "name": "Al-Fatiha",
                "has_bismillah": True,
                "bismillah_text": "bismillah",
                "period": "makki",
                "ayahs": ayahs,
            }
        ],
    }


class ImportMushafTaskTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="importer",
            email="importer@example.com",
            password="importer-password",
            display_name="Importer",
        )

    def import_data(self, payload):
        return import_mushaf_task.run(payload, self.user.id)

    def failure_notification(self):
        return Notification.objects.get(
            user=self.user,
            message_type=Notification.MESSAGE_TYPE_FAILED,
        )

    def assert_uuid_scalar(self, value):
        self.assertNotIsInstance(value, tuple)
        self.assertTrue(isinstance(value, (uuid.UUID, str)))

    def test_two_ayah_sample_imports_and_records_success(self):
        result = self.import_data(mushaf_payload())

        self.assertEqual(result, "Mushaf imported.")
        mushaf = RasmOlMushaf.objects.get(slug="sample-mushaf")
        self.assertEqual(mushaf.name, "Sample Mushaf")
        self.assertEqual(mushaf.status, "draft")
        self.assertEqual(mushaf.creator_id, self.user.id)
        self.assertEqual(mushaf.compiler.username, "sample-compiler")

        transmission = Transmission.objects.get(rasm_ol_mushaf=mushaf)
        self.assertEqual(transmission.slug, "sample-transmission")
        self.assertEqual(transmission.name, "Sample Transmission")

        surah = Surah.objects.get(creator=self.user, number=1)
        self.assertEqual(surah.period, "makki")
        self.assertTrue(surah.has_bismillah)
        self.assertEqual(
            list(SurahName.objects.filter(surah=surah).values_list("name", flat=True)),
            ["Al-Fatiha"],
        )

        ayahs = list(Ayah.objects.filter(surah=surah).order_by("number"))
        self.assertEqual([ayah.number for ayah in ayahs], [1, 2])
        self.assertEqual(ayahs[0].length, len("bismi allah"))
        self.assertEqual(ayahs[1].length, len("alhamdu"))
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
        self.assertEqual(Word.objects.filter(ayah__surah=surah).count(), 3)
        self.assertEqual(
            set(
                WordText.objects.filter(word__ayah__surah=surah).values_list(
                    "transmission_id", flat=True
                )
            ),
            {transmission.id},
        )

        rom_surah = RomSurahs.objects.get(rasm_ol_mushaf=mushaf)
        self.assertEqual(rom_surah.surah_id, surah.id)
        self.assertEqual(rom_surah.order, 1)
        rom_ayahs = list(RomAyahs.objects.filter(rom_surah=rom_surah).order_by("order"))
        self.assertEqual([link.order for link in rom_ayahs], [1, 2])
        self.assertEqual(
            [link.ayah_id for link in rom_ayahs],
            [ayah.id for ayah in ayahs],
        )

        note = Notification.objects.get(user=self.user)
        self.assertEqual(note.resource_controller, "mushafs")
        self.assertEqual(note.resource_action, "import")
        self.assertEqual(note.resource_uuid, mushaf.id)
        self.assertEqual(note.message_type, Notification.MESSAGE_TYPE_SUCCESS)
        self.assertEqual(note.status, Notification.STATUS_NOTHING)
        self.assertEqual(note.description, "Mushaf import complete")
        self.assertIn(mushaf.name, note.message)
        self.assertNotIsInstance(note.resource_uuid, tuple)

    def test_ayah_without_words_key_imports_with_no_words(self):
        payload = mushaf_payload(
            slug="no-words-mushaf",
            transmission_slug="no-words-transmission",
            compiler_name="no-words-compiler",
            ayahs=[
                {
                    "number": 1,
                    "sajdah": "none",
                    "is_bismillah": False,
                }
            ],
        )
        self.import_data(payload)

        surah = Surah.objects.get(creator=self.user, number=1)
        ayah = Ayah.objects.get(surah=surah)
        self.assertEqual(ayah.length, 0)
        self.assertFalse(Word.objects.filter(ayah=ayah).exists())
        self.assertFalse(WordText.objects.filter(word__ayah=ayah).exists())
        self.assertEqual(
            Notification.objects.get(user=self.user).message_type,
            Notification.MESSAGE_TYPE_SUCCESS,
        )

    def test_missing_mushaf_records_failure_and_does_not_raise(self):
        raised = None
        try:
            self.import_data({})
        except Exception as exc:
            raised = exc

        note = self.failure_notification()
        self.assertEqual(note.resource_controller, "quran.tasks.import_mushaf_task")
        self.assertEqual(note.resource_action, "import")
        self.assertEqual(note.description, "Failed to import mushaf")
        self.assertEqual(note.status, Notification.STATUS_NOTHING)
        self.assertIsNone(note.resource_uuid)
        self.assertNotIsInstance(note.resource_uuid, tuple)
        self.assertIsNone(
            raised,
            f"expected no exception, got {type(raised).__name__}: {raised}",
        )

    def test_duplicate_mushaf_slug_rolls_back_and_resource_uuid_is_null(self):
        RasmOlMushaf.objects.create(
            creator=self.user,
            name="Already there",
            slug="duplicate-slug",
            status="draft",
        )
        before_users = User.objects.count()
        before_mushafs = RasmOlMushaf.objects.count()

        with self.assertRaises(Exception):
            self.import_data(
                mushaf_payload(
                    slug="duplicate-slug",
                    transmission_slug="fresh-transmission",
                    compiler_name="rolled-back-compiler",
                )
            )

        self.assertFalse(User.objects.filter(username="rolled-back-compiler").exists())
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(RasmOlMushaf.objects.count(), before_mushafs)
        self.assertFalse(
            Transmission.objects.filter(slug="fresh-transmission").exists()
        )
        note = self.failure_notification()
        self.assertIsNone(note.resource_uuid)
        self.assertNotIsInstance(note.resource_uuid, tuple)

    def test_duplicate_transmission_slug_rolls_back_mushaf_and_compiler(self):
        existing = RasmOlMushaf.objects.create(
            creator=self.user,
            name="Other mushaf",
            slug="other-mushaf",
            status="draft",
        )
        Transmission.objects.create(
            creator=self.user,
            rasm_ol_mushaf=existing,
            slug="taken-transmission",
            name="Taken",
        )
        before_users = User.objects.count()

        with self.assertRaises(Exception):
            self.import_data(
                mushaf_payload(
                    slug="new-mushaf",
                    transmission_slug="taken-transmission",
                    compiler_name="rolled-back-compiler",
                )
            )

        self.assertFalse(RasmOlMushaf.objects.filter(slug="new-mushaf").exists())
        self.assertFalse(User.objects.filter(username="rolled-back-compiler").exists())
        self.assertEqual(User.objects.count(), before_users)
        self.assertEqual(
            Transmission.objects.filter(slug="taken-transmission").count(),
            1,
        )
        note = self.failure_notification()
        self.assert_uuid_scalar(note.resource_uuid)
        self.assertFalse(RasmOlMushaf.objects.filter(pk=note.resource_uuid).exists())

    def test_word_text_failure_rolls_back_ayahs_already_inserted(self):
        before_ayahs = Ayah.objects.count()
        with self.assertRaises(Exception):
            self.import_data(
                mushaf_payload(
                    slug="partial-words",
                    transmission_slug="partial-words-transmission",
                    compiler_name="partial-compiler",
                    ayahs=[
                        {
                            "number": 1,
                            "sajdah": "none",
                            "is_bismillah": False,
                            "words": [{"text": "kept"}],
                        },
                        {
                            "number": 2,
                            "sajdah": "none",
                            "is_bismillah": False,
                            "words": [{}],
                        },
                    ],
                )
            )

        self.assertEqual(Ayah.objects.count(), before_ayahs)
        self.assertFalse(RasmOlMushaf.objects.filter(slug="partial-words").exists())
        self.assertFalse(User.objects.filter(username="partial-compiler").exists())
        self.assertFalse(Word.objects.filter(creator=self.user).exists())
        note = self.failure_notification()
        self.assert_uuid_scalar(note.resource_uuid)
        self.assertFalse(RasmOlMushaf.objects.filter(pk=note.resource_uuid).exists())
