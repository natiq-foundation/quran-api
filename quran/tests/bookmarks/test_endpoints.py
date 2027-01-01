"""HTTP coverage for ayah bookmark list, create, retrieve, and delete.

Any logged-in user can use ``/bookmarks/`` without Django model permissions.
Anonymous callers are rejected. Duplicate POST is idempotent. An ayah the
caller cannot see is 400. List returns only the caller's bookmarks, newest
first, with optional ``surah`` and ``ayah`` UUID filters.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from quran.models import Bookmark, Status
from quran.tests.utils import (
    QuranAPITestCase,
    create_user,
    link_surah,
    make_ayah,
    make_surah,
    manuscript,
)

BOOKMARK_KEYS = {"id", "created_at", "ayah"}
AYAH_LIST_KEYS = {
    "id",
    "number",
    "sajdah",
    "text",
    "breakers",
    "is_bismillah",
    "surah",
    "surah_number",
    "length",
}


@override_settings(ALLOWED_HOSTS=["*"])
class BookmarkEndpointTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("bookmark-owner")
        self.reader = create_user("bookmark-reader")
        self.other = create_user("bookmark-other")
        self.staff = create_user("bookmark-staff", is_staff=True)
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.second_surah = make_surah(self.owner, 2)
        link_surah(self.owner, self.world.mushaf, self.second_surah, 2)
        self.second_surah_ayah = make_ayah(self.owner, self.second_surah, 1)
        self.hidden = manuscript(
            self.owner, "draft-mushaf", surah_number=3, status=Status.DRAFT
        )

    def bookmark(self, user, ayah):
        return Bookmark.objects.create(user=user, ayah=ayah)

    def ayah_ids(self, response):
        return [str(item["ayah"]["id"]) for item in response.data]

    def test_anonymous_bookmarks_are_rejected(self):
        existing = self.bookmark(self.reader, self.world.ayah)
        calls = (
            ("list", lambda: self.client.get("/bookmarks/")),
            (
                "create",
                lambda: self.client.post(
                    "/bookmarks/",
                    {"ayah": str(self.world.ayahs[1].id)},
                    format="json",
                ),
            ),
            ("retrieve", lambda: self.client.get(f"/bookmarks/{existing.id}/")),
            ("delete", lambda: self.client.delete(f"/bookmarks/{existing.id}/")),
        )
        for action, call in calls:
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_401_UNAUTHORIZED, action)
        self.assertTrue(Bookmark.objects.filter(pk=existing.pk).exists())
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_logged_in_user_without_model_permissions_can_use_bookmarks(self):
        self.assertFalse(self.reader.user_permissions.exists())
        self.assertFalse(self.reader.is_staff)
        self.auth(self.reader)

        listed = self.client.get("/bookmarks/")
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertEqual(listed.data, [])

        created = self.client.post(
            "/bookmarks/",
            {"ayah": str(self.world.ayah.id)},
            format="json",
        )
        self.assert_status(created, status.HTTP_201_CREATED, "create")
        bookmark_id = created.data["id"]

        retrieved = self.client.get(f"/bookmarks/{bookmark_id}/")
        self.assert_status(retrieved, status.HTTP_200_OK, "retrieve")
        self.assertEqual(str(retrieved.data["id"]), str(bookmark_id))

        deleted = self.client.delete(f"/bookmarks/{bookmark_id}/")
        self.assert_status(deleted, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Bookmark.objects.filter(pk=bookmark_id).exists())

    def test_create_is_201_then_200_with_the_same_bookmark(self):
        self.auth(self.reader)
        payload = {"ayah": str(self.world.ayah.id)}

        created = self.client.post("/bookmarks/", payload, format="json")
        self.assert_status(created, status.HTTP_201_CREATED, "create")
        self.assertEqual(set(created.data), BOOKMARK_KEYS)
        self.assertEqual(str(created.data["ayah"]["id"]), str(self.world.ayah.id))
        self.assertEqual(Bookmark.objects.filter(user=self.reader).count(), 1)

        again = self.client.post("/bookmarks/", payload, format="json")
        self.assert_status(again, status.HTTP_200_OK, "duplicate")
        self.assertEqual(str(again.data["id"]), str(created.data["id"]))
        self.assertEqual(str(again.data["ayah"]["id"]), str(self.world.ayah.id))
        self.assertEqual(Bookmark.objects.filter(user=self.reader).count(), 1)

    def test_create_rejects_an_ayah_the_user_cannot_see(self):
        self.auth(self.reader)
        before = Bookmark.objects.count()
        response = self.client.post(
            "/bookmarks/",
            {"ayah": str(self.hidden.ayah.id)},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "hidden ayah")
        self.assertEqual(Bookmark.objects.count(), before)

    def test_list_returns_only_the_callers_bookmarks_newest_first(self):
        older = self.bookmark(self.reader, self.world.ayahs[0])
        newer = self.bookmark(self.reader, self.world.ayahs[1])
        self.bookmark(self.other, self.world.ayahs[0])
        now = timezone.now()
        Bookmark.objects.filter(pk=older.pk).update(created_at=now - timedelta(hours=1))
        Bookmark.objects.filter(pk=newer.pk).update(created_at=now)

        self.auth(self.reader)
        response = self.client.get("/bookmarks/")
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertEqual(
            [str(item["id"]) for item in response.data],
            [str(newer.id), str(older.id)],
        )
        self.assertEqual(
            self.ayah_ids(response),
            [str(self.world.ayahs[1].id), str(self.world.ayahs[0].id)],
        )

    def test_list_filters_by_surah_and_ayah_uuid(self):
        first = self.bookmark(self.reader, self.world.ayahs[0])
        second = self.bookmark(self.reader, self.world.ayahs[1])
        other_surah = self.bookmark(self.reader, self.second_surah_ayah)
        self.auth(self.reader)

        by_surah = self.client.get(
            "/bookmarks/", {"surah": str(self.world.surah.id)}
        )
        self.assert_status(by_surah, status.HTTP_200_OK, "surah filter")
        self.assertEqual(
            {str(item["id"]) for item in by_surah.data},
            {str(first.id), str(second.id)},
        )

        by_ayah = self.client.get(
            "/bookmarks/", {"ayah": str(self.second_surah_ayah.id)}
        )
        self.assert_status(by_ayah, status.HTTP_200_OK, "ayah filter")
        self.assertEqual(
            [str(item["id"]) for item in by_ayah.data],
            [str(other_surah.id)],
        )

        bad_surah = self.client.get("/bookmarks/", {"surah": "not-a-uuid"})
        self.assert_status(bad_surah, status.HTTP_400_BAD_REQUEST, "invalid surah")
        bad_ayah = self.client.get("/bookmarks/", {"ayah": "not-a-uuid"})
        self.assert_status(bad_ayah, status.HTTP_400_BAD_REQUEST, "invalid ayah")

    def test_retrieve_and_delete_are_limited_to_the_caller(self):
        mine = self.bookmark(self.reader, self.world.ayahs[0])
        theirs = self.bookmark(self.other, self.world.ayahs[1])

        self.auth(self.reader)
        retrieved = self.client.get(f"/bookmarks/{mine.id}/")
        self.assert_status(retrieved, status.HTTP_200_OK, "retrieve own")
        self.assertEqual(str(retrieved.data["id"]), str(mine.id))

        other_get = self.client.get(f"/bookmarks/{theirs.id}/")
        self.assert_status(other_get, status.HTTP_404_NOT_FOUND, "retrieve other")
        other_delete = self.client.delete(f"/bookmarks/{theirs.id}/")
        self.assert_status(other_delete, status.HTTP_404_NOT_FOUND, "delete other")
        self.assertTrue(Bookmark.objects.filter(pk=theirs.pk).exists())

        self.auth(self.staff)
        staff_get = self.client.get(f"/bookmarks/{theirs.id}/")
        self.assert_status(staff_get, status.HTTP_404_NOT_FOUND, "staff retrieve")
        staff_delete = self.client.delete(f"/bookmarks/{theirs.id}/")
        self.assert_status(staff_delete, status.HTTP_404_NOT_FOUND, "staff delete")
        self.assertTrue(Bookmark.objects.filter(pk=theirs.pk).exists())

        self.auth(self.reader)
        deleted = self.client.delete(f"/bookmarks/{mine.id}/")
        self.assert_status(deleted, status.HTTP_204_NO_CONTENT, "delete own")
        self.assertFalse(Bookmark.objects.filter(pk=mine.pk).exists())

    def test_response_nests_the_ayah_list_shape_with_full_surah(self):
        bookmark = self.bookmark(self.reader, self.world.ayahs[1])
        self.auth(self.reader)

        listed_ayahs = self.client.get(
            "/ayahs/",
            {
                "surah_id": str(self.world.surah.id),
                "include_surah": "every_ayah",
            },
        )
        self.assert_status(listed_ayahs, status.HTTP_200_OK, "ayah list")
        expected_ayah = next(
            item
            for item in listed_ayahs.data
            if str(item["id"]) == str(self.world.ayahs[1].id)
        )

        for action, response in (
            ("retrieve", self.client.get(f"/bookmarks/{bookmark.id}/")),
            ("list", self.client.get("/bookmarks/")),
        ):
            with self.subTest(action=action):
                self.assert_status(response, status.HTTP_200_OK, action)
                payload = response.data if action == "retrieve" else response.data[0]
                self.assertEqual(set(payload), BOOKMARK_KEYS)
                ayah = payload["ayah"]
                self.assertEqual(set(ayah) - {"is_bookmarked"}, AYAH_LIST_KEYS)
                self.assertNotIn("is_bookmarked", ayah)
                self.assertIsInstance(ayah["surah"], dict)
                self.assertEqual(str(ayah["surah"]["id"]), str(self.world.surah.id))
                self.assertEqual(ayah["surah"]["number"], self.world.surah.number)
                self.assertIn("names", ayah["surah"])
                self.assertIn("period", ayah["surah"])
                comparable = {
                    key: ayah[key] for key in AYAH_LIST_KEYS if key != "surah"
                }
                expected = {
                    key: expected_ayah[key]
                    for key in AYAH_LIST_KEYS
                    if key != "surah"
                }
                self.assertEqual(comparable, expected)
                self.assertEqual(ayah["surah"]["id"], expected_ayah["surah"]["id"])
                self.assertEqual(
                    ayah["surah"]["number"], expected_ayah["surah"]["number"]
                )
