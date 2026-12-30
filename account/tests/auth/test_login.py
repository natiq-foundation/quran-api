"""Login through POST /auth/login/.

Valid credentials return a Knox token and expiry. Invalid credentials,
missing fields, and inactive accounts are rejected. The issued token
authenticates later requests.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.test import override_settings
from rest_framework import status

from account.tests.utils import PASSWORD, AccountAPITestCase, create_user


@override_settings(ALLOWED_HOSTS=["*"])
class LoginTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.user = create_user("loginuser")
        self.inactive = create_user("inactiveuser", is_active=False)

    def test_login_returns_token_and_expiry(self):
        response = self.client.post(
            "/auth/login/",
            {"username": "loginuser", "password": PASSWORD},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "login")
        self.assertIn("token", response.data)
        self.assertIn("expiry", response.data)
        self.assertNotIn("password", response.data)

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {response.data['token']}")
        profile = self.client.get("/profile/me/")
        self.assert_status(profile, status.HTTP_200_OK, "profile with login token")
        self.assertEqual(str(profile.data["id"]), str(self.user.id))
        self.assertEqual(profile.data["email"], "loginuser@example.com")

    def test_login_rejects_wrong_password(self):
        response = self.client.post(
            "/auth/login/",
            {"username": "loginuser", "password": "WrongPass123!"},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "wrong password")
        self.assertNotIn("token", response.data)

    def test_login_rejects_unknown_user(self):
        response = self.client.post(
            "/auth/login/",
            {"username": "no-such-user", "password": PASSWORD},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "unknown user")
        self.assertNotIn("token", response.data)

    def test_login_rejects_missing_password(self):
        response = self.client.post(
            "/auth/login/",
            {"username": "loginuser"},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing password")
        self.assertIn("password", response.data)

    def test_login_rejects_inactive_user(self):
        response = self.client.post(
            "/auth/login/",
            {"username": "inactiveuser", "password": PASSWORD},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "inactive user")
        self.assertNotIn("token", response.data)

    def test_login_get_is_not_allowed(self):
        response = self.client.get("/auth/login/")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "GET login")

    def test_invalid_token_is_rejected(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token deadbeef")
        response = self.client.get("/profile/me/")
        self.assert_status(response, status.HTTP_401_UNAUTHORIZED, "invalid token")
