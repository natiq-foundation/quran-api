"""Scope and permission coverage for a mushaf transmission detail route.

The route is ``/mushafs/<mushaf_id>/transmissions/<transmission_id>/``.
It accepts GET, POST, and DELETE. PUT and PATCH are not supported and
return 405. The handler loads the transmission by both ids.
``get_object()`` still applies ``IsCreatorOrReadOnly`` to the mushaf in
the URL. POST and DELETE require ``quran.change_rasmolmushaf``.
"""

from datetime import time, timedelta
import uuid

from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase
from types import SimpleNamespace

from core.models import File
from quran.models import (
    Ayah,
    AyahTranslation,
    Provenance,
    RasmOlMushaf,
    Recitation,
    RecitationSurah,
    RecitationSurahTimestamp,
    Status,
    Surah,
    Translation,
    Transmission,
    Word,
    WordText,
)
from quran.tests.utils import ANONYMOUS_WRITE_STATUSES, create_user, grant, unique


def transmission_url(mushaf, transmission):
    return f"/mushafs/{mushaf.id}/transmissions/{transmission.id}/"


def related_counts(edition):
    transmission = edition.transmission
    return {
        "word_texts": WordText.objects.filter(transmission=transmission).count(),
        "translations": Translation.objects.filter(transmission=transmission).count(),
        "recitations": Recitation.objects.filter(transmission=transmission).count(),
    }


def build_edition(owner, surah, ayah, *, language, label):
    """One published mushaf and the rows a transmission delete can cascade."""
    mushaf = RasmOlMushaf.objects.create(
        creator=owner,
        slug=unique(label),
        name=label,
        status=Status.PUBLISHED,
    )
    provenance = Provenance.objects.create(
        creator=owner, account=owner, role="narrator"
    )
    transmission = Transmission.objects.create(
        creator=owner,
        rasm_ol_mushaf=mushaf,
        slug=unique(label),
        name=f"{label} transmission",
        provenances=provenance,
    )
    word = Word.objects.create(creator=owner, ayah=ayah)
    word_text = WordText.objects.create(
        creator=owner,
        word=word,
        transmission=transmission,
        text=label,
    )
    translation = Translation.objects.create(
        creator=owner,
        transmission=transmission,
        translator=owner,
        language=language,
        status=Status.PUBLISHED,
        source=f"{label} source",
    )
    ayah_translation = AyahTranslation.objects.create(
        creator=owner,
        translation=translation,
        ayah=ayah,
        text=f"{label} ayah",
    )
    recitation = Recitation.objects.create(
        creator=owner,
        transmission=transmission,
        reciter_account=owner,
        recitation_type="murattal",
        status=Status.PUBLISHED,
    )
    audio = File.objects.create(
        format="mp3",
        size=128,
        s3_uuid=uuid.uuid4(),
        upload_name=f"{label}.mp3",
        uploader=owner,
    )
    recitation_surah = RecitationSurah.objects.create(
        recitation=recitation,
        surah=surah,
        file=audio,
        duration=timedelta(seconds=12),
    )
    timestamp = RecitationSurahTimestamp.objects.create(
        recitation_surah=recitation_surah,
        start_time=time(0, 0, 1),
        word=word,
    )
    return SimpleNamespace(
        mushaf=mushaf,
        provenance=provenance,
        transmission=transmission,
        word=word,
        word_text=word_text,
        translation=translation,
        ayah_translation=ayah_translation,
        recitation=recitation,
        audio=audio,
        recitation_surah=recitation_surah,
        timestamp=timestamp,
    )


ONE_OF_EACH = {"word_texts": 1, "translations": 1, "recitations": 1}

# POST and DELETE reach get_object(), where IsCreatorOrReadOnly returns 403.
# PUT and PATCH are not supported on this route, so they return 405.
NON_CREATOR_WRITE_STATUS = {
    "post": status.HTTP_403_FORBIDDEN,
    "put": status.HTTP_405_METHOD_NOT_ALLOWED,
    "patch": status.HTTP_405_METHOD_NOT_ALLOWED,
    "delete": status.HTTP_403_FORBIDDEN,
}


