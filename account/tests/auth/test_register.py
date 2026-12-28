"""Registration through POST /auth/register/.

The router serves ``AuthViewSet.register`` at this path. A successful
register creates the user, hashes the password, and returns the user plus
a Knox token that can call authenticated endpoints.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status

from account.tests.utils import PASSWORD, AccountAPITestCase, register_payload

User = get_user_model()


@override_settings(ALLOWED_HOSTS=["*"])
class RegisterTests(AccountAPITestCase):
    def test_register_creates_user_and_returns_token(self):
        response = self.client.post(
            "/auth/register/",
            register_payload("newuser"),
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "register")
        self.assertIn("token", response.data)
        self.assertEqual(response.data["user"]["username"], "newuser")
        self.assertEqual(response.data["user"]["email"], "newuser@example.com")
        self.assertEqual(response.data["user"]["display_name"], "newuser")
        self.assertNotIn("password", response.data["user"])
        user = User.objects.get(username="newuser")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {response.data['token']}")
        profile = self.client.get("/profile/me/")
        self.assert_status(profile, status.HTTP_200_OK, "profile with register token")
        self.assertEqual(profile.data["username"], "newuser")

    def test_register_allows_omitted_display_name(self):
        payload = register_payload("nodisplay")
        payload.pop("display_name")
        response = self.client.post("/auth/register/", payload, format="json")
        self.assert_status(response, status.HTTP_201_CREATED, "register without display_name")
        self.assertEqual(response.data["user"]["display_name"], "")
        self.assertEqual(User.objects.get(username="nodisplay").display_name, "")

    def test_register_rejects_mismatched_passwords(self):
        before = User.objects.count()
        response = self.client.post(
            "/auth/register/",
            register_payload("mismatch", password2="DifferentPass123!"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "mismatched passwords")
        self.assertIn("password", response.data)
        self.assertEqual(User.objects.count(), before)

    def test_register_rejects_missing_email(self):
        payload = register_payload("noemail")
        payload.pop("email")
        before = User.objects.count()
        response = self.client.post("/auth/register/", payload, format="json")
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing email")
        self.assertIn("email", response.data)
        self.assertEqual(User.objects.count(), before)

    def test_register_rejects_missing_username(self):
        payload = register_payload("nouser")
        payload.pop("username")
        before = User.objects.count()
        response = self.client.post("/auth/register/", payload, format="json")
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing username")
        self.assertIn("username", response.data)
        self.assertEqual(User.objects.count(), before)

    def test_register_rejects_weak_password(self):
        before = User.objects.count()
        response = self.client.post(
            "/auth/register/",
            register_payload("weak", password="123", password2="123"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "weak password")
        self.assertIn("password", response.data)
        self.assertEqual(User.objects.count(), before)

    def test_register_rejects_duplicate_username(self):
        first = self.client.post(
            "/auth/register/",
            register_payload("dupuser"),
            format="json",
        )
        self.assert_status(first, status.HTTP_201_CREATED, "first register")
        before = User.objects.count()
        response = self.client.post(
            "/auth/register/",
            register_payload("dupuser", email="other-dup@example.com"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "duplicate username")
        self.assertIn("username", response.data)
        self.assertEqual(User.objects.count(), before)

    def test_register_get_is_not_allowed(self):
        response = self.client.get("/auth/register/")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "GET register")
