"""HTTP coverage for takhtits, breaker lists, and breaker import.

POST /takhtits/{id}/ayahs_breakers/ is covered in ``quran.tests.takhtits.test_ayah_breakers``.
Write permissions for the takhtit resource live in ``quran.tests.permissions``.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import json
import uuid
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from quran.models import AyahBreaker, Takhtit, Word, WordBreaker
from quran.tests.utils import create_user, grant
from quran.tests.utils import (
    QuranAPITestCase,
    editor,
    link_surah,
    make_ayah,
    make_mushaf,
    make_surah,
    manuscript,
)


@override_settings(ALLOWED_HOSTS=["*"])
class TakhtitReadWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("tak-owner", ("takhtit", "add"), ("takhtit", "change"), ("takhtit", "delete"))
        self.account = create_user("tak-account")
        self.world = manuscript(self.owner, "hafs")
        self.other = manuscript(self.account, "warsh", surah_number=2)
        self.auth(self.owner)

    def test_create_persists_mushaf_account_and_creator(self):
        for encoding in ("json", "multipart"):
            with self.subTest(encoding=encoding):
                response = self.client.post(
                    "/takhtits/",
                    {
                        "rasm_ol_mushaf": str(self.world.mushaf.id),
                        "account": str(self.account.id),
                    },
                    format=encoding,
                )
                self.assert_status(response, status.HTTP_201_CREATED, encoding)
                saved = Takhtit.objects.get(pk=response.data["id"])
                self.assertEqual(saved.creator_id, self.owner.id)
                self.assertEqual(saved.rasm_ol_mushaf_id, self.world.mushaf.id)
                self.assertEqual(saved.account_id, self.account.id)
                self.assertEqual(str(response.data["rasm_ol_mushaf"]), str(self.world.mushaf.id))
                self.assertEqual(str(response.data["account"]), str(self.account.id))
                self.assertEqual(str(response.data["creator"]), str(self.owner.id))

    def test_create_validation(self):
        before = Takhtit.objects.count()
        missing_mushaf = self.client.post(
            "/takhtits/",
            {"account": str(self.account.id)},
            format="json",
        )
        self.assert_status(missing_mushaf, status.HTTP_400_BAD_REQUEST, "mushaf")
        self.assertIn("rasm_ol_mushaf", missing_mushaf.data)
        missing_account = self.client.post(
            "/takhtits/",
            {"rasm_ol_mushaf": str(self.world.mushaf.id)},
            format="json",
        )
        self.assert_status(missing_account, status.HTTP_400_BAD_REQUEST, "account")
        self.assertIn("account", missing_account.data)
        unknown_mushaf = self.client.post(
            "/takhtits/",
            {"rasm_ol_mushaf": str(uuid.uuid4()), "account": str(self.account.id)},
            format="json",
        )
        self.assert_status(unknown_mushaf, status.HTTP_400_BAD_REQUEST, "unknown mushaf")
        self.assertIn("rasm_ol_mushaf", unknown_mushaf.data)
        unknown_account = self.client.post(
            "/takhtits/",
            {"rasm_ol_mushaf": str(self.world.mushaf.id), "account": str(uuid.uuid4())},
            format="json",
        )
        self.assert_status(unknown_account, status.HTTP_400_BAD_REQUEST, "unknown account")
        self.assertIn("account", unknown_account.data)
        self.assertEqual(Takhtit.objects.count(), before)

    def test_filters_ordering_and_pagination(self):
        early = Takhtit.objects.create(
            creator=self.owner, rasm_ol_mushaf=self.world.mushaf, account=self.owner
        )
        late = Takhtit.objects.create(
            creator=self.account, rasm_ol_mushaf=self.other.mushaf, account=self.account
        )
        now = timezone.now()
        Takhtit.objects.filter(pk=early.pk).update(created_at=now - timedelta(days=2))
        Takhtit.objects.filter(pk=late.pk).update(created_at=now - timedelta(days=1))
        by_mushaf = self.client.get("/takhtits/", {"rasm_ol_mushaf": str(self.world.mushaf.id)})
        self.assert_status(by_mushaf, status.HTTP_200_OK, "mushaf")
        self.assertEqual([item["id"] for item in by_mushaf.data], [str(early.id)])
        by_account = self.client.get("/takhtits/", {"account": str(self.account.id)})
        self.assertEqual([item["id"] for item in by_account.data], [str(late.id)])
        by_creator = self.client.get("/takhtits/", {"creator": str(self.owner.id)})
        self.assertEqual([item["id"] for item in by_creator.data], [str(early.id)])
        ordered = self.client.get("/takhtits/", {"ordering": "created_at"})
        self.assert_status(ordered, status.HTTP_200_OK, "ordering")
        self.assertEqual(ordered.data[0]["id"], str(early.id))
        page = self.client.get("/takhtits/", {"limit": 1, "offset": 1, "ordering": "created_at"})
        self.assertEqual([item["id"] for item in page.data], [str(late.id)])
        missing = self.client.get(f"/takhtits/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/takhtits/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")

    def test_delete_removes_breakers_and_keeps_the_ayah_and_word(self):
        takhtit = Takhtit.objects.create(
            creator=self.owner, rasm_ol_mushaf=self.world.mushaf, account=self.account
        )
        breaker = AyahBreaker.objects.create(
            creator=self.owner, ayah=self.world.ayah, takhtit=takhtit, type="page"
        )
        word = Word.objects.create(creator=self.owner, ayah=self.world.ayah)
        word_breaker = WordBreaker.objects.create(
            creator=self.owner, word=word, takhtit=takhtit, type="line"
        )
        response = self.client.delete(f"/takhtits/{takhtit.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Takhtit.objects.filter(pk=takhtit.id).exists())
        self.assertFalse(AyahBreaker.objects.filter(pk=breaker.id).exists())
        self.assertFalse(WordBreaker.objects.filter(pk=word_breaker.id).exists())
        self.assertTrue(self.world.ayah.__class__.objects.filter(pk=self.world.ayah.id).exists())
        self.assertTrue(Word.objects.filter(pk=word.id).exists())

    def test_anonymous_can_list_and_cannot_create(self):
        Takhtit.objects.create(
            creator=self.owner, rasm_ol_mushaf=self.world.mushaf, account=self.account
        )
        self.client.force_authenticate(user=None)
        listed = self.client.get("/takhtits/")
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertGreaterEqual(len(listed.data), 1)
        before = Takhtit.objects.count()
        created = self.client.post(
            "/takhtits/",
            {"rasm_ol_mushaf": str(self.world.mushaf.id), "account": str(self.account.id)},
            format="json",
        )
        self.assert_status(created, status.HTTP_401_UNAUTHORIZED, "anon")
        self.assertEqual(Takhtit.objects.count(), before)


@override_settings(ALLOWED_HOSTS=["*"])
class TakhtitBreakerReadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("break-owner", ("takhtit", "add"))
        self.world = manuscript(self.owner, "hafs", ayah_count=3)
        self.other = manuscript(self.owner, "warsh", surah_number=8, ayah_count=1)
        self.takhtit = Takhtit.objects.create(
            creator=self.owner, rasm_ol_mushaf=self.world.mushaf, account=self.owner
        )
        self.other_takhtit = Takhtit.objects.create(
            creator=self.owner, rasm_ol_mushaf=self.other.mushaf, account=self.owner
        )
        self.page = AyahBreaker.objects.create(
            creator=self.owner,
            ayah=self.world.ayahs[1],
            takhtit=self.takhtit,
            type="page",
        )
        self.foreign = AyahBreaker.objects.create(
            creator=self.owner,
            ayah=self.other.ayah,
            takhtit=self.other_takhtit,
            type="page",
        )
        self.words = [
            Word.objects.create(creator=self.owner, ayah=ayah) for ayah in self.world.ayahs[:2]
        ]
        self.word_breakers = [
            WordBreaker.objects.create(
                creator=self.owner, word=word, takhtit=self.takhtit, type="line"
            )
            for word in self.words
        ]
        self.auth(self.owner)

    def test_ayah_breaker_list_is_limited_to_this_takhtits_mushaf(self):
        response = self.client.get(f"/takhtits/{self.takhtit.id}/ayahs_breakers/")
        self.assert_status(response, status.HTTP_200_OK, "list")
        ids = [item["id"] for item in response.data]
        self.assertNotIn(str(self.other.ayah.id), ids)
        self.assertEqual(
            ids,
            [str(ayah.id) for ayah in self.world.ayahs],
        )
        by_id = {item["id"]: item for item in response.data}
        self.assertIsNone(by_id[str(self.world.ayahs[0].id)]["page"])
        self.assertEqual(by_id[str(self.world.ayahs[1].id)]["page"], 1)
        self.assertEqual(by_id[str(self.world.ayahs[2].id)]["page"], 1)
        self.assertIsNone(by_id[str(self.world.ayahs[1].id)]["juz"])

    def test_ayah_breaker_page_filter_stops_when_the_counter_passes_the_value(self):
        AyahBreaker.objects.create(
            creator=self.owner,
            ayah=self.world.ayahs[2],
            takhtit=self.takhtit,
            type="page",
        )
        response = self.client.get(
            f"/takhtits/{self.takhtit.id}/ayahs_breakers/",
            {"page": 1},
        )
        self.assert_status(response, status.HTTP_200_OK, "page filter")
        # Ayah 1 is before the first page breaker. Ayah 2 is page 1. Ayah 3
        # starts page 2, which is past the filter, so the list stops there.
        self.assertEqual(
            [item["id"] for item in response.data],
            [str(self.world.ayahs[1].id)],
        )

    def test_retrieve_ayah_breaker_is_scoped_to_the_takhtit(self):
        found = self.client.get(
            f"/takhtits/{self.takhtit.id}/ayahs_breakers/{self.page.id}/"
        )
        self.assert_status(found, status.HTTP_200_OK, "get")
        self.assertEqual(found.data["id"], str(self.page.id))
        self.assertEqual(found.data["type"], "page")
        crossed = self.client.get(
            f"/takhtits/{self.takhtit.id}/ayahs_breakers/{self.foreign.id}/"
        )
        self.assert_status(crossed, status.HTTP_404_NOT_FOUND, "cross")
        missing = self.client.get(
            f"/takhtits/{self.takhtit.id}/ayahs_breakers/{uuid.uuid4()}/"
        )
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        self.assertTrue(AyahBreaker.objects.filter(pk=self.foreign.id).exists())

    def test_word_breakers_list_add_and_scoped_retrieve(self):
        listed = self.client.get(f"/takhtits/{self.takhtit.id}/words_breakers/")
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertEqual(
            listed.data,
            [
                {"word_id": str(self.words[0].id), "line": 1},
                {"word_id": str(self.words[1].id), "line": 2},
            ],
        )
        created = self.client.post(
            f"/takhtits/{self.takhtit.id}/words_breakers/",
            {"word_id": str(self.words[0].id), "type": "line"},
            format="json",
        )
        self.assert_status(created, status.HTTP_201_CREATED, "create")
        self.assertEqual(created.data, {"word_id": str(self.words[0].id), "type": "line"})
        saved = WordBreaker.objects.exclude(pk__in=[row.id for row in self.word_breakers]).get()
        self.assertEqual(saved.creator_id, self.owner.id)
        self.assertEqual(saved.takhtit_id, self.takhtit.id)
        self.assertEqual(saved.type, "line")
        form = self.client.post(
            f"/takhtits/{self.takhtit.id}/words_breakers/",
            {"word_id": str(self.words[1].id), "type": "line"},
            format="multipart",
        )
        self.assert_status(form, status.HTTP_201_CREATED, "form")
        before = WordBreaker.objects.count()
        invalid = self.client.post(
            f"/takhtits/{self.takhtit.id}/words_breakers/",
            {"word_id": str(self.words[0].id), "type": "page"},
            format="json",
        )
        self.assert_status(invalid, status.HTTP_400_BAD_REQUEST, "type")
        missing_word = self.client.post(
            f"/takhtits/{self.takhtit.id}/words_breakers/",
            {"type": "line"},
            format="json",
        )
        self.assert_status(missing_word, status.HTTP_400_BAD_REQUEST, "word_id")
        unknown = self.client.post(
            f"/takhtits/{self.takhtit.id}/words_breakers/",
            {"word_id": str(uuid.uuid4()), "type": "line"},
            format="json",
        )
        self.assert_status(unknown, status.HTTP_404_NOT_FOUND, "unknown word")
        self.assertEqual(WordBreaker.objects.count(), before)
        detail = self.client.get(
            f"/takhtits/{self.takhtit.id}/words_breakers/{self.word_breakers[0].id}/"
        )
        self.assert_status(detail, status.HTTP_200_OK, "get")
        self.assertEqual(detail.data["word_id"], str(self.words[0].id))
        self.assertEqual(detail.data["type"], "line")
        crossed = self.client.get(
            f"/takhtits/{self.other_takhtit.id}/words_breakers/{self.word_breakers[0].id}/"
        )
        self.assert_status(crossed, status.HTTP_404_NOT_FOUND, "cross")

    def test_non_creator_cannot_add_a_word_breaker(self):
        stranger = grant(create_user("break-stranger"), "takhtit", "add")
        self.auth(stranger)
        before = WordBreaker.objects.count()
        response = self.client.post(
            f"/takhtits/{self.takhtit.id}/words_breakers/",
            {"word_id": str(self.words[0].id), "type": "line"},
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "non-creator")
        self.assertEqual(WordBreaker.objects.count(), before)


@override_settings(ALLOWED_HOSTS=["*"])
class TakhtitImportTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("import-owner", ("takhtit", "add"))
        self.world = manuscript(self.owner, "hafs", surah_number=2, ayah_count=2)
        self.takhtit = Takhtit.objects.create(
            creator=self.owner, rasm_ol_mushaf=self.world.mushaf, account=self.owner
        )
        self.existing_page = AyahBreaker.objects.create(
            creator=self.owner, ayah=self.world.ayahs[0], takhtit=self.takhtit, type="page"
        )
        self.existing_juz = AyahBreaker.objects.create(
            creator=self.owner, ayah=self.world.ayahs[1], takhtit=self.takhtit, type="juz"
        )
        self.auth(self.owner)

    def upload(self, payload, name="breakers.json"):
        return SimpleUploadedFile(
            name,
            json.dumps(payload).encode() if not isinstance(payload, bytes) else payload,
            content_type="application/json",
        )

    def test_import_replaces_only_the_requested_type(self):
        response = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/?type=juz",
            {"file": self.upload(["2:1"])},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "import")
        self.assertEqual(response.data, {"created": 1})
        self.assertTrue(AyahBreaker.objects.filter(pk=self.existing_page.id).exists())
        self.assertFalse(AyahBreaker.objects.filter(pk=self.existing_juz.id).exists())
        created = AyahBreaker.objects.get(takhtit=self.takhtit, type="juz")
        self.assertEqual(created.ayah_id, self.world.ayahs[0].id)
        self.assertEqual(created.creator_id, self.owner.id)
        default_type = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/",
            {"file": self.upload(["2:2"])},
            format="multipart",
        )
        self.assert_status(default_type, status.HTTP_201_CREATED, "default page")
        self.assertFalse(AyahBreaker.objects.filter(pk=self.existing_page.id).exists())
        self.assertEqual(
            AyahBreaker.objects.get(takhtit=self.takhtit, type="page").ayah_id,
            self.world.ayahs[1].id,
        )

    def test_import_rejects_missing_invalid_and_non_list_files_without_deleting(self):
        missing = self.client.post(f"/takhtits/{self.takhtit.id}/import/", {}, format="multipart")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing")
        invalid = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/",
            {"file": self.upload(b"{", name="breakers.json")},
            format="multipart",
        )
        self.assert_status(invalid, status.HTTP_400_BAD_REQUEST, "invalid")
        not_list = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/",
            {"file": self.upload({"page": "2:1"})},
            format="multipart",
        )
        self.assert_status(not_list, status.HTTP_400_BAD_REQUEST, "not list")
        self.assertTrue(AyahBreaker.objects.filter(pk=self.existing_page.id).exists())
        self.assertTrue(AyahBreaker.objects.filter(pk=self.existing_juz.id).exists())

    def test_failed_import_keeps_existing_breakers_of_that_type(self):
        response = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/",
            {"file": self.upload(["99:99"])},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "unknown ayah")
        self.assertTrue(AyahBreaker.objects.filter(pk=self.existing_page.id).exists())
        self.assertEqual(AyahBreaker.objects.filter(takhtit=self.takhtit, type="page").count(), 1)

    def test_import_uses_the_surah_linked_to_this_mushaf(self):
        other_mushaf = make_mushaf(self.owner, "other")
        other_surah = make_surah(self.owner, 2)
        link_surah(self.owner, other_mushaf, other_surah, 1)
        other_ayah = make_ayah(self.owner, other_surah, 1)
        response = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/",
            {"file": self.upload(["2:1"])},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "scoped surah")
        created = AyahBreaker.objects.get(takhtit=self.takhtit, type="page")
        self.assertEqual(created.ayah_id, self.world.ayahs[0].id)
        self.assertNotEqual(created.ayah_id, other_ayah.id)

    def test_non_creator_cannot_import(self):
        stranger = grant(create_user("import-stranger"), "takhtit", "add")
        self.auth(stranger)
        response = self.client.post(
            f"/takhtits/{self.takhtit.id}/import/",
            {"file": self.upload(["2:1"])},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "non-creator")
        self.assertTrue(AyahBreaker.objects.filter(pk=self.existing_page.id).exists())