@override_settings(ALLOWED_HOSTS=["*"])
class TransmissionScopeTests(APITestCase):
    def setUp(self):
        self.owner = create_user("owner")
        self.other = create_user("other")
        self.surah = Surah.objects.create(
            creator=self.owner,
            number=1,
            period="makki",
            has_bismillah=True,
        )
        # Ayah.save() calls calculate_length() whenever `self.pk` is set. With a
        # database-generated uuidv7 primary key that check is true before INSERT,
        # so objects.create() raises. bulk_create skips save().
        Ayah.objects.bulk_create(
            [Ayah(creator=self.owner, surah=self.surah, number=1, sajdah="none")]
        )
        self.ayah = Ayah.objects.get(surah=self.surah, number=1)
        self.victim = build_edition(
            self.owner,
            self.surah,
            self.ayah,
            language="en",
            label="victim",
        )
        self.url_edition = build_edition(
            self.other,
            self.surah,
            self.ayah,
            language="fa",
            label="url",
        )

    def write(self, method, mushaf, transmission):
        url = transmission_url(mushaf, transmission)
        if method == "delete":
            return self.client.delete(url)
        return getattr(self.client, method)(
            url,
            {
                "slug": unique("write"),
                "name": "Rewritten transmission",
                "provenances": None,
            },
            format="json",
        )

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"{action} returned {response.status_code}: {response.content!r}",
        )

    def assert_edition_intact(self, edition):
        self.assertTrue(
            Transmission.objects.filter(pk=edition.transmission.pk).exists()
        )
        self.assertTrue(WordText.objects.filter(pk=edition.word_text.pk).exists())
        self.assertTrue(Translation.objects.filter(pk=edition.translation.pk).exists())
        self.assertTrue(Recitation.objects.filter(pk=edition.recitation.pk).exists())
        self.assertEqual(related_counts(edition), ONE_OF_EACH)

    def test_get_through_another_mushaf_returns_404(self):
        callers = (
            ("anonymous", None),
            ("url mushaf creator", self.other),
        )
        for label, user in callers:
            with self.subTest(caller=label):
                self.client.force_authenticate(user=user)
                owned = self.client.get(
                    transmission_url(self.victim.mushaf, self.victim.transmission)
                )
                self.assert_status(owned, status.HTTP_200_OK, "get owning mushaf")
                self.assertEqual(
                    str(owned.data["id"]),
                    str(self.victim.transmission.id),
                )
                crossed = self.client.get(
                    transmission_url(self.url_edition.mushaf, self.victim.transmission)
                )
                self.assert_status(crossed, status.HTTP_404_NOT_FOUND, "get")
                self.assert_edition_intact(self.victim)
                self.assert_edition_intact(self.url_edition)

    def test_post_and_delete_through_another_mushaf_return_404(self):
        editor = grant(self.other, "rasmolmushaf", "change")
        self.client.force_authenticate(user=editor)
        for method in ("post", "delete"):
            with self.subTest(method=method):
                response = self.write(
                    method, self.url_edition.mushaf, self.victim.transmission
                )
                self.assert_edition_intact(self.victim)
                self.assert_edition_intact(self.url_edition)
                self.assert_status(response, status.HTTP_404_NOT_FOUND, method)
        self.assertEqual(Transmission.objects.count(), 2)

    def test_put_and_patch_are_not_allowed(self):
        editor = grant(self.other, "rasmolmushaf", "change")
        self.client.force_authenticate(user=editor)
        for method in ("put", "patch"):
            with self.subTest(method=method):
                response = self.write(
                    method, self.url_edition.mushaf, self.victim.transmission
                )
                self.assert_edition_intact(self.victim)
                self.assert_edition_intact(self.url_edition)
                self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, method)
        self.assertTrue(
            Transmission.objects.filter(pk=self.victim.transmission.pk).exists()
        )
        self.assertEqual(Transmission.objects.count(), 2)

    def test_creator_with_change_permission_can_delete(self):
        editor = grant(self.owner, "rasmolmushaf", "change")
        self.client.force_authenticate(user=editor)
        response = self.write("delete", self.victim.mushaf, self.victim.transmission)
        self.assert_status(response, status.HTTP_200_OK, "delete")
        self.assertEqual(response.data, {"status": "Deleted"})

        cascaded = (
            self.victim.transmission,
            self.victim.word_text,
            self.victim.translation,
            self.victim.ayah_translation,
            self.victim.recitation,
            self.victim.recitation_surah,
            self.victim.timestamp,
        )
        for obj in cascaded:
            self.assertFalse(
                type(obj).objects.filter(pk=obj.pk).exists(),
                f"{type(obj).__name__} {obj.pk} still exists",
            )

        kept = (
            self.victim.mushaf,
            self.victim.word,
            self.victim.provenance,
            self.victim.audio,
            self.surah,
            self.ayah,
            self.url_edition.mushaf,
            self.url_edition.transmission,
            self.url_edition.word,
            self.url_edition.word_text,
            self.url_edition.translation,
            self.url_edition.ayah_translation,
            self.url_edition.recitation,
            self.url_edition.recitation_surah,
            self.url_edition.timestamp,
            self.url_edition.provenance,
            self.url_edition.audio,
        )
        for obj in kept:
            self.assertTrue(
                type(obj).objects.filter(pk=obj.pk).exists(),
                f"{type(obj).__name__} {obj.pk} is missing",
            )
        self.assertEqual(related_counts(self.url_edition), ONE_OF_EACH)
        self.assertEqual(
            related_counts(self.victim),
            {"word_texts": 0, "translations": 0, "recitations": 0},
        )

    def test_writes_without_change_permission_return_403(self):
        callers = (
            ("creator", self.owner),
            (
                "creator with add and delete",
                grant(self.owner, "rasmolmushaf", "add", "delete"),
            ),
        )
        for label, user in callers:
            with self.subTest(caller=label):
                self.client.force_authenticate(user=user)
                for method in ("post", "put", "patch", "delete"):
                    with self.subTest(caller=label, method=method):
                        response = self.write(
                            method, self.victim.mushaf, self.victim.transmission
                        )
                        self.assert_status(response, status.HTTP_403_FORBIDDEN, method)
                        self.assert_edition_intact(self.victim)
                        self.assert_edition_intact(self.url_edition)

    def test_non_creator_with_change_permission_is_rejected(self):
        editor = grant(self.other, "rasmolmushaf", "change")
        self.client.force_authenticate(user=editor)
        for method, expected in NON_CREATOR_WRITE_STATUS.items():
            with self.subTest(method=method):
                response = self.write(
                    method, self.victim.mushaf, self.victim.transmission
                )
                self.assert_status(response, expected, method)
                self.assert_edition_intact(self.victim)
                self.assert_edition_intact(self.url_edition)
        self.assertEqual(Transmission.objects.count(), 2)

    def test_anonymous_can_get_published_transmission(self):
        response = self.client.get(
            transmission_url(self.victim.mushaf, self.victim.transmission)
        )
        self.assert_status(response, status.HTTP_200_OK, "get")
        self.assertEqual(str(response.data["id"]), str(self.victim.transmission.id))
        self.assertEqual(response.data["slug"], self.victim.transmission.slug)
        self.assertEqual(response.data["name"], self.victim.transmission.name)

    def test_anonymous_writes_are_rejected(self):
        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                response = self.write(
                    method, self.victim.mushaf, self.victim.transmission
                )
                self.assertIn(
                    response.status_code,
                    ANONYMOUS_WRITE_STATUSES,
                    f"anonymous {method} returned {response.status_code}: "
                    f"{response.content!r}",
                )
                self.assert_edition_intact(self.victim)
                self.assert_edition_intact(self.url_edition)
        self.assertEqual(Transmission.objects.count(), 2)
