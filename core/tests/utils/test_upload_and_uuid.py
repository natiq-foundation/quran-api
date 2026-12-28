"""Coverage for core.utils.validate_uuid and upload_mp3_to_s3.

``validate_uuid`` raises a DRF ValidationError for a malformed value.
``upload_mp3_to_s3`` rejects a missing S3 endpoint, rejects a non-mp3
extension, reuses an existing file with the same hash, and otherwise
stores the object through ``Storage`` and creates a File row.

S3 writes are mocked. Failures are left failing. Nothing here is skipped
or marked xfail, and these tests do not change the application code.
"""

import hashlib
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from core.models import File
from core.utils import upload_mp3_to_s3, validate_uuid

User = get_user_model()


def mp3_file(name="clip.mp3", content=b"fake-mp3-bytes"):
    return SimpleUploadedFile(name, content, content_type="audio/mpeg")


@override_settings(
    AWS_S3_ENDPOINT_URL="http://s3.example",
    AWS_STORAGE_BUCKET_NAME="bucket",
)
class ValidateUuidTests(TestCase):
    def test_accepts_a_valid_uuid(self):
        validate_uuid(str(uuid.uuid4()))

    def test_rejects_an_invalid_uuid(self):
        with self.assertRaises(ValidationError) as raised:
            validate_uuid("not-a-uuid")
        self.assertEqual(str(raised.exception.detail["error"]), "Invalid UUID.")


@override_settings(
    AWS_S3_ENDPOINT_URL="http://s3.example",
    AWS_STORAGE_BUCKET_NAME="bucket",
)
class UploadMp3Tests(TestCase):
    def setUp(self):
        self.uploader = User.objects.create_user(
            username="uploader",
            email="uploader@example.com",
            password="uploader-password",
            display_name="uploader",
        )

    def test_missing_endpoint_raises_value_error(self):
        with override_settings(AWS_S3_ENDPOINT_URL=""):
            with self.assertRaises(ValueError) as raised:
                upload_mp3_to_s3(mp3_file(), self.uploader)
        self.assertIn("AWS_S3_ENDPOINT_URL", str(raised.exception))
        self.assertEqual(File.objects.count(), 0)

    def test_non_mp3_file_is_rejected(self):
        uploaded = SimpleUploadedFile("clip.wav", b"not-mp3", content_type="audio/wav")
        with patch("core.utils.Storage") as storage:
            with self.assertRaises(ValueError) as raised:
                upload_mp3_to_s3(uploaded, self.uploader)
        self.assertIn("Expected mp3", str(raised.exception))
        storage.assert_not_called()
        self.assertEqual(File.objects.count(), 0)

    def test_upload_stores_the_file_and_creates_a_record(self):
        uploaded = mp3_file()
        digest = hashlib.sha256(b"fake-mp3-bytes").hexdigest()
        with patch("core.utils.Storage") as storage_cls:
            storage = storage_cls.return_value
            created = upload_mp3_to_s3(uploaded, self.uploader, folder="recitations")
        storage.save.assert_called_once()
        saved_name, saved_file = storage.save.call_args[0]
        self.assertTrue(saved_name.endswith(".mp3"))
        self.assertEqual(saved_file, uploaded)
        self.assertEqual(storage.location, "recitations")
        self.assertEqual(created.file_hash, digest)
        self.assertEqual(created.format, "mp3")
        self.assertEqual(created.upload_name, "clip.mp3")
        self.assertEqual(created.uploader_id, self.uploader.id)
        self.assertEqual(created.size, len(b"fake-mp3-bytes"))
        self.assertEqual(File.objects.count(), 1)

    def test_duplicate_hash_reuses_the_existing_file(self):
        first = mp3_file(content=b"same-bytes")
        with patch("core.utils.Storage") as storage_cls:
            original = upload_mp3_to_s3(first, self.uploader)
            storage_cls.return_value.save.reset_mock()
            reused = upload_mp3_to_s3(mp3_file(name="other.mp3", content=b"same-bytes"), self.uploader)
        self.assertEqual(reused.pk, original.pk)
        storage_cls.return_value.save.assert_not_called()
        self.assertEqual(File.objects.count(), 1)

    def test_s3_failure_is_wrapped_in_value_error(self):
        with patch("core.utils.Storage") as storage_cls:
            storage_cls.return_value.save.side_effect = Exception("bucket missing")
            with self.assertRaises(ValueError) as raised:
                upload_mp3_to_s3(mp3_file(), self.uploader)
        self.assertIn("S3 upload failed", str(raised.exception))
        self.assertEqual(File.objects.count(), 0)
