from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from rest_framework import status
from rest_framework.test import APITestCase


class MushafWritePermissionTests(APITestCase):
    def setUp(self):
        user_model = get_user_model()
        self.reader = user_model.objects.create_user(
            username="reader",
            email="reader@example.com",
            password="reader-password",
            display_name="Reader",
        )
        self.editor = user_model.objects.create_user(
            username="editor",
            email="editor@example.com",
            password="editor-password",
            display_name="Editor",
        )
        add_mushaf = Permission.objects.get(
            content_type__app_label="quran",
            codename="add_rasmolmushaf",
        )
        self.editor.user_permissions.add(add_mushaf)
        self.editor = user_model.objects.get(pk=self.editor.pk)

    def test_anonymous_can_list_mushafs(self):
        response = self.client.get("/mushafs/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_authenticated_user_without_model_permission_cannot_create(self):
        self.client.force_authenticate(self.reader)
        response = self.client.post(
            "/mushafs/",
            {"slug": "hafs", "name": "Hafs"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_user_with_add_permission_can_create(self):
        self.client.force_authenticate(self.editor)
        response = self.client.post(
            "/mushafs/",
            {"slug": "hafs", "name": "Hafs"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["slug"], "hafs")
        self.assertEqual(response.data["name"], "Hafs")
