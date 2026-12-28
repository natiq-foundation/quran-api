"""Shared helpers for account tests.

Imported by test modules only. Not part of the API.
"""

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

User = get_user_model()

PASSWORD = "AccountPass123!"


def create_user(
    username,
    *,
    password=PASSWORD,
    is_staff=False,
    is_superuser=False,
    **extra,
):
    extra.setdefault("email", f"{username}@example.com")
    extra.setdefault("display_name", username)
    return User.objects.create_user(
        username=username,
        password=password,
        is_staff=is_staff,
        is_superuser=is_superuser,
        **extra,
    )


def register_payload(username, **extra):
    payload = {
        "username": username,
        "password": PASSWORD,
        "password2": PASSWORD,
        "email": f"{username}@example.com",
        "display_name": username,
    }
    payload.update(extra)
    return payload


class AccountAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()
        # Unhandled view errors become HTTP 500 responses so assertions can
        # report the status and body instead of aborting the test method.
        self.client.raise_request_exception = False

    def auth(self, user):
        self.client.force_authenticate(user=user)

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"{action} returned {response.status_code}: {response.content[:1200]!r}",
        )
