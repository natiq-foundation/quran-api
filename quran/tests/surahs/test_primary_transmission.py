"""Surah ayah text defaults to the mushaf's primary transmission.

Surah retrieve uses the primary transmission unless
``?transmission=<slug-or-uuid>`` selects another one.
"""

from django.test import override_settings
from rest_framework import status

from quran.models import Word, WordText
from quran.tests.utils import QuranAPITestCase, create_user, make_transmission, manuscript


@override_settings(ALLOWED_HOSTS=["*"])
class SurahPrimaryTransmissionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("surah-primary-owner")
        self.world = manuscript(self.owner, "hafs", ayah_count=1)
        self.primary = self.world.transmission
        self.other = make_transmission(self.owner, self.world.mushaf, "warsh")
        word = Word.objects.create(creator=self.owner, ayah=self.world.ayah)
        WordText.objects.create(
            creator=self.owner,
            word=word,
            transmission=self.other,
            text="other-surah",
        )
        WordText.objects.create(
            creator=self.owner,
            word=word,
            transmission=self.primary,
            text="primary-surah",
        )
        self.world.ayah.save()
        self.world.ayah.refresh_from_db()

    def params(self, **extra):
        return {"rasm_ol_mushaf": self.world.mushaf.slug, **extra}

    def test_retrieve_defaults_to_the_primary_transmission(self):
        response = self.client.get(
            f"/surahs/{self.world.surah.id}/",
            self.params(),
        )
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(response.data["ayahs"][0]["text"], "primary-surah")

    def test_retrieve_accepts_transmission_slug_or_uuid(self):
        by_slug = self.client.get(
            f"/surahs/{self.world.surah.id}/",
            self.params(transmission=self.other.slug),
        )
        self.assert_status(by_slug, status.HTTP_200_OK, "slug")
        self.assertEqual(by_slug.data["ayahs"][0]["text"], "other-surah")
        by_uuid = self.client.get(
            f"/surahs/{self.world.surah.id}/",
            self.params(transmission=str(self.other.id)),
        )
        self.assert_status(by_uuid, status.HTTP_200_OK, "uuid")
        self.assertEqual(by_uuid.data["ayahs"][0]["text"], "other-surah")
