"""Translation lists default to the mushaf's primary transmission.

``GET /translations/`` returns the primary transmission unless
``?transmission=<slug-or-uuid>`` selects another one.
"""

from django.test import override_settings
from rest_framework import status

from quran.models import Status, Translation
from quran.tests.utils import QuranAPITestCase, create_user, make_transmission, manuscript


def make_translation(owner, translator, transmission, source):
    return Translation.objects.create(
        creator=owner,
        transmission=transmission,
        translator=translator,
        language="en",
        status=Status.PUBLISHED,
        source=source,
    )


@override_settings(ALLOWED_HOSTS=["*"])
class TranslationPrimaryTransmissionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("tr-primary-owner")
        self.other_translator = create_user("tr-primary-other")
        self.world = manuscript(self.owner, "hafs")
        self.primary = self.world.transmission
        self.other = make_transmission(self.owner, self.world.mushaf, "warsh")
        self.primary.refresh_from_db()
        self.other.refresh_from_db()
        self.primary_translation = make_translation(
            self.owner, self.owner, self.primary, "Primary English"
        )
        self.other_translation = make_translation(
            self.owner, self.other_translator, self.other, "Other English"
        )

    def listed_ids(self, **params):
        query = {"rasm_ol_mushaf": self.world.mushaf.slug, **params}
        response = self.client.get("/translations/", query)
        self.assert_status(response, status.HTTP_200_OK, "list")
        return [item["id"] for item in response.data]

    def test_list_defaults_to_the_primary_transmission(self):
        self.assertTrue(self.primary.is_primary)
        self.assertFalse(self.other.is_primary)
        self.assertEqual(self.listed_ids(), [str(self.primary_translation.id)])

    def test_list_accepts_transmission_slug_or_uuid(self):
        by_slug = self.listed_ids(transmission=self.other.slug)
        self.assertEqual(by_slug, [str(self.other_translation.id)])
        by_uuid = self.listed_ids(transmission=str(self.other.id))
        self.assertEqual(by_uuid, [str(self.other_translation.id)])
        primary_by_slug = self.listed_ids(transmission=self.primary.slug)
        self.assertEqual(primary_by_slug, [str(self.primary_translation.id)])
