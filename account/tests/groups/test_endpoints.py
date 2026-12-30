"""Admin group CRUD and permission coverage for /groups/.

Anonymous callers are rejected. Authenticated users who are not staff
receive 403. Staff users may list, retrieve, create, update, and delete
groups.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.contrib.auth.models import Group
from django.test import override_settings
from rest_framework import status

from account.tests.utils import AccountAPITestCase, create_user


@override_settings(ALLOWED_HOSTS=["*"])
class GroupPermissionTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.user = create_user("groupreader")
        self.staff = create_user("groupstaff", is_staff=True)
        self.group = Group.objects.create(name="editors")

    def test_anonymous_cannot_read_or_write_groups(self):
        before = Group.objects.count()
        calls = (
            ("list", lambda: self.client.get("/groups/")),
            ("retrieve", lambda: self.client.get(f"/groups/{self.group.id}/")),
            (
                "create",
                lambda: self.client.post("/groups/", {"name": "hacked"}, format="json"),
            ),
            (
                "update",
                lambda: self.client.put(
                    f"/groups/{self.group.id}/",
                    {"name": "hacked"},
                    format="json",
                ),
            ),
            ("delete", lambda: self.client.delete(f"/groups/{self.group.id}/")),
        )
        for action, call in calls:
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_401_UNAUTHORIZED, action)
        self.assertEqual(Group.objects.count(), before)
        self.group.refresh_from_db()
        self.assertEqual(self.group.name, "editors")

    def test_authenticated_non_staff_cannot_read_or_write_groups(self):
        self.auth(self.user)
        before = Group.objects.count()
        calls = (
            ("list", lambda: self.client.get("/groups/")),
            ("retrieve", lambda: self.client.get(f"/groups/{self.group.id}/")),
            (
                "create",
                lambda: self.client.post("/groups/", {"name": "hacked"}, format="json"),
            ),
            ("delete", lambda: self.client.delete(f"/groups/{self.group.id}/")),
        )
        for action, call in calls:
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_403_FORBIDDEN, action)
        self.assertEqual(Group.objects.count(), before)
        self.group.refresh_from_db()
        self.assertEqual(self.group.name, "editors")


@override_settings(ALLOWED_HOSTS=["*"])
class GroupEndpointTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.staff = create_user("groupadmin", is_staff=True)
        self.auth(self.staff)
        self.group = Group.objects.create(name="reviewers")

    def test_staff_can_list_and_retrieve_groups(self):
        listed = self.client.get("/groups/")
        self.assert_status(listed, status.HTTP_200_OK, "list")
        names = {item["name"] for item in listed.data}
        self.assertIn("reviewers", names)

        retrieved = self.client.get(f"/groups/{self.group.id}/")
        self.assert_status(retrieved, status.HTTP_200_OK, "retrieve")
        self.assertEqual(retrieved.data["name"], "reviewers")
        self.assertIn("url", retrieved.data)

    def test_staff_can_create_update_and_delete_a_group(self):
        created = self.client.post("/groups/", {"name": "compilers"}, format="json")
        self.assert_status(created, status.HTTP_201_CREATED, "create")
        self.assertEqual(created.data["name"], "compilers")
        group = Group.objects.get(name="compilers")

        updated = self.client.put(
            f"/groups/{group.id}/",
            {"name": "compilers-updated"},
            format="json",
        )
        self.assert_status(updated, status.HTTP_200_OK, "update")
        group.refresh_from_db()
        self.assertEqual(group.name, "compilers-updated")

        patched = self.client.patch(
            f"/groups/{group.id}/",
            {"name": "compilers-patched"},
            format="json",
        )
        self.assert_status(patched, status.HTTP_200_OK, "partial_update")
        group.refresh_from_db()
        self.assertEqual(group.name, "compilers-patched")

        deleted = self.client.delete(f"/groups/{group.id}/")
        self.assert_status(deleted, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Group.objects.filter(pk=group.id).exists())
        self.assertTrue(Group.objects.filter(pk=self.group.id).exists())

    def test_create_requires_a_unique_name(self):
        missing = self.client.post("/groups/", {}, format="json")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing name")
        self.assertIn("name", missing.data)

        duplicate = self.client.post("/groups/", {"name": "reviewers"}, format="json")
        self.assert_status(duplicate, status.HTTP_400_BAD_REQUEST, "duplicate name")
        self.assertIn("name", duplicate.data)
        self.assertEqual(Group.objects.filter(name="reviewers").count(), 1)

    def test_missing_group_is_not_found(self):
        response = self.client.get("/groups/999999/")
        self.assert_status(response, status.HTTP_404_NOT_FOUND, "missing group")
