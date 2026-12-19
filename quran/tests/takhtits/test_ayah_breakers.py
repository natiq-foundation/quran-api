"""Create ayah breakers on POST /takhtits/{id}/ayahs_breakers/.

The action saves ``takhtit`` and ``ayah`` through ``serializer.save``.
``AyahBreakerSerializer.create`` sets ``creator`` from ``request.user``.
An ayah is accepted only when its surah is linked to the takhtit's
rasm ol mushaf by ``RomSurahs`` (``Surah.rom_surahs_surah``).

Writes use the takhtit viewset permissions. ``DjangoModelPermissionsOrAnonReadOnly``
requires ``quran.add_takhtit`` for POST. ``IsCreatorOrReadOnly`` allows the
write only for the takhtit's creator. Anonymous requests have no successful
knox ``TokenAuthentication``, so a denied permission is HTTP 401.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid
from urllib.parse import urlencode

from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from quran.models import (
    Ayah,
    AyahBreaker,
    AyahBreakerType,
    RasmOlMushaf,
    RomSurahs,
    Status,
    Surah,
    Takhtit,
)
from quran.tests.utils import create_user, grant, unique


def make_mushaf(creator, label):
    return RasmOlMushaf.objects.create(
        creator=creator,
        slug=unique(label),
        name=label,
        status=Status.PUBLISHED,
    )


def make_surah(creator, number):
    return Surah.objects.create(
        creator=creator,
        number=number,
        period="makki",
        has_bismillah=True,
    )


def link_surah(creator, mushaf, surah, order):
    return RomSurahs.objects.create(
        creator=creator,
        rasm_ol_mushaf=mushaf,
        surah=surah,
        order=order,
    )


def make_ayah(creator, surah, number):
    return Ayah.objects.create(
        creator=creator,
        surah=surah,
        number=number,
        sajdah="none",
    )


@override_settings(ALLOWED_HOSTS=["*"])
class AddAyahBreakerTests(APITestCase):
    def setUp(self):
        self.client.raise_request_exception = False
        self.creator = grant(create_user("breaker-creator"), "takhtit", "add")
        self.account = create_user("breaker-account")
        self.reader = create_user("breaker-reader")
        self.mushaf = make_mushaf(self.creator, "hafs")
        self.other_mushaf = make_mushaf(self.creator, "warsh")
        self.surah = make_surah(self.creator, 1)
        self.other_surah = make_surah(self.creator, 2)
        link_surah(self.creator, self.mushaf, self.surah, 1)
        link_surah(self.creator, self.other_mushaf, self.other_surah, 1)
        self.ayah = make_ayah(self.creator, self.surah, 1)
        self.foreign_ayah = make_ayah(self.creator, self.other_surah, 1)
        self.takhtit = Takhtit.objects.create(
            creator=self.creator,
            rasm_ol_mushaf=self.mushaf,
            account=self.account,
        )
        self.client.force_authenticate(user=self.creator)

    def endpoint(self, takhtit=None):
        chosen = self.takhtit if takhtit is None else takhtit
        return f"/takhtits/{chosen.id}/ayahs_breakers/"

    def payload(self, ayah, breaker_type="page"):
        return {"ayah_id": str(ayah.id), "type": breaker_type}

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"ayahs_breakers {action} returned {response.status_code}: "
            f"{response.content!r}",
        )

    def assert_no_breaker_created(self, before, action):
        self.assertEqual(
            AyahBreaker.objects.count(),
            before,
            f"{action} created an AyahBreaker row",
        )

    def assert_saved_row(self, response, ayah, breaker_type):
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        row = AyahBreaker.objects.get(pk=response.data["id"])
        self.assertEqual(row.ayah_id, ayah.id)
        self.assertEqual(row.takhtit_id, self.takhtit.id)
        self.assertEqual(row.creator_id, self.creator.id)
        self.assertNotEqual(row.creator_id, self.account.id)
        self.assertEqual(row.type, breaker_type)
        self.assertEqual(response.data["type"], breaker_type)
        self.assertEqual(str(response.data["id"]), str(row.id))
        return row

    def test_valid_json_create_saves_ayah_takhtit_and_creator(self):
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            self.payload(self.ayah, AyahBreakerType.PAGE),
            format="json",
        )
        self.assertEqual(AyahBreaker.objects.count(), before + 1)
        self.assert_saved_row(response, self.ayah, AyahBreakerType.PAGE)

    def test_missing_ayah_id_returns_400_and_creates_no_row(self):
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            {"type": AyahBreakerType.PAGE},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing ayah_id")
        self.assertIn("ayah_id", str(response.data))
        self.assert_no_breaker_created(before, "missing ayah_id")

    def test_missing_type_returns_400_and_creates_no_row(self):
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            {"ayah_id": str(self.ayah.id)},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing type")
        self.assertIn("type", str(response.data))
        self.assert_no_breaker_created(before, "missing type")

    def test_invalid_type_returns_400_and_creates_no_row(self):
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            self.payload(self.ayah, "not-a-breaker"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "invalid type")
        self.assertIn("Invalid type", str(response.data))
        self.assert_no_breaker_created(before, "invalid type")

    def test_unknown_ayah_id_returns_404_and_creates_no_row(self):
        before = AyahBreaker.objects.count()
        missing_id = uuid.uuid4()
        self.assertFalse(Ayah.objects.filter(pk=missing_id).exists())
        response = self.client.post(
            self.endpoint(),
            {"ayah_id": str(missing_id), "type": AyahBreakerType.JUZ},
            format="json",
        )
        self.assert_status(response, status.HTTP_404_NOT_FOUND, "unknown ayah")
        self.assert_no_breaker_created(before, "unknown ayah")

    def test_ayah_from_unlinked_surah_returns_400_and_creates_no_row(self):
        """Surah is linked to a different rasm ol mushaf, not this takhtit's."""
        before = AyahBreaker.objects.count()
        self.assertFalse(
            self.foreign_ayah.surah.rom_surahs_surah.filter(
                rasm_ol_mushaf_id=self.takhtit.rasm_ol_mushaf_id
            ).exists()
        )
        self.assertTrue(
            self.foreign_ayah.surah.rom_surahs_surah.filter(
                rasm_ol_mushaf_id=self.other_mushaf.id
            ).exists()
        )
        response = self.client.post(
            self.endpoint(),
            self.payload(self.foreign_ayah, AyahBreakerType.HIZB),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "unlinked surah")
        self.assert_no_breaker_created(before, "unlinked surah")

    def test_json_and_form_bodies_create_a_breaker(self):
        cases = (
            ("json", AyahBreakerType.PAGE, "json"),
            ("multipart", AyahBreakerType.JUZ, "multipart"),
            ("urlencoded", AyahBreakerType.HIZB, "urlencoded"),
        )
        for label, breaker_type, encoding in cases:
            with self.subTest(encoding=label):
                before = AyahBreaker.objects.count()
                body = self.payload(self.ayah, breaker_type)
                if encoding == "urlencoded":
                    response = self.client.generic(
                        "POST",
                        self.endpoint(),
                        urlencode(body),
                        content_type="application/x-www-form-urlencoded",
                    )
                else:
                    response = self.client.post(
                        self.endpoint(),
                        body,
                        format=encoding,
                    )
                self.assertEqual(AyahBreaker.objects.count(), before + 1)
                self.assert_saved_row(response, self.ayah, breaker_type)

    def test_anonymous_post_is_rejected_and_creates_no_row(self):
        self.client.force_authenticate(user=None)
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            self.payload(self.ayah),
            format="json",
        )
        self.assert_status(response, status.HTTP_401_UNAUTHORIZED, "anonymous")
        self.assert_no_breaker_created(before, "anonymous")

    def test_authenticated_user_without_add_takhtit_cannot_create(self):
        self.client.force_authenticate(user=self.reader)
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            self.payload(self.ayah),
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "no add_takhtit")
        self.assert_no_breaker_created(before, "no add_takhtit")

    def test_non_creator_with_add_takhtit_cannot_create(self):
        stranger = grant(create_user("breaker-stranger"), "takhtit", "add")
        self.assertNotEqual(stranger.id, self.takhtit.creator_id)
        self.client.force_authenticate(user=stranger)
        before = AyahBreaker.objects.count()
        response = self.client.post(
            self.endpoint(),
            self.payload(self.ayah),
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "non-creator")
        self.assert_no_breaker_created(before, "non-creator")
