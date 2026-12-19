"""Scope and permission coverage for NotificationViewSet.

List, retrieve, update, and delete all go through ``get_queryset``. A caller
who is neither staff nor a superuser only receives rows where
``Notification.user`` is ``request.user``, so another account's notification
is a 404 and is left unchanged. Staff (``is_staff``) and superusers
(``is_superuser``) receive every row from list.

Create, update, and delete still require the matching Django model
permission: ``add_notification``, ``change_notification``, and
``delete_notification``. Missing permission is 403, including on the
caller's own row. ``me`` uses ``IsAuthenticated``. ``viewed`` and ``opened``
use ``DjangoModelPermissions`` and only read or update the caller's rows.

Anonymous requests never reach the queryset. ``DjangoModelPermissions``
(``authenticated_users_only``) and ``IsAuthenticated`` both deny
``AnonymousUser``. The configured authenticator is knox
``TokenAuthentication``, and with no successful authenticator DRF raises
``NotAuthenticated``. These tests expect 401 for every anonymous read and
write.

Cases the viewset does not implement are left failing. They are not
skipped and the application code is not changed to make them pass.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from core.models import Notification

User = get_user_model()

# See the module docstring: permission classes deny anonymous users, and
# knox TokenAuthentication turns that into NotAuthenticated.
ANONYMOUS_STATUS = status.HTTP_401_UNAUTHORIZED


def grant(user, *actions):
    codenames = [f"{action}_notification" for action in actions]
    perms = list(
        Permission.objects.filter(
            content_type__app_label="core",
            content_type__model="notification",
            codename__in=codenames,
        )
    )
    found = {perm.codename for perm in perms}
    missing = [codename for codename in codenames if codename not in found]
    if missing:
        raise AssertionError(f"missing core permissions: {missing}")
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def create_user(username, *, is_staff=False, is_superuser=False):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=f"{username}-password",
        display_name=username,
        is_staff=is_staff,
        is_superuser=is_superuser,
    )


def make_notification(user, message, note_status=Notification.STATUS_NOTHING):
    return Notification.objects.create(
        user=user,
        resource_controller="recitations",
        resource_action="align",
        message=message,
        description=message,
        status=note_status,
        message_type=Notification.MESSAGE_TYPE_PENDING,
    )


def row_state(note):
    note.refresh_from_db()
    return {
        "user_id": note.user_id,
        "resource_controller": note.resource_controller,
        "resource_action": note.resource_action,
        "resource_uuid": note.resource_uuid,
        "status": note.status,
        "description": note.description,
        "message": note.message,
        "message_type": note.message_type,
    }


CREATE_PAYLOAD = {
    "resource_controller": "recitations",
    "resource_action": "create",
    "description": "created-description",
    "message": "created-message",
    "message_type": Notification.MESSAGE_TYPE_SUCCESS,
    "status": Notification.STATUS_NOTHING,
}


@override_settings(ALLOWED_HOSTS=["*"])
class NotificationViewSetTests(APITestCase):
    def setUp(self):
        self.client.raise_request_exception = False
        self.caller = create_user("caller")
        self.other = create_user("other")
        self.empty = create_user("empty")
        self.staff = create_user("staff", is_staff=True)
        self.superuser = create_user("superuser", is_superuser=True)
        self.own = make_notification(self.caller, "own-message")
        self.own_got = make_notification(
            self.caller, "own-got", Notification.STATUS_GOT
        )
        self.own_delete = make_notification(self.caller, "own-delete")
        self.theirs = make_notification(self.other, "their-message")
        self.theirs_got = make_notification(
            self.other, "their-got", Notification.STATUS_GOT
        )
        self.staff_note = make_notification(
            self.staff, "staff-got", Notification.STATUS_GOT
        )
        self.staff_plain = make_notification(self.staff, "staff-plain")
        self.notes = [
            self.own,
            self.own_got,
            self.own_delete,
            self.theirs,
            self.theirs_got,
            self.staff_note,
            self.staff_plain,
        ]

    def auth(self, user):
        self.client.force_authenticate(user=user)

    def assert_status(self, response, expected, action):
        body = response.content[:500]
        self.assertEqual(
            response.status_code,
            expected,
            f"notifications {action} returned {response.status_code}: {body!r}",
        )

    def collection(self):
        return "/notifications/"

    def detail(self, note):
        return f"/notifications/{note.pk}/"

    def listed_ids(self, response):
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertIsInstance(response.data, list)
        return {str(item["id"]) for item in response.data}

    def owned_ids(self, user):
        return {str(note.pk) for note in self.notes if note.user_id == user.id}

    def put_payload(self, note, message):
        return {
            "resource_controller": note.resource_controller,
            "resource_action": note.resource_action,
            "status": note.status,
            "description": note.description,
            "message": message,
            "message_type": note.message_type,
        }

    def foreign_payload(self):
        return {
            "resource_controller": "hacked-controller",
            "resource_action": "hacked-action",
            "status": Notification.STATUS_OPENED,
            "description": "hacked-description",
            "message": "hacked-message",
            "message_type": Notification.MESSAGE_TYPE_FAILED,
        }

    def test_list_returns_only_the_callers_notifications(self):
        self.auth(self.caller)
        ids = self.listed_ids(self.client.get(self.collection()))
        self.assertEqual(ids, self.owned_ids(self.caller))
        self.assertTrue(ids.isdisjoint(self.owned_ids(self.other)))
        self.assertTrue(ids.isdisjoint(self.owned_ids(self.staff)))

        self.auth(self.empty)
        self.assertEqual(self.listed_ids(self.client.get(self.collection())), set())

    def test_staff_and_superusers_list_every_notification(self):
        expected = {str(note.pk) for note in self.notes}
        self.assertTrue(self.staff.is_staff)
        self.assertFalse(self.staff.is_superuser)
        self.assertTrue(self.superuser.is_superuser)
        self.assertFalse(self.superuser.is_staff)
        for name, user in (("staff", self.staff), ("superuser", self.superuser)):
            with self.subTest(user=name):
                self.auth(user)
                self.assertEqual(
                    self.listed_ids(self.client.get(self.collection())),
                    expected,
                )

    def test_other_users_notification_is_not_found_and_unchanged(self):
        self.caller = grant(self.caller, "change", "delete")
        self.auth(self.caller)
        original = row_state(self.theirs)
        count = Notification.objects.count()
        calls = (
            ("retrieve", lambda: self.client.get(self.detail(self.theirs))),
            (
                "update",
                lambda: self.client.put(
                    self.detail(self.theirs),
                    self.foreign_payload(),
                    format="json",
                ),
            ),
            (
                "partial_update",
                lambda: self.client.patch(
                    self.detail(self.theirs),
                    {"message": "hacked-message", "status": Notification.STATUS_OPENED},
                    format="json",
                ),
            ),
            ("delete", lambda: self.client.delete(self.detail(self.theirs))),
        )
        for action, call in calls:
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_404_NOT_FOUND, action)
                self.assertTrue(Notification.objects.filter(pk=self.theirs.pk).exists())
                self.assertEqual(row_state(self.theirs), original)
                self.assertEqual(Notification.objects.count(), count)

    def test_update_and_delete_require_model_permissions(self):
        self.auth(self.caller)
        original = row_state(self.own)
        calls = (
            (
                "update",
                lambda: self.client.put(
                    self.detail(self.own),
                    self.put_payload(self.own, "should-not-save"),
                    format="json",
                ),
            ),
            (
                "partial_update",
                lambda: self.client.patch(
                    self.detail(self.own),
                    {"message": "should-not-save"},
                    format="json",
                ),
            ),
            ("delete", lambda: self.client.delete(self.detail(self.own))),
        )
        for action, call in calls:
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_403_FORBIDDEN, action)
                self.assertTrue(Notification.objects.filter(pk=self.own.pk).exists())
                self.assertEqual(row_state(self.own), original)

    def test_update_and_delete_own_notification_with_permissions(self):
        self.caller = grant(self.caller, "change", "delete")
        self.auth(self.caller)

        updated = self.client.put(
            self.detail(self.own),
            self.put_payload(self.own, "updated-message"),
            format="json",
        )
        self.assert_status(updated, status.HTTP_200_OK, "update")
        self.own.refresh_from_db()
        self.assertEqual(self.own.message, "updated-message")
        self.assertEqual(self.own.user_id, self.caller.id)
        self.assertEqual(self.own.status, Notification.STATUS_NOTHING)

        patched = self.client.patch(
            self.detail(self.own_got),
            {"message": "patched-message"},
            format="json",
        )
        self.assert_status(patched, status.HTTP_200_OK, "partial_update")
        self.own_got.refresh_from_db()
        self.assertEqual(self.own_got.message, "patched-message")
        self.assertEqual(self.own_got.user_id, self.caller.id)
        self.assertEqual(self.own_got.status, Notification.STATUS_GOT)

        deleted = self.client.delete(self.detail(self.own_delete))
        self.assert_status(deleted, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Notification.objects.filter(pk=self.own_delete.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=self.theirs.pk).exists())

    def test_create_requires_add_notification(self):
        self.auth(self.caller)
        before = Notification.objects.count()
        response = self.client.post(self.collection(), CREATE_PAYLOAD, format="json")
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "create")
        self.assertEqual(Notification.objects.count(), before)
        self.assertFalse(
            Notification.objects.filter(message="created-message").exists()
        )

    def test_create_with_add_notification_succeeds(self):
        self.caller = grant(self.caller, "add")
        self.auth(self.caller)
        before = Notification.objects.count()
        response = self.client.post(self.collection(), CREATE_PAYLOAD, format="json")
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        self.assertEqual(Notification.objects.count(), before + 1)
        created = Notification.objects.get(message="created-message")
        self.assertEqual(created.user_id, self.caller.id)
        self.assertEqual(created.resource_controller, "recitations")
        self.assertEqual(created.resource_action, "create")
        self.assertNotEqual(created.user_id, self.other.id)

    def test_anonymous_cannot_read_or_write_notifications(self):
        self.client.force_authenticate(user=None)
        before = {note.pk: row_state(note) for note in self.notes}
        count = Notification.objects.count()
        calls = (
            ("list", lambda: self.client.get(self.collection())),
            ("retrieve", lambda: self.client.get(self.detail(self.own))),
            (
                "create",
                lambda: self.client.post(
                    self.collection(), CREATE_PAYLOAD, format="json"
                ),
            ),
            (
                "update",
                lambda: self.client.put(
                    self.detail(self.own),
                    self.foreign_payload(),
                    format="json",
                ),
            ),
            (
                "partial_update",
                lambda: self.client.patch(
                    self.detail(self.own),
                    {"message": "hacked-message"},
                    format="json",
                ),
            ),
            ("delete", lambda: self.client.delete(self.detail(self.own))),
            ("me", lambda: self.client.get("/notifications/me/")),
            ("viewed", lambda: self.client.get("/notifications/viewed/")),
            (
                "opened",
                lambda: self.client.get(f"/notifications/opened/?id={self.own.pk}"),
            ),
        )
        for action, call in calls:
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, ANONYMOUS_STATUS, action)
        self.assertEqual(Notification.objects.count(), count)
        for note in self.notes:
            self.assertEqual(row_state(note), before[note.pk])

    def test_me_returns_and_marks_only_the_callers_notifications(self):
        for name, user in (("caller", self.caller), ("staff", self.staff)):
            with self.subTest(user=name):
                others = [note for note in self.notes if note.user_id != user.id]
                before = {note.pk: row_state(note) for note in others}
                own_nothing = [
                    note
                    for note in self.notes
                    if note.user_id == user.id
                    and note.status == Notification.STATUS_NOTHING
                ]
                self.auth(user)
                response = self.client.get("/notifications/me/")
                self.assert_status(response, status.HTTP_200_OK, "me")
                self.assertEqual(
                    {str(item["id"]) for item in response.data},
                    self.owned_ids(user),
                )
                for note in own_nothing:
                    note.refresh_from_db()
                    self.assertEqual(note.status, Notification.STATUS_GOT)
                for note in others:
                    self.assertEqual(row_state(note), before[note.pk])

    def test_viewed_marks_only_the_callers_notifications(self):
        for name, user in (("caller", self.caller), ("staff", self.staff)):
            with self.subTest(user=name):
                got_ids = set(
                    Notification.objects.filter(
                        user=user, status=Notification.STATUS_GOT
                    ).values_list("pk", flat=True)
                )
                others = list(Notification.objects.exclude(user=user))
                before = {note.pk: row_state(note) for note in others}
                untouched = {
                    note.pk: row_state(note)
                    for note in Notification.objects.filter(user=user).exclude(
                        status=Notification.STATUS_GOT
                    )
                }
                self.auth(user)
                response = self.client.get("/notifications/viewed/")
                self.assert_status(response, status.HTTP_200_OK, "viewed")
                self.assertEqual(response.data["updated"], len(got_ids))
                for pk in got_ids:
                    self.assertEqual(
                        Notification.objects.get(pk=pk).status,
                        Notification.STATUS_VIEWED,
                    )
                for note in others:
                    self.assertEqual(row_state(note), before[note.pk])
                for pk, state in untouched.items():
                    self.assertEqual(
                        row_state(Notification.objects.get(pk=pk)),
                        state,
                    )

    def test_opened_marks_only_the_callers_notification(self):
        for name, user, own, foreign in (
            ("caller", self.caller, self.own, self.theirs),
            ("staff", self.staff, self.staff_plain, self.theirs),
        ):
            with self.subTest(user=name):
                foreign_before = row_state(foreign)
                bystander = (
                    self.own_got if user.pk != self.own_got.user_id else self.theirs_got
                )
                bystander_before = row_state(bystander)
                self.auth(user)
                missing = self.client.get(f"/notifications/opened/?id={foreign.pk}")
                self.assert_status(missing, status.HTTP_404_NOT_FOUND, "opened")
                self.assertEqual(row_state(foreign), foreign_before)

                opened = self.client.get(f"/notifications/opened/?id={own.pk}")
                self.assert_status(opened, status.HTTP_200_OK, "opened")
                own.refresh_from_db()
                self.assertEqual(own.status, Notification.STATUS_OPENED)
                self.assertEqual(own.user_id, user.id)
                self.assertEqual(row_state(foreign), foreign_before)
                self.assertEqual(row_state(bystander), bystander_before)
