"""HTTP coverage for word reads, writes, and ayah length side effects.

Write permissions and visibility live in ``quran.tests.permissions`` and
``quran.tests.visibility.test_visibility``.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from quran.models import Word, WordText
from quran.tests.utils import create_user
from quran.tests.utils import QuranAPITestCase, editor, manuscript


def add_word(creator, ayah, transmission, text):
    word = Word.objects.create(creator=creator, ayah=ayah)
    if text is not None:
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
class WordReadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("word-reader")
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.alpha = add_word(self.owner, self.world.ayahs[0], self.world.transmission, "alpha")
        self.beta = add_word(self.owner, self.world.ayahs[1], self.world.transmission, "beta")
        WordText.objects.create(
            creator=self.owner,
            word=self.alpha,
            transmission=self.world.transmission,
            text="alpha extra",
        )
        now = timezone.now()
        Word.objects.filter(pk=self.alpha.pk).update(created_at=now - timedelta(days=2))
        Word.objects.filter(pk=self.beta.pk).update(created_at=now - timedelta(days=1))

    def test_list_filters_by_ayah_and_search_is_distinct(self):
        scoped = self.client.get("/words/", {"ayah_id": str(self.world.ayahs[0].id)})
        self.assert_status(scoped, status.HTTP_200_OK, "ayah filter")
        self.assertEqual([item["id"] for item in scoped.data], [str(self.alpha.id)])
        self.assertEqual(
            sorted(text["text"] for text in scoped.data[0]["texts"]),
            ["alpha", "alpha extra"],
        )
        unknown = self.client.get("/words/", {"ayah_id": str(uuid.uuid4())})
        self.assert_status(unknown, status.HTTP_200_OK, "unknown ayah")
        self.assertEqual(unknown.data, [])
        found = self.client.get("/words/", {"search": "alpha"})
        self.assert_status(found, status.HTTP_200_OK, "search")
        self.assertEqual([item["id"] for item in found.data].count(str(self.alpha.id)), 1)

    def test_ordering_and_pagination(self):
        ordered = self.client.get("/words/", {"ordering": "-created_at"})
        self.assert_status(ordered, status.HTTP_200_OK, "ordering")
        self.assertEqual(ordered.data[0]["id"], str(self.beta.id))
        page = self.client.get("/words/", {"limit": 1, "offset": 1, "ordering": "created_at"})
        self.assert_status(page, status.HTTP_200_OK, "page")
        self.assertEqual([item["id"] for item in page.data], [str(self.beta.id)])

    def test_retrieve_shape_and_unknown_ids(self):
        response = self.client.get(f"/words/{self.alpha.id}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(str(response.data["ayah"]), str(self.world.ayahs[0].id))
        self.assertGreaterEqual(len(response.data["texts"]), 1)
        missing = self.client.get(f"/words/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/words/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")
        head = self.client.head("/words/")
        self.assert_status(head, status.HTTP_200_OK, "head")


@override_settings(ALLOWED_HOSTS=["*"])
class WordWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("word-owner", ("word", "add"), ("word", "change"), ("word", "delete"))
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.kept = add_word(self.owner, self.world.ayahs[0], self.world.transmission, "keep")
        self.moved = add_word(self.owner, self.world.ayahs[0], self.world.transmission, "move")
        self.auth(self.owner)

    def test_create_with_body_or_form_returns_the_saved_word(self):
        for encoding in ("json", "multipart"):
            with self.subTest(encoding=encoding):
                before = Word.objects.count()
                response = self.client.post(
                    "/words/",
                    {"ayah_id": str(self.world.ayahs[1].id)},
                    format=encoding,
                )
                self.assert_status(response, status.HTTP_201_CREATED, encoding)
                self.assertEqual(Word.objects.count(), before + 1)
                saved = Word.objects.get(pk=response.data["id"])
                self.assertEqual(saved.ayah_id, self.world.ayahs[1].id)
                self.assertEqual(saved.creator_id, self.owner.id)
                self.assertEqual(response.data["texts"], [])
                self.assertEqual(str(response.data["ayah"]), str(self.world.ayahs[1].id))

    def test_query_ayah_id_creates_a_word_for_the_caller_who_owns_the_ayah(self):
        before = Word.objects.count()
        response = self.client.post(
            f"/words/?ayah_id={self.world.ayahs[1].id}",
            {},
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "query ayah_id")
        self.assertEqual(Word.objects.count(), before + 1)
        saved = Word.objects.get(pk=response.data["id"])
        self.assertEqual(saved.ayah_id, self.world.ayahs[1].id)
        self.assertEqual(saved.creator_id, self.owner.id)

    def test_missing_and_unknown_ayah_create_nothing(self):
        # IsCreatorOfParentOrReadOnly denies POST when it cannot find a
        # parent ayah the caller owns. That includes a missing id and an
        # id that does not exist.
        before = Word.objects.count()
        missing = self.client.post("/words/", {}, format="json")
        self.assert_status(missing, status.HTTP_403_FORBIDDEN, "missing")
        unknown = self.client.post(
            "/words/",
            {"ayah_id": str(uuid.uuid4())},
            format="json",
        )
        self.assert_status(unknown, status.HTTP_403_FORBIDDEN, "unknown")
        self.assertEqual(Word.objects.count(), before)

    def test_patch_cannot_rewrite_read_only_texts(self):
        response = self.client.patch(
            f"/words/{self.kept.id}/",
            {"texts": [{"text": "changed"}]},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "patch texts")
        self.assertEqual(
            set(WordText.objects.filter(word=self.kept).values_list("text", flat=True)),
            {"keep"},
        )

    def test_moving_a_word_updates_both_ayah_lengths(self):
        source = self.world.ayahs[0]
        target = self.world.ayahs[1]
        source.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual(source.length, len("keep move"))
        self.assertEqual(target.length, 0)
        response = self.client.patch(
            f"/words/{self.moved.id}/",
            {"ayah": str(target.id)},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "move")
        self.moved.refresh_from_db()
        source.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual(self.moved.ayah_id, target.id)
        self.assertEqual(source.length, len("keep"))
        self.assertEqual(target.length, len("move"))

    def test_delete_removes_texts_and_recalculates_length(self):
        source = self.world.ayahs[0]
        source.refresh_from_db()
        self.assertEqual(source.length, len("keep move"))
        response = self.client.delete(f"/words/{self.moved.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Word.objects.filter(pk=self.moved.id).exists())
        self.assertFalse(WordText.objects.filter(word_id=self.moved.id).exists())
        source.refresh_from_db()
        self.assertEqual(source.length, len("keep"))
        self.assertTrue(Word.objects.filter(pk=self.kept.id).exists())

    def test_post_on_detail_is_not_allowed(self):
        superuser = create_user("word-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        response = self.client.post(f"/words/{self.kept.id}/", {}, format="json")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "post detail")
