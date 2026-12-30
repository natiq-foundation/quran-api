"""``is_bookmarked`` on ayah reads.

The key is ``true`` only when the logged-in caller has bookmarked that ayah.
It is omitted when the ayah is not bookmarked and for anonymous callers.
Covered surfaces: ``/ayahs/``, ``/ayahs/{id}/``, ``/ayahs/random/``, and
ayahs nested in ``/surahs/{id}/``.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.test import override_settings
from rest_framework import status

from quran.models import Bookmark
from quran.tests.utils import QuranAPITestCase, create_user, manuscript


@override_settings(ALLOWED_HOSTS=["*"])
class AyahIsBookmarkedTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("flag-owner")
        self.reader = create_user("flag-reader")
        self.other = create_user("flag-other")
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.bookmarked = self.world.ayahs[0]
        self.plain = self.world.ayahs[1]
        Bookmark.objects.create(user=self.reader, ayah=self.bookmarked)

    def ayah_from_list(self, ayah):
        response = self.client.get(
            "/ayahs/", {"surah_id": str(self.world.surah.id)}
        )
        self.assert_status(response, status.HTTP_200_OK, "ayah list")
        return next(
            item for item in response.data if str(item["id"]) == str(ayah.id)
        )

    def ayah_from_retrieve(self, ayah):
        response = self.client.get(f"/ayahs/{ayah.id}/")
        self.assert_status(response, status.HTTP_200_OK, "ayah retrieve")
        return response.data

    def ayahs_from_random(self):
        response = self.client.get("/ayahs/random/", {"count": 2})
        self.assert_status(response, status.HTTP_200_OK, "ayah random")
        return {str(item["id"]): item for item in response.data}

    def ayah_from_surah(self, ayah):
        response = self.client.get(f"/surahs/{self.world.surah.id}/")
        self.assert_status(response, status.HTTP_200_OK, "surah retrieve")
        return next(
            item
            for item in response.data["ayahs"]
            if str(item["id"]) == str(ayah.id)
        )

    def assert_flag(self, payload, expected, action):
        if expected:
            self.assertIs(payload.get("is_bookmarked"), True, action)
        else:
            self.assertNotIn("is_bookmarked", payload, action)

    def surfaces(self, ayah):
        random_ayahs = self.ayahs_from_random()
        return (
            ("list", self.ayah_from_list(ayah)),
            ("retrieve", self.ayah_from_retrieve(ayah)),
            ("random", random_ayahs[str(ayah.id)]),
            ("surah", self.ayah_from_surah(ayah)),
        )

    def test_bookmarked_ayah_has_is_bookmarked_true(self):
        self.auth(self.reader)
        for action, payload in self.surfaces(self.bookmarked):
            with self.subTest(action=action):
                self.assert_flag(payload, True, action)

    def test_unbookmarked_ayah_omits_is_bookmarked(self):
        self.auth(self.reader)
        for action, payload in self.surfaces(self.plain):
            with self.subTest(action=action):
                self.assert_flag(payload, False, action)

    def test_anonymous_and_other_users_omit_is_bookmarked(self):
        for viewer, user in (("anonymous", None), ("other", self.other)):
            with self.subTest(viewer=viewer):
                self.client.force_authenticate(user=user)
                for action, payload in self.surfaces(self.bookmarked):
                    with self.subTest(action=action):
                        self.assert_flag(payload, False, f"{viewer} {action}")
