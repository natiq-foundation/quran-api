"""Recitation lists default to the mushaf's primary transmission.

``GET /recitations/`` returns the primary transmission unless
``?transmission=<slug-or-uuid>`` selects another one.
"""

from django.test import override_settings
from rest_framework import status

from quran.models import Recitation, Status
from quran.tests.utils import QuranAPITestCase, create_user, make_transmission, manuscript


def make_recitation(owner, transmission, recitation_type):
    return Recitation.objects.create(
        creator=owner,
        transmission=transmission,
        reciter_account=owner,
        recitation_type=recitation_type,
        status=Status.PUBLISHED,
    )


@override_settings(ALLOWED_HOSTS=["*"])
class RecitationPrimaryTransmissionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("rec-primary-owner")
        self.world = manuscript(self.owner, "hafs")
        self.primary = self.world.transmission
        self.other = make_transmission(self.owner, self.world.mushaf, "warsh")
        self.primary.refresh_from_db()
        self.other.refresh_from_db()
        self.primary_recitation = make_recitation(self.owner, self.primary, "murattal")
        self.other_recitation = make_recitation(self.owner, self.other, "mujawwad")

    def listed_ids(self, **params):
        query = {"rasm_ol_mushaf": self.world.mushaf.slug, **params}
        response = self.client.get("/recitations/", query)
        self.assert_status(response, status.HTTP_200_OK, "list")
        return [item["id"] for item in response.data]

    def test_list_defaults_to_the_primary_transmission(self):
        self.assertTrue(self.primary.is_primary)
        self.assertFalse(self.other.is_primary)
        self.assertEqual(self.listed_ids(), [str(self.primary_recitation.id)])

    def test_list_accepts_transmission_slug_or_uuid(self):
        by_slug = self.listed_ids(transmission=self.other.slug)
        self.assertEqual(by_slug, [str(self.other_recitation.id)])
        by_uuid = self.listed_ids(transmission=str(self.other.id))
        self.assertEqual(by_uuid, [str(self.other_recitation.id)])
        primary_by_slug = self.listed_ids(transmission=self.primary.slug)
        self.assertEqual(primary_by_slug, [str(self.primary_recitation.id)])
