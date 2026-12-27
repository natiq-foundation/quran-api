"""Word text defaults to the mushaf's primary transmission.

Word list and retrieve use the primary transmission unless
``?transmission=<slug-or-uuid>`` selects another one.
"""

from django.test import override_settings
from rest_framework import status

from quran.models import Word, WordText
from quran.tests.utils import QuranAPITestCase, create_user, make_transmission, manuscript


@override_settings(ALLOWED_HOSTS=["*"])
class WordPrimaryTransmissionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("word-primary-owner")
        self.world = manuscript(self.owner, "hafs", ayah_count=1)
        self.primary = self.world.transmission
        self.other = make_transmission(self.owner, self.world.mushaf, "warsh")
        self.word = Word.objects.create(creator=self.owner, ayah=self.world.ayah)
        WordText.objects.create(
            creator=self.owner,
            word=self.word,
            transmission=self.other,
            text="other-word",
        )
        WordText.objects.create(
            creator=self.owner,
            word=self.word,
            transmission=self.primary,
            text="primary-word",
        )

    def params(self, **extra):
        return {"rasm_ol_mushaf": self.world.mushaf.slug, **extra}

    def texts(self, payload):
        return [item["text"] for item in payload["texts"]]

    def test_retrieve_defaults_to_the_primary_transmission(self):
        response = self.client.get(f"/words/{self.word.id}/", self.params())
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(self.texts(response.data), ["primary-word"])

    def test_retrieve_accepts_transmission_slug_or_uuid(self):
        by_slug = self.client.get(
            f"/words/{self.word.id}/",
            self.params(transmission=self.other.slug),
        )
        self.assert_status(by_slug, status.HTTP_200_OK, "slug")
        self.assertEqual(self.texts(by_slug.data), ["other-word"])
        by_uuid = self.client.get(
            f"/words/{self.word.id}/",
            self.params(transmission=str(self.other.id)),
        )
        self.assert_status(by_uuid, status.HTTP_200_OK, "uuid")
        self.assertEqual(self.texts(by_uuid.data), ["other-word"])

    def test_list_defaults_to_the_primary_transmission(self):
        response = self.client.get(
            "/words/",
            self.params(ayah_id=str(self.world.ayah.id)),
        )
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertEqual(self.texts(response.data[0]), ["primary-word"])

    def test_list_accepts_transmission_slug_or_uuid(self):
        by_slug = self.client.get(
            "/words/",
            self.params(ayah_id=str(self.world.ayah.id), transmission=self.other.slug),
        )
        self.assert_status(by_slug, status.HTTP_200_OK, "slug")
        self.assertEqual(self.texts(by_slug.data[0]), ["other-word"])
        by_uuid = self.client.get(
            "/words/",
            self.params(
                ayah_id=str(self.world.ayah.id),
                transmission=str(self.other.id),
            ),
        )
        self.assert_status(by_uuid, status.HTTP_200_OK, "uuid")
        self.assertEqual(self.texts(by_uuid.data[0]), ["other-word"])
