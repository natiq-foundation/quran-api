"""Completeness checks when a mushaf or recitation moves to pending review.

Both resources accept PUT and PATCH. The creator must hold the matching
``change`` permission. ``LimitedFieldEditPermission`` still blocks non-staff
users from setting ``published``; these cases use draft and pending review.

A mushaf can move to pending review only when a surah linked through
``RomSurahs`` has at least one ayah. Otherwise the update returns 400
(``Mushaf is empty: it has no ayahs.``) and the row stays unchanged.
Translation rows are not part of that check.

A recitation can move to pending review only when every surah of
``transmission.rasm_ol_mushaf`` has a ``RecitationSurah`` track. Otherwise
the update returns 400 (``Recitation is incomplete: X of Y surahs have audio.``).
Surahs and tracks that belong to another mushaf are outside that count.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from datetime import timedelta
import uuid

from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from core.models import File
from quran.models import (
    Ayah,
    AyahTranslation,
    RasmOlMushaf,
    Recitation,
    RecitationSurah,
    RomSurahs,
    Status,
    Surah,
    Translation,
    Transmission,
)
from quran.tests.utils import create_user, grant, unique

EMPTY_MUSHAF = "Mushaf is empty: it has no ayahs."
METHODS = ("put", "patch")


def incomplete_recitation(have, total):
    return f"Recitation is incomplete: {have} of {total} surahs have audio."


@override_settings(ALLOWED_HOSTS=["*"])
class PendingReviewCheckTests(APITestCase):
    def setUp(self):
        self.client.raise_request_exception = False
        editor = create_user(unique("editor"))
        editor = grant(editor, "rasmolmushaf", "change")
        editor = grant(editor, "recitation", "change")
        self.editor = editor
        self.client.force_authenticate(user=editor)

    def write(self, method, url, payload):
        return getattr(self.client, method)(url, payload, format="json")

    def assert_http(self, response, expected, action, instance):
        instance.refresh_from_db()
        self.assertNotEqual(
            response.status_code,
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"{action} returned 500: {response.content!r}; db status={instance.status}",
        )
        self.assertEqual(
            response.status_code,
            expected,
            f"{action} returned {response.status_code}: {response.content!r}; "
            f"db status={instance.status}",
        )

    def assert_detail(self, response, expected):
        self.assertEqual(response.data["detail"], expected)

    def make_mushaf(self, label="hafs"):
        return RasmOlMushaf.objects.create(
            creator=self.editor,
            slug=unique(label),
            name=label,
            status=Status.DRAFT,
        )

    def make_surah(self, number):
        return Surah.objects.create(
            creator=self.editor,
            number=number,
            period="makki",
            has_bismillah=True,
        )

    def link_surah(self, mushaf, surah, order):
        return RomSurahs.objects.create(
            creator=self.editor,
            rasm_ol_mushaf=mushaf,
            surah=surah,
            order=order,
        )

    def make_ayah(self, surah, number):
        return Ayah.objects.create(
            creator=self.editor,
            surah=surah,
            number=number,
            sajdah="none",
        )

    def make_transmission(self, mushaf):
        return Transmission.objects.create(
            creator=self.editor,
            rasm_ol_mushaf=mushaf,
            slug=unique("transmission"),
            name=f"{mushaf.name} transmission",
        )

    def make_recitation(self, transmission):
        return Recitation.objects.create(
            creator=self.editor,
            transmission=transmission,
            reciter_account=self.editor,
            recitation_type="murattal",
            status=Status.DRAFT,
        )

    def make_track(self, recitation, surah):
        audio = File.objects.create(
            format="mp3",
            size=1024,
            s3_uuid=uuid.uuid4(),
            upload_name=f"surah-{surah.number}.mp3",
            uploader=self.editor,
        )
        return RecitationSurah.objects.create(
            recitation=recitation,
            surah=surah,
            file=audio,
            duration=timedelta(seconds=10 + surah.number),
        )

    def mushaf_body(self, mushaf, status_value, method, name=None):
        body = {"status": status_value}
        if name is not None:
            body["name"] = name
        if method == "put":
            body["slug"] = mushaf.slug
            body.setdefault("name", mushaf.name)
        return body

    def recitation_body(self, recitation, status_value, method, location=None):
        body = {"status": status_value}
        if location is not None:
            body["recitation_location"] = location
        if method == "put":
            body["transmission"] = str(recitation.transmission_id)
            body["reciter_account"] = str(recitation.reciter_account_id)
            body["recitation_type"] = recitation.recitation_type
        return body

    def update_mushaf(self, mushaf, status_value, method, name=None):
        return self.write(
            method,
            f"/mushafs/{mushaf.id}/",
            self.mushaf_body(mushaf, status_value, method, name),
        )

    def update_recitation(self, recitation, status_value, method, location=None):
        return self.write(
            method,
            f"/recitations/{recitation.id}/",
            self.recitation_body(recitation, status_value, method, location),
        )

    def test_mushaf_without_ayahs_cannot_move_to_pending_review(self):
        shapes = (
            "no surahs",
            "linked surah without ayahs",
            "ayahs on a surah that is not linked",
        )
        for method in METHODS:
            for shape in shapes:
                with self.subTest(method=method, shape=shape):
                    mushaf = self.make_mushaf()
                    if shape == "linked surah without ayahs":
                        surah = self.make_surah(1)
                        self.link_surah(mushaf, surah, 1)
                    elif shape == "ayahs on a surah that is not linked":
                        loose = self.make_surah(2)
                        self.make_ayah(loose, 1)
                        self.make_ayah(loose, 2)
                    rejected_name = f"rejected-{method}"
                    response = self.update_mushaf(
                        mushaf,
                        Status.PENDING_REVIEW,
                        method,
                        name=rejected_name,
                    )
                    self.assert_http(
                        response,
                        status.HTTP_400_BAD_REQUEST,
                        f"mushaf {method} {shape}",
                        mushaf,
                    )
                    self.assert_detail(response, EMPTY_MUSHAF)
                    mushaf.refresh_from_db()
                    self.assertEqual(mushaf.status, Status.DRAFT)
                    self.assertNotEqual(mushaf.name, rejected_name)

    def test_mushaf_with_ayahs_and_no_translations_moves_to_pending_review(self):
        for method in METHODS:
            with self.subTest(method=method):
                mushaf = self.make_mushaf()
                surah = self.make_surah(1)
                self.link_surah(mushaf, surah, 1)
                self.make_ayah(surah, 1)
                self.make_ayah(surah, 2)
                self.assertFalse(
                    Translation.objects.filter(
                        transmission__rasm_ol_mushaf=mushaf
                    ).exists()
                )
                response = self.update_mushaf(mushaf, Status.PENDING_REVIEW, method)
                self.assert_http(
                    response,
                    status.HTTP_200_OK,
                    f"mushaf {method} with ayahs and no translations",
                    mushaf,
                )
                self.assertEqual(response.data["status"], Status.PENDING_REVIEW)
                mushaf.refresh_from_db()
                self.assertEqual(mushaf.status, Status.PENDING_REVIEW)

    def test_mushaf_with_ayahs_and_several_translations_moves_to_pending_review(self):
        for method in METHODS:
            with self.subTest(method=method):
                mushaf = self.make_mushaf()
                first = self.make_surah(1)
                second = self.make_surah(2)
                self.link_surah(mushaf, first, 1)
                self.link_surah(mushaf, second, 2)
                translated = self.make_ayah(first, 1)
                self.make_ayah(first, 2)
                self.make_ayah(second, 1)
                transmission = self.make_transmission(mushaf)
                translator = create_user(unique("translator"))
                translations = [
                    Translation.objects.create(
                        creator=self.editor,
                        transmission=transmission,
                        translator=translator,
                        language=language,
                        status=Status.DRAFT,
                    )
                    for language in ("en", "fa", "ur")
                ]
                # One ayah is translated in each language. The other ayahs are
                # not, so translation coverage is incomplete.
                for translation in translations:
                    AyahTranslation.objects.create(
                        creator=self.editor,
                        translation=translation,
                        ayah=translated,
                        text="translated ayah",
                    )
                self.assertEqual(len(translations), 3)
                self.assertEqual(
                    AyahTranslation.objects.filter(
                        translation__in=translations
                    ).count(),
                    3,
                )
                self.assertEqual(
                    Ayah.objects.filter(surah__in=(first, second)).count(), 3
                )
                response = self.update_mushaf(mushaf, Status.PENDING_REVIEW, method)
                self.assert_http(
                    response,
                    status.HTTP_200_OK,
                    f"mushaf {method} with several translations",
                    mushaf,
                )
                self.assertEqual(response.data["status"], Status.PENDING_REVIEW)
                mushaf.refresh_from_db()
                self.assertEqual(mushaf.status, Status.PENDING_REVIEW)

    def test_recitation_with_every_surah_tracked_moves_to_pending_review(self):
        for method in METHODS:
            with self.subTest(method=method):
                mushaf = self.make_mushaf()
                surahs = []
                for number in (1, 2):
                    surah = self.make_surah(number)
                    self.link_surah(mushaf, surah, number)
                    surahs.append(surah)
                # A surah of another mushaf, with no track for this recitation,
                # must not be part of the count.
                other = self.make_mushaf("other")
                self.link_surah(other, self.make_surah(114), 1)
                recitation = self.make_recitation(self.make_transmission(mushaf))
                for surah in surahs:
                    self.make_track(recitation, surah)
                response = self.update_recitation(
                    recitation, Status.PENDING_REVIEW, method
                )
                self.assert_http(
                    response,
                    status.HTTP_200_OK,
                    f"recitation {method} with every surah tracked",
                    recitation,
                )
                self.assertEqual(response.data["status"], Status.PENDING_REVIEW)
                recitation.refresh_from_db()
                self.assertEqual(recitation.status, Status.PENDING_REVIEW)

    def test_recitation_missing_a_surah_track_cannot_move_to_pending_review(self):
        for method in METHODS:
            with self.subTest(method=method):
                mushaf = self.make_mushaf()
                recorded = self.make_surah(1)
                missing = self.make_surah(2)
                self.link_surah(mushaf, recorded, 1)
                self.link_surah(mushaf, missing, 2)
                other = self.make_mushaf("other")
                outside = self.make_surah(3)
                self.link_surah(other, outside, 1)
                recitation = self.make_recitation(self.make_transmission(mushaf))
                self.make_track(recitation, recorded)
                # Audio for a surah of another mushaf does not fill the gap.
                self.make_track(recitation, outside)
                rejected_location = f"rejected-{method}"
                response = self.update_recitation(
                    recitation,
                    Status.PENDING_REVIEW,
                    method,
                    location=rejected_location,
                )
                self.assert_http(
                    response,
                    status.HTTP_400_BAD_REQUEST,
                    f"recitation {method} missing a track",
                    recitation,
                )
                self.assert_detail(response, incomplete_recitation(1, 2))
                recitation.refresh_from_db()
                self.assertEqual(recitation.status, Status.DRAFT)
                self.assertNotEqual(recitation.recitation_location, rejected_location)

    def test_recitation_with_no_mushaf_surahs_cannot_move_to_pending_review(self):
        for method in METHODS:
            with self.subTest(method=method):
                mushaf = self.make_mushaf()
                other = self.make_mushaf("other")
                outside = self.make_surah(1)
                self.link_surah(other, outside, 1)
                recitation = self.make_recitation(self.make_transmission(mushaf))
                self.make_track(recitation, outside)
                response = self.update_recitation(
                    recitation, Status.PENDING_REVIEW, method
                )
                self.assert_http(
                    response,
                    status.HTTP_400_BAD_REQUEST,
                    f"recitation {method} with no mushaf surahs",
                    recitation,
                )
                self.assert_detail(response, incomplete_recitation(0, 0))
                recitation.refresh_from_db()
                self.assertEqual(recitation.status, Status.DRAFT)

    def test_other_status_updates_are_not_blocked(self):
        for method in METHODS:
            with self.subTest(resource="empty mushaf", method=method):
                mushaf = self.make_mushaf()
                self.link_surah(mushaf, self.make_surah(1), 1)
                response = self.update_mushaf(mushaf, Status.DRAFT, method)
                self.assert_http(
                    response,
                    status.HTTP_200_OK,
                    f"empty mushaf {method} draft",
                    mushaf,
                )
                mushaf.refresh_from_db()
                self.assertEqual(mushaf.status, Status.DRAFT)

            with self.subTest(resource="incomplete recitation", method=method):
                mushaf = self.make_mushaf()
                self.link_surah(mushaf, self.make_surah(1), 1)
                recitation = self.make_recitation(self.make_transmission(mushaf))
                response = self.update_recitation(recitation, Status.DRAFT, method)
                self.assert_http(
                    response,
                    status.HTTP_200_OK,
                    f"incomplete recitation {method} draft",
                    recitation,
                )
                recitation.refresh_from_db()
                self.assertEqual(recitation.status, Status.DRAFT)

        mushaf = self.make_mushaf()
        response = self.write(
            "patch",
            f"/mushafs/{mushaf.id}/",
            {"name": "Renamed draft"},
        )
        self.assert_http(response, status.HTTP_200_OK, "empty mushaf rename", mushaf)
        mushaf.refresh_from_db()
        self.assertEqual(mushaf.status, Status.DRAFT)
        self.assertEqual(mushaf.name, "Renamed draft")

        bare = self.make_mushaf()
        recitation = self.make_recitation(self.make_transmission(bare))
        response = self.write(
            "patch",
            f"/recitations/{recitation.id}/",
            {"recitation_location": "Medina"},
        )
        self.assert_http(
            response,
            status.HTTP_200_OK,
            "recitation location on a mushaf with no surahs",
            recitation,
        )
        recitation.refresh_from_db()
        self.assertEqual(recitation.status, Status.DRAFT)
        self.assertEqual(recitation.recitation_location, "Medina")
