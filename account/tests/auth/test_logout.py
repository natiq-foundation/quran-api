"""Logout through POST /auth/logout/ and POST /auth/logoutall/.

Logout invalidates the current Knox token. Logout-all invalidates every
token for that user. Both endpoints require authentication.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.test import override_settings
from rest_framework import status

from account.tests.utils import PASSWORD, AccountAPITestCase, create_user


@override_settings(ALLOWED_HOSTS=["*"])
class LogoutTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.user = create_user("logoutuser")

    def login_token(self):
        response = self.client.post(
            "/auth/login/",
            {"username": "logoutuser", "password": PASSWORD},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "login")
        return response.data["token"]

    def test_logout_requires_authentication(self):
        response = self.client.post("/auth/logout/")
        self.assert_status(response, status.HTTP_401_UNAUTHORIZED, "anonymous logout")

    def test_logoutall_requires_authentication(self):
        response = self.client.post("/auth/logoutall/")
        self.assert_status(response, status.HTTP_401_UNAUTHORIZED, "anonymous logoutall")

    def test_logout_invalidates_only_the_current_token(self):
        first = self.login_token()
        second = self.login_token()

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {first}")
        logout = self.client.post("/auth/logout/")
        self.assert_status(logout, status.HTTP_204_NO_CONTENT, "logout")

        reused = self.client.get("/profile/me/")
        self.assert_status(reused, status.HTTP_401_UNAUTHORIZED, "token after logout")

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {second}")
        other = self.client.get("/profile/me/")
        self.assert_status(other, status.HTTP_200_OK, "other token after logout")
        self.assertEqual(other.data["username"], "logoutuser")

    def test_logoutall_invalidates_every_token(self):
        first = self.login_token()
        second = self.login_token()

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {first}")
        logout = self.client.post("/auth/logoutall/")
        self.assert_status(logout, status.HTTP_204_NO_CONTENT, "logoutall")

        self.client.credentials(HTTP_AUTHORIZATION=f"Token {first}")
        self.assert_status(
            self.client.get("/profile/me/"),
            status.HTTP_401_UNAUTHORIZED,
            "first token after logoutall",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {second}")
        self.assert_status(
            self.client.get("/profile/me/"),
            status.HTTP_401_UNAUTHORIZED,
            "second token after logoutall",
        )
