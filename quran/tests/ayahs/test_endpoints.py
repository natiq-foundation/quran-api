"""HTTP coverage for ayah reads, writes, filters, and the random action.

Write permissions and created-ayah length live in ``quran.tests.permissions``.
Visibility of list, retrieve, and random lives in ``quran.tests.visibility.test_visibility``.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid

from django.test import override_settings
from rest_framework import status

from quran.models import Ayah, AyahBreaker, Word, WordBreaker, WordText
from quran.tests.utils import create_user
from quran.tests.utils import (
    QuranAPITestCase,
    editor,
    make_mushaf,
    make_surah,
    manuscript,
)


def add_word(creator, ayah, transmission, text):
    word = Word.objects.create(creator=creator, ayah=ayah)
    WordText.objects.create(
        creator=creator,
        word=word,
        transmission=transmission,
        text=text,
    )
    ayah.save()
    ayah.refresh_from_db()
    return word


@override_settings(ALLOWED_HOSTS=["*"])
class AyahReadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("ayah-reader")
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.first = add_word(self.owner, self.world.ayahs[0], self.world.transmission, "Bismillah")
        self.second = add_word(self.owner, self.world.ayahs[1], self.world.transmission, "Rahman")
        WordBreaker.objects.create(creator=self.owner, word=self.second, type="line")

    def test_filters_search_and_pagination(self):
        by_surah = self.client.get("/ayahs/", {"surah_id": str(self.world.surah.id), "limit": 10})
        self.assert_status(by_surah, status.HTTP_200_OK, "surah_id")
        self.assertEqual(
            [item["number"] for item in by_surah.data],
            [1, 2],
        )
        by_number = self.client.get(
            "/ayahs/",
            {"surah_number": self.world.surah.number, "number": 2},
        )
        self.assert_status(by_number, status.HTTP_200_OK, "number")
        self.assertEqual([item["id"] for item in by_number.data], [str(self.world.ayahs[1].id)])
        by_text = self.client.get("/ayahs/", {"text": "rah"})
        self.assert_status(by_text, status.HTTP_200_OK, "text")
        self.assertEqual([item["id"] for item in by_text.data], [str(self.world.ayahs[1].id)])
        searched = self.client.get("/ayahs/", {"search": "Bismillah"})
        self.assert_status(searched, status.HTTP_200_OK, "search")
        self.assertIn(str(self.world.ayahs[0].id), [item["id"] for item in searched.data])
        page = self.client.get(
            "/ayahs/",
            {"surah_id": str(self.world.surah.id), "limit": 1, "offset": 1},
        )
        self.assert_status(page, status.HTTP_200_OK, "page")
        self.assertEqual([item["number"] for item in page.data], [2])
        unknown_surah = self.client.get("/ayahs/", {"surah_id": str(uuid.uuid4())})
        self.assert_status(unknown_surah, status.HTTP_200_OK, "unknown surah")
        self.assertEqual(unknown_surah.data, [])

    def test_invalid_surah_number_returns_400(self):
        response = self.client.get("/ayahs/", {"surah_number": "abc"})
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "surah_number")

    def test_text_format_and_include_surah(self):
        words = self.client.get(
            f"/ayahs/{self.world.ayahs[1].id}/",
            {"text_format": "word"},
        )
        self.assert_status(words, status.HTTP_200_OK, "word format")
        self.assertEqual(len(words.data["text"]), 1)
        word_row = words.data["text"][0]
        self.assertEqual(str(word_row["id"]), str(self.second.id))
        self.assertEqual(word_row["text"], "Rahman")
        self.assertEqual(word_row["breakers"], [{"name": "line"}])
        joined = self.client.get(
            "/ayahs/",
            {"surah_id": str(self.world.surah.id), "text_format": "nope", "include_surah": "every_ayah"},
        )
        self.assert_status(joined, status.HTTP_200_OK, "fallback")
        self.assertEqual(joined.data[0]["text"], "Bismillah")
        self.assertEqual(joined.data[1]["text"], "Rahman")
        self.assertEqual(joined.data[1]["surah"]["number"], 1)
        self.assertIsNone(joined.data[1]["surah"].get("mushaf_id"))
        first_only = self.client.get(
            "/ayahs/",
            {"surah_id": str(self.world.surah.id), "include_surah": "first_ayahs"},
        )
        self.assertIsNotNone(first_only.data[0]["surah"])
        self.assertIsNone(first_only.data[1]["surah"])

    def test_retrieve_embeds_the_requested_mushaf_and_404s_unknown_ids(self):
        response = self.client.get(
            f"/ayahs/{self.world.ayah.id}/",
            {"rasm_ol_mushaf": self.world.mushaf.slug},
        )
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(response.data["rasm_ol_mushaf"]["slug"], self.world.mushaf.slug)
        self.assertEqual(response.data["surah_number"], 1)
        self.assertEqual(response.data["words"][0]["texts"][0]["text"], "Bismillah")
        self.assertNotIn("ayah", response.data["words"][0])
        missing = self.client.get(f"/ayahs/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/ayahs/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")

    def test_breaker_numbers_ignore_other_mushafs(self):
        AyahBreaker.objects.create(
            creator=self.owner,
            ayah=self.world.ayahs[0],
            type="page",
        )
        other = manuscript(self.owner, "warsh", surah_number=2, ayah_count=1)
        AyahBreaker.objects.create(creator=self.owner, ayah=other.ayah, type="page")
        response = self.client.get(f"/ayahs/{other.ayah.id}/")
        self.assert_status(response, status.HTTP_200_OK, "breakers")
        self.assertEqual(response.data["breakers"], [{"name": "page", "number": 1}])

    def test_random_count_validation_and_mushaf_scope(self):
        for value in ("0", "-3", "abc"):
            with self.subTest(count=value):
                response = self.client.get("/ayahs/random/", {"count": value})
                self.assert_status(response, status.HTTP_400_BAD_REQUEST, value)
                self.assertIn("positive integer", str(response.data))
        one = self.client.get("/ayahs/random/")
        self.assert_status(one, status.HTTP_200_OK, "default")
        self.assertEqual(len(one.data), 1)
        # An ayah whose surah is linked to the mushaf is eligible even when
        # no RomAyahs row exists.
        empty = make_mushaf(self.owner, "empty")
        make_surah(self.owner, 9)
        none = self.client.get("/ayahs/random/", {"rasm_ol_mushaf": empty.slug})
        self.assert_status(none, status.HTTP_404_NOT_FOUND, "empty mushaf")
        self.assertEqual(none.data["detail"], "No Ayah available.")


@override_settings(ALLOWED_HOSTS=["*"])
class AyahWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("ayah-owner", ("ayah", "add"), ("ayah", "change"), ("ayah", "delete"))
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.auth(self.owner)

    def test_create_persists_flags_words_and_length(self):
        response = self.client.post(
            "/ayahs/",
            {
                "surah_id": str(self.world.surah.id),
                "text": "one  two",
                "is_bismillah": True,
                "sajdah": "mustahab",
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        ayah = Ayah.objects.get(pk=response.data["id"])
        self.assertEqual(ayah.number, 3)
        self.assertEqual(ayah.creator_id, self.owner.id)
        self.assertTrue(ayah.is_bismillah)
        self.assertEqual(ayah.sajdah, "mustahab")
        self.assertEqual(ayah.length, len("one two"))
        self.assertEqual(
            list(WordText.objects.filter(word__ayah=ayah).order_by("word_id").values_list("text", flat=True)),
            ["one", "two"],
        )
        self.assertEqual(response.data["length"], ayah.length)
        self.assertEqual(response.data["number"], 3)

    def test_form_create_and_missing_text(self):
        created = self.client.post(
            "/ayahs/",
            {"surah_id": str(self.world.surah.id), "text": "form ayah"},
            format="multipart",
        )
        self.assert_status(created, status.HTTP_201_CREATED, "form")
        before = Ayah.objects.count()
        missing = self.client.post(
            "/ayahs/",
            {"surah_id": str(self.world.surah.id)},
            format="json",
        )
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing text")
        self.assertEqual(Ayah.objects.count(), before)

    def test_whitespace_only_text_is_rejected(self):
        before = Ayah.objects.count()
        response = self.client.post(
            "/ayahs/",
            {"surah_id": str(self.world.surah.id), "text": "   "},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "blank")
        self.assertIn("text", response.data)
        self.assertEqual(Ayah.objects.count(), before)

    def test_unknown_surah_creates_nothing(self):
        before = Ayah.objects.count()
        response = self.client.post(
            "/ayahs/",
            {"surah_id": str(uuid.uuid4()), "text": "missing"},
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "unknown surah")
        self.assertEqual(Ayah.objects.count(), before)

    def test_duplicate_number_returns_400_and_keeps_both_rows(self):
        target = self.world.ayahs[1]
        response = self.client.patch(
            f"/ayahs/{target.id}/",
            {"number": 1},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "duplicate number")
        target.refresh_from_db()
        self.assertEqual(target.number, 2)
        self.assertTrue(Ayah.objects.filter(surah=self.world.surah, number=1).exists())

    def test_patch_sajdah_and_delete_cascades_words(self):
        word = add_word(self.owner, self.world.ayahs[1], self.world.transmission, "gone")
        patched = self.client.patch(
            f"/ayahs/{self.world.ayahs[1].id}/",
            {"sajdah": "vajib", "is_bismillah": True},
            format="json",
        )
        self.assert_status(patched, status.HTTP_200_OK, "patch")
        self.world.ayahs[1].refresh_from_db()
        self.assertEqual(self.world.ayahs[1].sajdah, "vajib")
        self.assertTrue(self.world.ayahs[1].is_bismillah)
        removed = self.client.delete(f"/ayahs/{self.world.ayahs[1].id}/")
        self.assert_status(removed, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Ayah.objects.filter(pk=self.world.ayahs[1].id).exists())
        self.assertFalse(Word.objects.filter(pk=word.id).exists())
        self.assertFalse(WordText.objects.filter(word_id=word.id).exists())
        self.assertTrue(Ayah.objects.filter(pk=self.world.ayah.id).exists())

    def test_post_on_detail_is_not_allowed(self):
        superuser = create_user("ayah-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        response = self.client.post(f"/ayahs/{self.world.ayah.id}/", {}, format="json")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "post detail")


@override_settings(ALLOWED_HOSTS=["*"])
class AyahRandomWithoutRomAyahTests(QuranAPITestCase):
    """random?rasm_ol_mushaf uses a different link than the ayah list."""

    def test_slug_filter_includes_ayahs_of_a_linked_surah(self):
        owner = create_user("random-owner")
        world = manuscript(owner, "hafs", ayah_count=1)
        self.assertFalse(world.ayah.rom_ayahs_ayah.exists())
        self.assertTrue(
            world.surah.rom_surahs_surah.filter(rasm_ol_mushaf=world.mushaf).exists()
        )
        listed = self.client.get("/ayahs/", {"surah_id": str(world.surah.id)})
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertEqual([item["id"] for item in listed.data], [str(world.ayah.id)])
        random_ayahs = self.client.get(
            "/ayahs/random/",
            {"rasm_ol_mushaf": world.mushaf.slug, "count": 5},
        )
        self.assert_status(random_ayahs, status.HTTP_200_OK, "random")
        self.assertEqual([item["id"] for item in random_ayahs.data], [str(world.ayah.id)])
