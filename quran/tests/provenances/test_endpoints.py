"""HTTP coverage for provenance chains.

Write permissions for the viewset live in ``quran.tests.permissions``. The list
queryset only returns a root provenance that already has a child.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from quran.models import Provenance
from quran.tests.utils import create_user
from quran.tests.utils import QuranAPITestCase, editor


def chain(owner, *roles):
    """Root-first chain. ``roles[0]`` is the listable root."""
    nodes = []
    child = None
    for role in reversed(roles):
        child = Provenance.objects.create(
            creator=owner,
            account=owner,
            role=role,
            child_provenance=child,
        )
        nodes.append(child)
    nodes.reverse()
    return nodes


@override_settings(ALLOWED_HOSTS=["*"])
class ProvenanceReadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("prov-reader")
        self.root, self.child = chain(self.owner, "teacher", "student")
        self.leaf = Provenance.objects.create(
            creator=self.owner, account=self.owner, role="orphan-leaf"
        )
        now = timezone.now()
        Provenance.objects.filter(pk=self.root.pk).update(created_at=now - timedelta(days=1))

    def test_list_returns_only_roots_with_children_and_nests_the_recipient(self):
        response = self.client.get("/provenances/")
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertEqual([item["id"] for item in response.data], [str(self.root.id)])
        row = response.data[0]
        self.assertEqual(row["role"], "teacher")
        self.assertEqual(str(row["account"]["id"]), str(self.owner.id))
        self.assertEqual(row["account"]["display_name"], self.owner.display_name)
        self.assertNotIn("id", row["recipient"])
        self.assertEqual(row["recipient"]["role"], "student")
        self.assertIsNone(row["recipient"]["recipient"])

    def test_childless_and_non_root_rows_are_not_retrievable(self):
        child = self.client.get(f"/provenances/{self.child.id}/")
        self.assert_status(child, status.HTTP_404_NOT_FOUND, "child")
        leaf = self.client.get(f"/provenances/{self.leaf.id}/")
        self.assert_status(leaf, status.HTTP_404_NOT_FOUND, "leaf")
        missing = self.client.get(f"/provenances/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/provenances/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")

    def test_search_and_ordering(self):
        other_root, _other_child = chain(self.owner, "narrator", "pupil")
        found = self.client.get("/provenances/", {"search": "narrator"})
        self.assert_status(found, status.HTTP_200_OK, "search")
        self.assertEqual([item["id"] for item in found.data], [str(other_root.id)])
        ordered = self.client.get("/provenances/", {"ordering": "created_at"})
        self.assert_status(ordered, status.HTTP_200_OK, "ordering")
        self.assertEqual(ordered.data[0]["id"], str(self.root.id))
        page = self.client.get("/provenances/", {"limit": 1, "offset": 1, "ordering": "created_at"})
        self.assert_status(page, status.HTTP_200_OK, "page")
        self.assertEqual(len(page.data), 1)
        self.assertNotEqual(page.data[0]["id"], str(self.root.id))


@override_settings(ALLOWED_HOSTS=["*"])
class ProvenanceWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor(
            "prov-owner",
            ("provenance", "add"),
            ("provenance", "change"),
            ("provenance", "delete"),
        )
        self.student = create_user("prov-student")
        self.auth(self.owner)

    def test_create_without_recipient_persists_and_can_be_read_back(self):
        before = Provenance.objects.count()
        response = self.client.post(
            "/provenances/",
            {"account_id": str(self.owner.id), "role": "narrator"},
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        self.assertEqual(Provenance.objects.count(), before + 1)
        saved = Provenance.objects.get(pk=response.data["id"])
        self.assertEqual(saved.role, "narrator")
        self.assertEqual(saved.creator_id, self.owner.id)
        self.assertEqual(saved.account_id, self.owner.id)
        self.assertIsNone(saved.child_provenance_id)
        self.assertEqual(response.data["role"], "narrator")
        # The viewset queryset is only a root that already has a child, so a
        # childless row is stored and then hidden from retrieve and list.
        fetched = self.client.get(f"/provenances/{saved.id}/")
        self.assert_status(fetched, status.HTTP_404_NOT_FOUND, "retrieve created")
        listed = self.client.get("/provenances/")
        self.assertNotIn(str(saved.id), [item["id"] for item in listed.data])

    def test_create_chain_returns_the_root_and_links_the_recipient(self):
        response = self.client.post(
            "/provenances/",
            {
                "account_id": str(self.owner.id),
                "role": "teacher",
                "recipient": {
                    "account_id": str(self.student.id),
                    "role": "student",
                    "recipient": None,
                },
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "chain")
        self.assertEqual(response.data["role"], "teacher")
        self.assertEqual(response.data["recipient"]["role"], "student")
        root = Provenance.objects.get(pk=response.data["id"])
        self.assertEqual(root.role, "teacher")
        self.assertEqual(root.account_id, self.owner.id)
        self.assertEqual(root.child_provenance.role, "student")
        self.assertEqual(root.child_provenance.account_id, self.student.id)
        self.assertEqual(root.child_provenance.creator_id, self.owner.id)
        self.assertIsNone(root.child_provenance.child_provenance_id)

    def test_role_length_boundary(self):
        ok = self.client.post(
            "/provenances/",
            {"account_id": str(self.owner.id), "role": "r" * 255},
            format="json",
        )
        self.assert_status(ok, status.HTTP_201_CREATED, "role 255")
        before = Provenance.objects.count()
        too_long = self.client.post(
            "/provenances/",
            {"account_id": str(self.owner.id), "role": "r" * 256},
            format="json",
        )
        self.assert_status(too_long, status.HTTP_400_BAD_REQUEST, "role 256")
        self.assertEqual(Provenance.objects.count(), before)

    def test_unknown_account_and_missing_fields_create_nothing(self):
        before = Provenance.objects.count()
        unknown = self.client.post(
            "/provenances/",
            {"account_id": str(uuid.uuid4()), "role": "narrator"},
            format="json",
        )
        self.assert_status(unknown, status.HTTP_400_BAD_REQUEST, "unknown account")
        missing = self.client.post("/provenances/", {"role": "narrator"}, format="json")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing account")
        self.assertEqual(Provenance.objects.count(), before)

    def test_form_create(self):
        response = self.client.post(
            "/provenances/",
            {"account_id": str(self.student.id), "role": "form-role"},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "form")
        saved = Provenance.objects.get(pk=response.data["id"])
        self.assertEqual(saved.account_id, self.student.id)
        self.assertEqual(saved.role, "form-role")

    def test_update_links_the_new_recipient(self):
        root, old_child = chain(self.owner, "teacher", "student")
        response = self.client.put(
            f"/provenances/{root.id}/",
            {
                "account_id": str(self.owner.id),
                "role": "teacher",
                "recipient": {
                    "account_id": str(self.student.id),
                    "role": "pupil",
                    "recipient": None,
                },
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "update")
        self.assertEqual(response.data, {"status": "updated"})
        root.refresh_from_db()
        self.assertEqual(root.child_provenance.role, "pupil")
        self.assertEqual(root.child_provenance.account_id, self.student.id)
        self.assertFalse(Provenance.objects.filter(pk=old_child.id).exists())

    def test_update_saves_the_root_role_and_account(self):
        root, _child = chain(self.owner, "teacher", "student")
        response = self.client.put(
            f"/provenances/{root.id}/",
            {
                "account_id": str(self.student.id),
                "role": "updated-teacher",
                "recipient": {
                    "account_id": str(self.owner.id),
                    "role": "pupil",
                    "recipient": None,
                },
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "update root")
        root.refresh_from_db()
        self.assertEqual(root.role, "updated-teacher")
        self.assertEqual(root.account_id, self.student.id)

    def test_update_removes_descendants_of_the_replaced_child(self):
        root, child, grandchild = chain(self.owner, "teacher", "student", "pupil")
        response = self.client.put(
            f"/provenances/{root.id}/",
            {
                "account_id": str(self.owner.id),
                "role": "teacher",
                "recipient": {
                    "account_id": str(self.student.id),
                    "role": "new-student",
                    "recipient": None,
                },
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "replace chain")
        self.assertFalse(Provenance.objects.filter(pk=child.id).exists())
        self.assertFalse(Provenance.objects.filter(pk=grandchild.id).exists())
        root.refresh_from_db()
        self.assertEqual(root.child_provenance.role, "new-student")
        self.assertIsNone(root.child_provenance.child_provenance_id)

    def test_invalid_update_keeps_the_existing_child(self):
        root, child = chain(self.owner, "teacher", "student")
        response = self.client.patch(f"/provenances/{root.id}/", {}, format="json")
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "empty patch")
        self.assertTrue(Provenance.objects.filter(pk=child.id).exists())
        root.refresh_from_db()
        self.assertEqual(root.child_provenance_id, child.id)
        self.assertEqual(root.role, "teacher")

    def test_update_without_recipient_keeps_the_child(self):
        root, child = chain(self.owner, "teacher", "student")
        response = self.client.put(
            f"/provenances/{root.id}/",
            {"account_id": str(self.owner.id), "role": "teacher"},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing recipient")
        self.assertTrue(Provenance.objects.filter(pk=child.id).exists())
        root.refresh_from_db()
        self.assertEqual(root.child_provenance_id, child.id)

    def test_delete_removes_the_root_and_not_an_unrelated_row(self):
        root, child = chain(self.owner, "teacher", "student")
        other, other_child = chain(self.owner, "narrator", "pupil")
        response = self.client.delete(f"/provenances/{root.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Provenance.objects.filter(pk=root.id).exists())
        self.assertTrue(Provenance.objects.filter(pk=other.id).exists())
        self.assertTrue(Provenance.objects.filter(pk=other_child.id).exists())
        # The child's parent FK is on the root. Deleting the root does not
        # cascade to the child because on_delete is SET_NULL on the pointer
        # that lived on the deleted row.
        self.assertTrue(Provenance.objects.filter(pk=child.id).exists())

    def test_anonymous_can_list_and_cannot_create(self):
        chain(self.owner, "teacher", "student")
        self.client.force_authenticate(user=None)
        listed = self.client.get("/provenances/")
        self.assert_status(listed, status.HTTP_200_OK, "list")
        before = Provenance.objects.count()
        created = self.client.post(
            "/provenances/",
            {"account_id": str(self.owner.id), "role": "nope"},
            format="json",
        )
        self.assert_status(created, status.HTTP_401_UNAUTHORIZED, "anon")
        self.assertEqual(Provenance.objects.count(), before)

    def test_post_on_detail_is_not_allowed(self):
        root, _child = chain(self.owner, "teacher", "student")
        response = self.client.post(f"/provenances/{root.id}/", {}, format="json")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "post detail")
