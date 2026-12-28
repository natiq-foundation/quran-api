"""Staff CRUD coverage for /users/.

Staff can create, retrieve, and delete users. PUT with password fields
currently stores the password as plaintext instead of hashing it.
PATCH without password fields currently raises because
``UserSerializer.validate`` always reads ``password`` and ``password2``.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status

from account.tests.utils import PASSWORD, AccountAPITestCase, create_user, register_payload

User = get_user_model()


@override_settings(ALLOWED_HOSTS=["*"])
class UserEndpointTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.staff = create_user("useradmin", is_staff=True)
        self.auth(self.staff)
        self.target = create_user("editable")

    def test_staff_can_create_a_user(self):
        response = self.client.post(
            "/users/",
            register_payload("staffcreated"),
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        self.assertEqual(response.data["username"], "staffcreated")
        self.assertEqual(response.data["email"], "staffcreated@example.com")
        self.assertNotIn("password", response.data)
        self.assertNotIn("token", response.data)
        user = User.objects.get(username="staffcreated")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertFalse(user.is_staff)

    def test_create_rejects_mismatched_passwords(self):
        before = User.objects.count()
        response = self.client.post(
            "/users/",
            register_payload("badcreate", password2="DifferentPass123!"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "mismatched passwords")
        self.assertEqual(User.objects.count(), before)

    def test_staff_can_delete_a_user(self):
        response = self.client.delete(f"/users/{self.target.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(User.objects.filter(pk=self.target.id).exists())
        self.assertTrue(User.objects.filter(pk=self.staff.id).exists())

    def test_missing_user_is_not_found(self):
        response = self.client.get(f"/users/{uuid.uuid4()}/")
        self.assert_status(response, status.HTTP_404_NOT_FOUND, "missing user")

    def test_invalid_user_id_is_not_found(self):
        response = self.client.get("/users/not-a-uuid/")
        self.assert_status(response, status.HTTP_404_NOT_FOUND, "invalid user id")

    def test_put_requires_password_fields(self):
        response = self.client.put(
            f"/users/{self.target.id}/",
            {
                "username": "editable",
                "email": "editable@example.com",
                "display_name": "Updated",
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "PUT without password")
        self.assertIn("password", response.data)
        self.target.refresh_from_db()
        self.assertEqual(self.target.display_name, "editable")

    def test_staff_can_partial_update_a_user_without_password(self):
        response = self.client.patch(
            f"/users/{self.target.id}/",
            {"display_name": "Patched Name"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "PATCH without password")
        self.target.refresh_from_db()
        self.assertEqual(self.target.display_name, "Patched Name")
        self.assertTrue(self.target.check_password(PASSWORD))

    def test_staff_put_hashes_the_new_password(self):
        new_password = "ReplacementPass123!"
        response = self.client.put(
            f"/users/{self.target.id}/",
            register_payload(
                "editable",
                password=new_password,
                password2=new_password,
                display_name="Updated",
            ),
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "PUT with password")
        self.target.refresh_from_db()
        self.assertEqual(self.target.display_name, "Updated")
        self.assertNotEqual(self.target.password, new_password)
        self.assertTrue(self.target.check_password(new_password))
        self.assertFalse(self.target.check_password(PASSWORD))

        self.client.force_authenticate(user=None)
        login = self.client.post(
            "/auth/login/",
            {"username": "editable", "password": new_password},
            format="json",
        )
        self.assert_status(login, status.HTTP_200_OK, "login with updated password")
