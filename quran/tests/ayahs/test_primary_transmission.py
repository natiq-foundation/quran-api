"""Ayah text defaults to the mushaf's primary transmission.

Ayah list and retrieve use the primary transmission unless
``?transmission=<slug-or-uuid>`` selects another one.
"""

from django.test import override_settings
from rest_framework import status

from quran.models import Word, WordText
from quran.tests.utils import QuranAPITestCase, create_user, make_transmission, manuscript


def add_texts(owner, ayah, primary, other, *, primary_text, other_text):
    word = Word.objects.create(creator=owner, ayah=ayah)
    # Store the non-primary text first so an unfiltered surface would not
    # accidentally match the primary reading.
    WordText.objects.create(
        creator=owner, word=word, transmission=other, text=other_text
    )
    WordText.objects.create(
        creator=owner, word=word, transmission=primary, text=primary_text
    )
    ayah.save()
    ayah.refresh_from_db()
    return word


@override_settings(ALLOWED_HOSTS=["*"])
class AyahPrimaryTransmissionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("ayah-primary-owner")
        self.world = manuscript(self.owner, "hafs", ayah_count=1)
        self.primary = self.world.transmission
        self.other = make_transmission(self.owner, self.world.mushaf, "warsh")
        self.word = add_texts(
            self.owner,
            self.world.ayah,
            self.primary,
            self.other,
            primary_text="primary-ayah",
            other_text="other-ayah",
        )

    def params(self, **extra):
        return {"rasm_ol_mushaf": self.world.mushaf.slug, **extra}

    def test_retrieve_defaults_to_the_primary_transmission(self):
        response = self.client.get(
            f"/ayahs/{self.world.ayah.id}/",
            self.params(),
        )
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(response.data["text"], "primary-ayah")
        self.assertEqual(
            [item["text"] for item in response.data["words"][0]["texts"]],
            ["primary-ayah"],
        )

    def test_retrieve_accepts_transmission_slug_or_uuid(self):
        by_slug = self.client.get(
            f"/ayahs/{self.world.ayah.id}/",
            self.params(transmission=self.other.slug),
        )
        self.assert_status(by_slug, status.HTTP_200_OK, "slug")
        self.assertEqual(by_slug.data["text"], "other-ayah")
        by_uuid = self.client.get(
            f"/ayahs/{self.world.ayah.id}/",
            self.params(transmission=str(self.other.id)),
        )
        self.assert_status(by_uuid, status.HTTP_200_OK, "uuid")
        self.assertEqual(by_uuid.data["text"], "other-ayah")

    def test_list_defaults_to_the_primary_transmission(self):
        response = self.client.get(
            "/ayahs/",
            self.params(surah_id=str(self.world.surah.id)),
        )
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertEqual(response.data[0]["text"], "primary-ayah")

    def test_list_accepts_transmission_slug_or_uuid(self):
        by_slug = self.client.get(
            "/ayahs/",
            self.params(surah_id=str(self.world.surah.id), transmission=self.other.slug),
        )
        self.assert_status(by_slug, status.HTTP_200_OK, "slug")
        self.assertEqual(by_slug.data[0]["text"], "other-ayah")
        by_uuid = self.client.get(
            "/ayahs/",
            self.params(
                surah_id=str(self.world.surah.id),
                transmission=str(self.other.id),
            ),
        )
        self.assert_status(by_uuid, status.HTTP_200_OK, "uuid")
        self.assertEqual(by_uuid.data[0]["text"], "other-ayah")
