"""Profile reads and the current-user update action.

GET /profile/me/ and GET /profile/{id}/ require authentication. A caller
sees their own email. Another user's profile omits email.

POST /profile/me/ is documented as the current user's profile update.
``ProfileViewSet.me`` reads ``serializer.data`` after validating a payload
with no instance, and ``ProfileSerializer.to_representation`` expects a
model instance. That path currently returns 500 for a normal update.
A payload that omits username currently returns 400 because the serializer
still treats username as required.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid

from django.test import override_settings
from rest_framework import status

from account.tests.utils import AccountAPITestCase, create_user


@override_settings(ALLOWED_HOSTS=["*"])
class ProfileReadTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.user = create_user("profileuser")
        self.other = create_user("profileother")

    def test_anonymous_cannot_read_profile(self):
        me = self.client.get("/profile/me/")
        self.assert_status(me, status.HTTP_401_UNAUTHORIZED, "anonymous me")
        detail = self.client.get(f"/profile/{self.user.id}/")
        self.assert_status(detail, status.HTTP_401_UNAUTHORIZED, "anonymous retrieve")

    def test_me_returns_the_current_user_including_email(self):
        self.auth(self.user)
        response = self.client.get("/profile/me/")
        self.assert_status(response, status.HTTP_200_OK, "me")
        self.assertEqual(str(response.data["id"]), str(self.user.id))
        self.assertEqual(response.data["username"], "profileuser")
        self.assertEqual(response.data["email"], "profileuser@example.com")
        self.assertEqual(response.data["display_name"], "profileuser")
        self.assertNotIn("password", response.data)

    def test_retrieve_own_profile_includes_email(self):
        self.auth(self.user)
        response = self.client.get(f"/profile/{self.user.id}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve self")
        self.assertEqual(response.data["email"], "profileuser@example.com")

    def test_retrieve_another_users_profile_omits_email(self):
        self.auth(self.user)
        response = self.client.get(f"/profile/{self.other.id}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve other")
        self.assertEqual(str(response.data["id"]), str(self.other.id))
        self.assertEqual(response.data["username"], "profileother")
        self.assertNotIn("email", response.data)

    def test_retrieve_missing_profile_is_not_found(self):
        self.auth(self.user)
        response = self.client.get(f"/profile/{uuid.uuid4()}/")
        self.assert_status(response, status.HTTP_404_NOT_FOUND, "missing profile")

    def test_me_rejects_put_and_patch(self):
        self.auth(self.user)
        put = self.client.put("/profile/me/", {"display_name": "Nope"}, format="json")
        self.assert_status(put, status.HTTP_405_METHOD_NOT_ALLOWED, "PUT me")
        patch = self.client.patch("/profile/me/", {"display_name": "Nope"}, format="json")
        self.assert_status(patch, status.HTTP_405_METHOD_NOT_ALLOWED, "PATCH me")


@override_settings(ALLOWED_HOSTS=["*"])
class ProfileUpdateTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.user = create_user("profileedit")

    def test_anonymous_cannot_update_profile(self):
        response = self.client.post(
            "/profile/me/",
            {"display_name": "Hacked"},
            format="json",
        )
        self.assert_status(response, status.HTTP_401_UNAUTHORIZED, "anonymous update")
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "profileedit")

    def test_me_post_updates_display_name(self):
        self.auth(self.user)
        response = self.client.post(
            "/profile/me/",
            {"display_name": "Updated Display"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "update display_name")
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "Updated Display")
        self.assertEqual(response.data["display_name"], "Updated Display")
        self.assertEqual(response.data["email"], "profileedit@example.com")

    def test_me_post_updates_username(self):
        self.auth(self.user)
        response = self.client.post(
            "/profile/me/",
            {"username": "profileedit2"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "update username")
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, "profileedit2")
        self.assertEqual(response.data["username"], "profileedit2")
