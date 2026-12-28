"""Coverage for /users/{id}/names/ and nested name detail routes.

GET /users/{id}/names/ lists that user's names. POST is supposed to create
a name from language, type, text, and is_primary. The create serializer
still requires ``phrase_id`` and looks up ``Phrase``, which is no longer
defined, so a normal create returns 400 or 500.

``get_edit_name`` and ``delete_name`` are nested inside ``names()``, so
they are never registered. GET, PATCH, and DELETE on
/users/{id}/names/{name_id}/ currently 404.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

from django.test import override_settings
from rest_framework import status

from account.models import UserName
from account.tests.utils import AccountAPITestCase, create_user


def name_payload(**extra):
    payload = {
        "language": "en",
        "type": UserName.GIVEN_NAME,
        "text": "Ahmad",
        "is_primary": False,
    }
    payload.update(extra)
    return payload


@override_settings(ALLOWED_HOSTS=["*"])
class UserNameTests(AccountAPITestCase):
    def setUp(self):
        super().setUp()
        self.staff = create_user("nameadmin", is_staff=True)
        self.owner = create_user("nameowner")
        self.other = create_user("nameother")
        self.auth(self.staff)
        self.primary = UserName.objects.create(
            user=self.owner,
            language="en",
            type=UserName.GIVEN_NAME,
            text="Primary",
            is_primary=True,
        )
        self.secondary = UserName.objects.create(
            user=self.owner,
            language="ar",
            type=UserName.FAMILY_NAME,
            text="Secondary",
            is_primary=False,
        )
        self.foreign = UserName.objects.create(
            user=self.other,
            language="en",
            type=UserName.GIVEN_NAME,
            text="Foreign",
            is_primary=True,
        )

    def names_url(self, user=None):
        chosen = self.owner if user is None else user
        return f"/users/{chosen.id}/names/"

    def name_detail(self, name, user=None):
        chosen = self.owner if user is None else user
        return f"/users/{chosen.id}/names/{name.id}/"

    def test_staff_can_list_a_users_names(self):
        response = self.client.get(self.names_url())
        self.assert_status(response, status.HTTP_200_OK, "list names")
        ids = {str(item["id"]) for item in response.data}
        self.assertEqual(ids, {str(self.primary.id), str(self.secondary.id)})
        self.assertNotIn(str(self.foreign.id), ids)
        texts = {item["text"] for item in response.data}
        self.assertEqual(texts, {"Primary", "Secondary"})

    def test_list_names_for_a_user_with_none_is_empty(self):
        empty = create_user("nonames")
        response = self.client.get(self.names_url(empty))
        self.assert_status(response, status.HTTP_200_OK, "empty names")
        self.assertEqual(response.data, [])

    def test_staff_can_create_a_user_name(self):
        before = UserName.objects.filter(user=self.owner).count()
        response = self.client.post(
            self.names_url(),
            name_payload(text="Created Name"),
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "create name")
        self.assertEqual(UserName.objects.filter(user=self.owner).count(), before + 1)
        created = UserName.objects.get(user=self.owner, text="Created Name")
        self.assertEqual(created.language, "en")
        self.assertEqual(created.type, UserName.GIVEN_NAME)
        self.assertFalse(created.is_primary)
        self.primary.refresh_from_db()
        self.assertTrue(self.primary.is_primary)

    def test_creating_a_primary_name_demotes_the_previous_primary(self):
        response = self.client.post(
            self.names_url(),
            name_payload(text="New Primary", is_primary=True),
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "create primary name")
        self.primary.refresh_from_db()
        self.assertFalse(self.primary.is_primary)
        created = UserName.objects.get(user=self.owner, text="New Primary")
        self.assertTrue(created.is_primary)

    def test_create_name_rejects_an_invalid_type(self):
        before = UserName.objects.count()
        response = self.client.post(
            self.names_url(),
            name_payload(type="not-a-type"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "invalid type")
        self.assertIn("type", response.data)
        self.assertEqual(UserName.objects.count(), before)

    def test_staff_can_retrieve_a_user_name(self):
        response = self.client.get(self.name_detail(self.primary))
        self.assert_status(response, status.HTTP_200_OK, "retrieve name")
        self.assertEqual(str(response.data["id"]), str(self.primary.id))
        self.assertEqual(response.data["text"], "Primary")

    def test_staff_can_update_a_user_name(self):
        response = self.client.patch(
            self.name_detail(self.secondary),
            {"text": "Updated Secondary"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "update name")
        self.secondary.refresh_from_db()
        self.assertEqual(self.secondary.text, "Updated Secondary")
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.text, "Foreign")

    def test_staff_can_delete_a_user_name(self):
        response = self.client.delete(self.name_detail(self.secondary))
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete name")
        self.assertFalse(UserName.objects.filter(pk=self.secondary.id).exists())
        self.assertTrue(UserName.objects.filter(pk=self.primary.id).exists())
        self.assertTrue(UserName.objects.filter(pk=self.foreign.id).exists())

    def test_name_detail_for_another_users_name_is_not_found(self):
        original = self.foreign.text
        retrieved = self.client.get(self.name_detail(self.foreign, user=self.owner))
        self.assert_status(retrieved, status.HTTP_404_NOT_FOUND, "foreign retrieve")
        patched = self.client.patch(
            self.name_detail(self.foreign, user=self.owner),
            {"text": "Hacked"},
            format="json",
        )
        self.assert_status(patched, status.HTTP_404_NOT_FOUND, "foreign update")
        deleted = self.client.delete(self.name_detail(self.foreign, user=self.owner))
        self.assert_status(deleted, status.HTTP_404_NOT_FOUND, "foreign delete")
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.text, original)
        self.assertTrue(UserName.objects.filter(pk=self.foreign.id).exists())
