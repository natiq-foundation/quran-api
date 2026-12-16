"""Tests for the forced_alignment_result Celery task.

The track upload builds the additional payload and enqueues forced alignment
from RecitationViewSet.track:

    additional = {
        "recitation_id": str(recitation.id),
        "surah_id": str(surah.id),
        "file_s3_id": str(new_file.s3_uuid),
        "word_ids": [str(w.id) for w in words],
        "user_id": request.user.id,
    }

``words`` there is the surah's words ordered by ayah number, then id. The
upload also creates the RecitationSurah (file and duration) before the task
runs. The alignment service later calls ``forced_alignment_result`` with the
URL of a JSON document that echoes ``additional`` and a ``results`` list.
These tests call the task directly and mock ``quran.tasks.requests.get``.
JSON objects carry string ids, which is what ``response.json()`` returns.
"""

import json
import uuid
from datetime import time, timedelta
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import File, Notification
from quran.models import (
    Ayah,
    RasmOlMushaf,
    Recitation,
    RecitationSurah,
    RecitationSurahTimestamp,
    Surah,
    Transmission,
    Word,
)
from quran.tasks import forced_alignment_result

User = get_user_model()

ALIGNMENT_URL = "https://alignment.example/jobs/result.json"

# Chosen so id order is not ayah order: late < a < b, but ayah 1 holds a, b.
OUTSIDER_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
LATE_ID = uuid.UUID("00000000-0000-4000-8000-000000000002")
WORD_A_ID = uuid.UUID("00000000-0000-4000-8000-000000000003")
WORD_B_ID = uuid.UUID("00000000-0000-4000-8000-000000000004")


def json_response(payload=None, *, status=200, body=None):
    response = requests.Response()
    response.status_code = status
    response.url = ALIGNMENT_URL
    if body is None:
        body = json.dumps(payload).encode()
    response._content = body
    response.headers["Content-Type"] = "application/json"
    return response


class ForcedAlignmentResultTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="reciter",
            email="reciter@example.com",
            password="reciter-password",
            display_name="Reciter",
        )
        mushaf = RasmOlMushaf.objects.create(
            creator=self.user,
            slug=f"hafs-{uuid.uuid4().hex[:10]}",
            name="Hafs",
        )
        transmission = Transmission.objects.create(
            creator=self.user,
            rasm_ol_mushaf=mushaf,
            slug=f"hafs-{uuid.uuid4().hex[:10]}",
            name="Hafs an Asim",
        )
        self.surah = Surah.objects.create(creator=self.user, number=1, period="makki")
        other_surah = Surah.objects.create(creator=self.user, number=2, period="madani")
        Ayah.objects.bulk_create(
            [
                Ayah(creator=self.user, surah=self.surah, number=1, sajdah="none"),
                Ayah(creator=self.user, surah=self.surah, number=2, sajdah="none"),
                Ayah(creator=self.user, surah=other_surah, number=1, sajdah="none"),
            ]
        )
        ayah_a = Ayah.objects.get(surah=self.surah, number=1)
        ayah_late = Ayah.objects.get(surah=self.surah, number=2)
        other_ayah = Ayah.objects.get(surah=other_surah, number=1)
        self.outsider = Word.objects.create(
            id=OUTSIDER_ID, creator=self.user, ayah=other_ayah
        )
        self.word_late = Word.objects.create(
            id=LATE_ID, creator=self.user, ayah=ayah_late
        )
        self.word_a = Word.objects.create(id=WORD_A_ID, creator=self.user, ayah=ayah_a)
        self.word_b = Word.objects.create(id=WORD_B_ID, creator=self.user, ayah=ayah_a)
        self.audio = File.objects.create(
            format="mp3",
            size=128,
            s3_uuid=uuid.uuid4(),
            upload_name="001.mp3",
            uploader=self.user,
        )
        self.recitation = Recitation.objects.create(
            creator=self.user,
            transmission=transmission,
            reciter_account=self.user,
            recitation_type="murattal",
        )
        # The upload inserts this row, including duration, before enqueueing.
        self.track = RecitationSurah.objects.create(
            recitation=self.recitation,
            surah=self.surah,
            file=self.audio,
            duration=timedelta(seconds=90),
        )
        self.assertLess(self.outsider.id, self.word_late.id)
        self.assertLess(self.word_late.id, self.word_a.id)
        self.assertLess(self.word_a.id, self.word_b.id)

    def upload_additional(self, word_ids, *, include_user=True, **overrides):
        """Same keys the track upload stores. Values are JSON scalars."""
        additional = {
            "recitation_id": str(self.recitation.id),
            "surah_id": str(self.surah.id),
            "file_s3_id": str(self.audio.s3_uuid),
            "word_ids": [str(word_id) for word_id in word_ids],
            "user_id": str(self.user.id),
        }
        if not include_user:
            del additional["user_id"]
        additional.update(overrides)
        return additional

    def run_task(self, payload=None, *, status=200, body=None, error=None):
        with patch("quran.tasks.requests.get") as mock_get:
            if error is not None:
                mock_get.side_effect = error
            else:
                mock_get.return_value = json_response(payload, status=status, body=body)
            result = forced_alignment_result.run(ALIGNMENT_URL)
            mock_get.assert_called_once_with(ALIGNMENT_URL, timeout=30)
        return result

    def stamps_by_word(self):
        return {
            stamp.word_id: stamp for stamp in RecitationSurahTimestamp.objects.all()
        }

    def assert_failure(self, result):
        self.assertIsInstance(result, str)
        self.assertTrue(
            result.startswith("Failed to generate timestamps:"),
            result,
        )

    def assert_no_notifications(self):
        self.assertEqual(Notification.objects.count(), 0)

    def failure_notification(self):
        note = Notification.objects.get()
        self.assertEqual(note.user_id, self.user.id)
        self.assertEqual(note.message_type, Notification.MESSAGE_TYPE_FAILED)
        self.assertEqual(
            note.resource_controller, "quran.tasks.forced_alignment_result"
        )
        self.assertEqual(note.resource_action, "")
        self.assertEqual(note.status, Notification.STATUS_NOTHING)
        self.assertEqual(note.description, "Failed to generate recitation timestamps")
        self.assertTrue(
            note.message.startswith("Failed to generate recitation timestamps:")
        )
        return note

    def assert_success_notification(self):
        note = Notification.objects.get()
        self.assertEqual(note.user_id, self.user.id)
        self.assertEqual(note.message_type, Notification.MESSAGE_TYPE_SUCCESS)
        self.assertEqual(note.resource_controller, "recitations")
        self.assertEqual(note.resource_action, "")
        self.assertEqual(note.status, Notification.STATUS_NOTHING)
        self.assertEqual(note.description, "Recitation timestamps generated")
        self.assertEqual(note.resource_uuid, self.recitation.id)
        self.assertEqual(
            note.message,
            f"Recitation timestamps generated for recitation {self.recitation.id}.",
        )

    def test_upload_keys_apply_timestamps_in_word_ids_order(self):
        # Reverse of both id order (late, a, b) and ayah order (a, b, late).
        # Result text does not match any word; pairing is positional.
        word_ids = [self.word_late.id, self.word_b.id, self.word_a.id]
        payload = {
            "additional": self.upload_additional(word_ids),
            "results": [
                {"start": 90.5, "end": 125.25, "text": "not-this-word"},
                {"start": 130.0, "end": 140.5, "text": "nor-this"},
                {"start": 150.0, "text": "still-no"},
            ],
        }

        result = self.run_task(payload)

        self.assertEqual(result, "Timestamps generated successfully for 3 words")
        stamps = self.stamps_by_word()
        self.assertEqual(
            set(stamps), {self.word_late.id, self.word_b.id, self.word_a.id}
        )
        self.assertEqual(stamps[self.word_late.id].start_time, time(0, 1, 30, 500000))
        self.assertEqual(stamps[self.word_late.id].end_time, time(0, 2, 5, 250000))
        self.assertEqual(stamps[self.word_b.id].start_time, time(0, 2, 10))
        self.assertEqual(stamps[self.word_b.id].end_time, time(0, 2, 20, 500000))
        self.assertEqual(stamps[self.word_a.id].start_time, time(0, 2, 30))
        self.assertIsNone(stamps[self.word_a.id].end_time)
        self.assertEqual(
            list(
                RecitationSurahTimestamp.objects.order_by("start_time").values_list(
                    "word_id", flat=True
                )
            ),
            word_ids,
        )
        self.track.refresh_from_db()
        self.assertEqual(self.track.file_id, self.audio.id)
        self.assert_success_notification()

    def test_missing_word_ids_use_surah_words_in_natural_order(self):
        additional = self.upload_additional([])
        del additional["word_ids"]
        payload = {
            "additional": additional,
            "results": [
                {"start": 1.0, "end": 1.5},
                {"start": 2.0, "end": 2.5},
                {"start": 3.0, "end": 3.5},
            ],
        }

        result = self.run_task(payload)

        self.assertEqual(result, "Timestamps generated successfully for 3 words")
        stamps = self.stamps_by_word()
        # Ayah number, then id. The lower id on ayah 2 must not come first,
        # and the word from the other surah must not be included.
        self.assertEqual(
            set(stamps),
            {self.word_a.id, self.word_b.id, self.word_late.id},
        )
        self.assertEqual(stamps[self.word_a.id].start_time, time(0, 0, 1))
        self.assertEqual(stamps[self.word_a.id].end_time, time(0, 0, 1, 500000))
        self.assertEqual(stamps[self.word_b.id].start_time, time(0, 0, 2))
        self.assertEqual(stamps[self.word_b.id].end_time, time(0, 0, 2, 500000))
        self.assertEqual(stamps[self.word_late.id].start_time, time(0, 0, 3))
        self.assertEqual(stamps[self.word_late.id].end_time, time(0, 0, 3, 500000))
        self.assert_success_notification()

    def test_missing_word_id_leaves_a_hole_and_does_not_shift(self):
        missing_id = uuid.uuid4()
        word_ids = [self.word_a.id, missing_id, self.word_b.id]
        payload = {
            "additional": self.upload_additional(word_ids),
            "results": [
                {"start": 4.0, "end": 4.5},
                {"start": 8.0, "end": 8.5},
                {"start": 16.0, "end": 16.5},
            ],
        }

        result = self.run_task(payload)

        self.assertEqual(result, "Timestamps generated successfully for 2 words")
        stamps = self.stamps_by_word()
        self.assertEqual(set(stamps), {self.word_a.id, self.word_b.id})
        self.assertEqual(stamps[self.word_a.id].start_time, time(0, 0, 4))
        self.assertEqual(stamps[self.word_a.id].end_time, time(0, 0, 4, 500000))
        # The middle result stays on the missing id; word_b keeps the third.
        self.assertEqual(stamps[self.word_b.id].start_time, time(0, 0, 16))
        self.assertEqual(stamps[self.word_b.id].end_time, time(0, 0, 16, 500000))
        self.assert_success_notification()

    def test_unknown_file_s3_id_still_saves_timestamps(self):
        payload = {
            "additional": self.upload_additional(
                [self.word_a.id],
                file_s3_id=str(uuid.uuid4()),
            ),
            "results": [{"start": 5.0, "end": 6.0, "text": "ignored"}],
        }

        result = self.run_task(payload)

        self.assertEqual(result, "Timestamps generated successfully for 1 words")
        stamp = RecitationSurahTimestamp.objects.get()
        self.assertEqual(stamp.word_id, self.word_a.id)
        self.assertEqual(stamp.start_time, time(0, 0, 5))
        self.assertEqual(stamp.end_time, time(0, 0, 6))
        self.track.refresh_from_db()
        self.assertEqual(self.track.file_id, self.audio.id)
        self.assert_success_notification()

    def test_unknown_recitation_id_returns_failure_and_notifies_user(self):
        missing_id = uuid.uuid4()
        payload = {
            "additional": self.upload_additional(
                [self.word_a.id],
                recitation_id=str(missing_id),
            ),
            "results": [{"start": 1.0, "end": 2.0}],
        }

        result = self.run_task(payload)

        self.assert_failure(result)
        self.assertIn(f"Recitation with id {missing_id} not found", result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        note = self.failure_notification()
        self.assertEqual(note.resource_uuid, missing_id)
        self.assertIn(f"Recitation with id {missing_id} not found", note.message)

    def test_unknown_surah_id_returns_failure_and_notifies_user(self):
        missing_id = uuid.uuid4()
        payload = {
            "additional": self.upload_additional(
                [self.word_a.id],
                surah_id=str(missing_id),
            ),
            "results": [{"start": 1.0, "end": 2.0}],
        }

        result = self.run_task(payload)

        self.assert_failure(result)
        self.assertIn(f"Surah with id {missing_id} not found", result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        note = self.failure_notification()
        self.assertEqual(note.resource_uuid, self.recitation.id)
        self.assertIn(f"Surah with id {missing_id} not found", note.message)

    def test_unknown_word_ids_return_failure_and_notify_user(self):
        missing_id = uuid.uuid4()
        payload = {
            "additional": self.upload_additional([missing_id]),
            "results": [{"start": 1.0, "end": 2.0}],
        }

        result = self.run_task(payload)

        self.assert_failure(result)
        self.assertIn(f"No words found for surah {self.surah.id}", result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        note = self.failure_notification()
        self.assertEqual(note.resource_uuid, self.recitation.id)
        self.assertIn(f"No words found for surah {self.surah.id}", note.message)

    def test_success_without_user_id_skips_notification(self):
        payload = {
            "additional": self.upload_additional([self.word_a.id], include_user=False),
            "results": [{"start": 1.0, "end": 2.0}],
        }

        result = self.run_task(payload)

        self.assertEqual(result, "Timestamps generated successfully for 1 words")
        stamp = RecitationSurahTimestamp.objects.get()
        self.assertEqual(stamp.word_id, self.word_a.id)
        self.assertEqual(stamp.start_time, time(0, 0, 1))
        self.assertEqual(stamp.end_time, time(0, 0, 2))
        self.assert_no_notifications()

    def test_parsed_failure_without_user_id_skips_notification(self):
        missing_id = uuid.uuid4()
        payload = {
            "additional": self.upload_additional(
                [self.word_a.id],
                include_user=False,
                recitation_id=str(missing_id),
            ),
            "results": [{"start": 1.0, "end": 2.0}],
        }

        result = self.run_task(payload)

        self.assert_failure(result)
        self.assertIn(f"Recitation with id {missing_id} not found", result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        self.assert_no_notifications()

    def test_download_request_error_returns_failure_without_notification(self):
        # user_id is inside the document, so a failed GET cannot know it.
        result = self.run_task(error=requests.ConnectionError("connection refused"))

        self.assert_failure(result)
        self.assertIn("connection refused", result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        self.assert_no_notifications()

    def test_download_non_200_returns_failure_without_notification(self):
        result = self.run_task(
            payload={"additional": self.upload_additional([self.word_a.id])},
            status=503,
        )

        self.assert_failure(result)
        self.assertIn("503", result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        self.assert_no_notifications()

    def test_download_invalid_json_returns_failure_without_notification(self):
        result = self.run_task(body=b"not-json")

        self.assert_failure(result)
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        self.assert_no_notifications()

    def test_legacy_uuid_keys_do_not_match_upload_payload(self):
        payload = {
            "additional": {
                "recitation_uuid": str(self.recitation.id),
                "surah_uuid": str(self.surah.id),
                "file_s3_uuid": str(self.audio.s3_uuid),
                "word_uuids": [
                    str(self.word_a.id),
                    str(self.word_b.id),
                    str(self.word_late.id),
                ],
                "user_id": str(self.user.id),
            },
            "results": [
                {"start": 1.0, "end": 2.0, "text": "a"},
                {"start": 2.0, "end": 3.0, "text": "b"},
                {"start": 3.0, "end": 4.0, "text": "c"},
            ],
        }

        result = self.run_task(payload)

        self.assert_failure(result)
        self.assertIn(
            "recitation_id and surah_id are required in additional",
            result,
        )
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)
        note = self.failure_notification()
        self.assertIsNone(note.resource_uuid)
        self.assertIn(
            "recitation_id and surah_id are required in additional",
            note.message,
        )
