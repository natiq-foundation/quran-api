"""Permission coverage for /users/ and /users/{id}/.

Anonymous callers are rejected. Authenticated users who are not staff
receive 403. Staff users (``is_staff``) may list, retrieve, create,
update, and delete users.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status

from account.tests.utils import AccountAPITestCase, create_user, register_payload

User = get_user_model()


@override_settings(ALLOWED_HOSTS=["*"])
class UserPermissionTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.user = create_user("regular")
        self.staff = create_user("staffuser", is_staff=True)
        self.target = create_user("targetuser")

    def collection(self):
        return "/users/"

    def detail(self, user=None):
        chosen = self.target if user is None else user
        return f"/users/{chosen.id}/"

    def write_calls(self):
        payload = register_payload("created-by-write")
        return (
            ("list", lambda: self.client.get(self.collection())),
            ("retrieve", lambda: self.client.get(self.detail())),
            (
                "create",
                lambda: self.client.post(self.collection(), payload, format="json"),
            ),
            (
                "update",
                lambda: self.client.put(
                    self.detail(),
                    register_payload("targetuser", display_name="Hacked"),
                    format="json",
                ),
            ),
            (
                "partial_update",
                lambda: self.client.patch(
                    self.detail(),
                    {"display_name": "Hacked"},
                    format="json",
                ),
            ),
            ("delete", lambda: self.client.delete(self.detail())),
            ("names", lambda: self.client.get(f"{self.detail()}names/")),
        )

    def test_anonymous_cannot_read_or_write_users(self):
        before = User.objects.count()
        original = self.target.display_name
        for action, call in self.write_calls():
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_401_UNAUTHORIZED, action)
        self.assertEqual(User.objects.count(), before)
        self.target.refresh_from_db()
        self.assertEqual(self.target.display_name, original)

    def test_authenticated_non_staff_cannot_read_or_write_users(self):
        self.auth(self.user)
        before = User.objects.count()
        original = self.target.display_name
        for action, call in self.write_calls():
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_403_FORBIDDEN, action)
        self.assertEqual(User.objects.count(), before)
        self.target.refresh_from_db()
        self.assertEqual(self.target.display_name, original)

    def test_staff_can_list_and_retrieve_users(self):
        self.auth(self.staff)
        listed = self.client.get(self.collection())
        self.assert_status(listed, status.HTTP_200_OK, "staff list")
        ids = {str(item["id"]) for item in listed.data}
        self.assertIn(str(self.user.id), ids)
        self.assertIn(str(self.target.id), ids)

        retrieved = self.client.get(self.detail())
        self.assert_status(retrieved, status.HTTP_200_OK, "staff retrieve")
        self.assertEqual(retrieved.data["username"], "targetuser")
        self.assertEqual(retrieved.data["email"], "targetuser@example.com")
        self.assertNotIn("password", retrieved.data)
