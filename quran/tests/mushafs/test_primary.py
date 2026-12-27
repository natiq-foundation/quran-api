"""Primary-transmission constraint, save rules, and mushaf payloads.

The first transmission on a mushaf is promoted to primary. Saving a new
primary unsets the previous primary on that mushaf only. At most one
primary transmission may exist per mushaf. Mushaf list and retrieve
include each transmission's ``is_primary``.
"""

from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from rest_framework import status

from quran.models import RasmOlMushaf, Status, Transmission
from quran.tests.utils import (
    QuranAPITestCase,
    create_user,
    make_mushaf,
    make_transmission,
    unique,
)


class TransmissionPrimaryModelTests(TestCase):
    def setUp(self):
        self.owner = create_user("primary-model-owner")
        self.mushaf = make_mushaf(self.owner, "primary-model")
        self.other_mushaf = make_mushaf(self.owner, "primary-other")

    def test_first_transmission_is_promoted_to_primary(self):
        first = Transmission.objects.create(
            creator=self.owner,
            rasm_ol_mushaf=self.mushaf,
            slug=unique("first-tx"),
            name="First",
            is_primary=False,
        )
        first.refresh_from_db()
        self.assertTrue(first.is_primary)

    def test_later_transmission_is_not_promoted(self):
        make_transmission(self.owner, self.mushaf, "first")
        second = make_transmission(self.owner, self.mushaf, "second")
        second.refresh_from_db()
        self.assertFalse(second.is_primary)
        self.assertEqual(
            Transmission.objects.filter(
                rasm_ol_mushaf=self.mushaf, is_primary=True
            ).count(),
            1,
        )

    def test_saving_a_new_primary_unsets_the_previous_primary_on_the_same_mushaf(self):
        first = make_transmission(self.owner, self.mushaf, "first")
        second = make_transmission(self.owner, self.mushaf, "second")
        other = make_transmission(self.owner, self.other_mushaf, "other")
        first.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(first.is_primary)
        self.assertTrue(other.is_primary)

        second.is_primary = True
        second.save()

        first.refresh_from_db()
        second.refresh_from_db()
        other.refresh_from_db()
        self.assertFalse(first.is_primary)
        self.assertTrue(second.is_primary)
        self.assertTrue(other.is_primary)

    def test_unique_constraint_allows_only_one_primary_per_mushaf(self):
        first = make_transmission(self.owner, self.mushaf, "first")
        second = make_transmission(self.owner, self.mushaf, "second")
        other = make_transmission(self.owner, self.other_mushaf, "other")
        first.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(first.is_primary)
        self.assertTrue(other.is_primary)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Transmission.objects.filter(pk=second.pk).update(is_primary=True)

        first.refresh_from_db()
        second.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(first.is_primary)
        self.assertFalse(second.is_primary)
        self.assertTrue(other.is_primary)


@override_settings(ALLOWED_HOSTS=["*"])
class MushafTransmissionPrimaryPayloadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("primary-payload-owner")
        self.mushaf = make_mushaf(self.owner, "payload", status=Status.PUBLISHED)
        self.primary = make_transmission(self.owner, self.mushaf, "payload-primary")
        self.secondary = make_transmission(
            self.owner, self.mushaf, "payload-secondary"
        )
        self.primary.refresh_from_db()
        self.secondary.refresh_from_db()

    def transmissions_by_id(self, rows):
        return {str(item["id"]): item for item in rows}

    def test_retrieve_includes_transmissions_with_is_primary(self):
        response = self.client.get(f"/mushafs/{self.mushaf.id}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertIn("transmissions", response.data)
        rows = self.transmissions_by_id(response.data["transmissions"])
        self.assertEqual(set(rows), {str(self.primary.id), str(self.secondary.id)})
        self.assertTrue(rows[str(self.primary.id)]["is_primary"])
        self.assertFalse(rows[str(self.secondary.id)]["is_primary"])

    def test_list_includes_transmissions_with_is_primary(self):
        response = self.client.get("/mushafs/", {"search": self.mushaf.slug})
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertEqual(len(response.data), 1)
        self.assertIn("transmissions", response.data[0])
        rows = self.transmissions_by_id(response.data[0]["transmissions"])
        self.assertEqual(set(rows), {str(self.primary.id), str(self.secondary.id)})
        self.assertTrue(rows[str(self.primary.id)]["is_primary"])
        self.assertFalse(rows[str(self.secondary.id)]["is_primary"])

    def test_transmission_collection_includes_is_primary(self):
        response = self.client.get(f"/mushafs/{self.mushaf.id}/transmissions/")
        self.assert_status(response, status.HTTP_200_OK, "collection")
        rows = self.transmissions_by_id(response.data)
        self.assertTrue(rows[str(self.primary.id)]["is_primary"])
        self.assertFalse(rows[str(self.secondary.id)]["is_primary"])
