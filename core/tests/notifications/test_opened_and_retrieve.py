"""Additional notification retrieve, pagination, and opened-id coverage.

Scope and permission cases live in ``core.tests.test_notifications``.
These tests cover retrieve of the caller's own row, limit/offset paging,
a missing opened id, and an opened id that is not a UUID.

``opened`` looks up ``Notification.objects.get(user=..., id=id)``. A
malformed UUID currently raises and returns 500.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from core.models import Notification

User = get_user_model()


def create_user(username):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=f"{username}-password",
        display_name=username,
    )


def make_notification(user, message):
    return Notification.objects.create(
        user=user,
        resource_controller="recitations",
        resource_action="align",
        message=message,
        description=message,
        status=Notification.STATUS_NOTHING,
        message_type=Notification.MESSAGE_TYPE_PENDING,
    )


@override_settings(ALLOWED_HOSTS=["*"])
class NotificationRetrieveAndOpenedTests(APITestCase):
    def setUp(self):
        self.client.raise_request_exception = False
        self.caller = create_user("note-caller")
        self.other = create_user("note-other")
        self.own = make_notification(self.caller, "own-one")
        self.own_two = make_notification(self.caller, "own-two")
        self.theirs = make_notification(self.other, "their-one")
        self.client.force_authenticate(user=self.caller)

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"notifications {action} returned {response.status_code}: "
            f"{response.content[:1200]!r}",
        )

    def test_retrieve_returns_the_callers_notification(self):
        response = self.client.get(f"/notifications/{self.own.pk}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(str(response.data["id"]), str(self.own.pk))
        self.assertEqual(response.data["message"], "own-one")
        self.assertNotIn("user", response.data)

    def test_list_honors_limit_and_offset(self):
        first = self.client.get("/notifications/", {"limit": 1, "offset": 0})
        self.assert_status(first, status.HTTP_200_OK, "list page")
        self.assertEqual(len(first.data), 1)
        self.assertIn(str(first.data[0]["id"]), {str(self.own.pk), str(self.own_two.pk)})

        second = self.client.get("/notifications/", {"limit": 1, "offset": 1})
        self.assert_status(second, status.HTTP_200_OK, "list next page")
        self.assertEqual(len(second.data), 1)
        self.assertNotEqual(first.data[0]["id"], second.data[0]["id"])
        self.assertNotEqual(str(first.data[0]["id"]), str(self.theirs.pk))
        self.assertNotEqual(str(second.data[0]["id"]), str(self.theirs.pk))

    def test_me_honors_limit(self):
        response = self.client.get("/notifications/me/", {"limit": 1})
        self.assert_status(response, status.HTTP_200_OK, "me page")
        self.assertEqual(len(response.data), 1)
        self.assertIn(str(response.data[0]["id"]), {str(self.own.pk), str(self.own_two.pk)})

    def test_opened_requires_an_id(self):
        before = Notification.objects.get(pk=self.own.pk).status
        response = self.client.get("/notifications/opened/")
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "opened missing id")
        self.assertEqual(response.data["detail"], "Notification id is required.")
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, before)

    def test_opened_rejects_an_invalid_id(self):
        before = Notification.objects.get(pk=self.own.pk).status
        response = self.client.get("/notifications/opened/", {"id": "not-a-uuid"})
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "opened invalid id")
        self.own.refresh_from_db()
        self.assertEqual(self.own.status, before)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.status, Notification.STATUS_NOTHING)
