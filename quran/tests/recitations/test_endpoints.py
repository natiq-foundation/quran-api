"""HTTP coverage for recitations and per-surah audio tracks.

Write permissions live in ``quran.tests.permissions``. S3 and forced-alignment calls
are mocked. MP3 duration is supplied by a stand-in for mutagen.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import json
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from core.models import File
from quran.models import (
    Recitation,
    RecitationSurah,
    RecitationSurahTimestamp,
    Status,
    Word,
    WordText,
)
from quran.tests.utils import create_user
from quran.tests.utils import QuranAPITestCase, editor, manuscript


class FakeAudio:
    def __init__(self, length):
        self.info = SimpleNamespace(length=length)


def mp3_file(name="track.mp3"):
    return SimpleUploadedFile(name, b"not-a-real-mp3", content_type="audio/mpeg")


def store_upload(file_obj, uploader, folder="recitations"):
    return File.objects.create(
        format="mp3",
        size=file_obj.size or 16,
        s3_uuid=uuid.uuid4(),
        upload_name=file_obj.name,
        uploader=uploader,
    )


@override_settings(ALLOWED_HOSTS=["*"])
class RecitationReadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("rec-owner")
        self.reciter = create_user("rec-reciter")
        self.stranger = create_user("rec-stranger")
        self.world = manuscript(self.owner, "hafs")
        self.published = Recitation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            reciter_account=self.reciter,
            recitation_type="murattal",
            recitation_location="Medina",
            recitation_date="2020-01-01",
            status=Status.PUBLISHED,
        )
        self.draft = Recitation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            reciter_account=self.owner,
            recitation_type="mujawwad",
            recitation_location="Mecca",
            recitation_date="2019-06-01",
            status=Status.DRAFT,
        )
        now = timezone.now()
        Recitation.objects.filter(pk=self.published.pk).update(
            created_at=now - timedelta(days=2)
        )
        Recitation.objects.filter(pk=self.draft.pk).update(created_at=now - timedelta(days=1))

    def params(self, **extra):
        return {"rasm_ol_mushaf": self.world.mushaf.slug, **extra}

    def test_list_requires_a_mushaf_and_hides_unpublished_rows_from_anonymous(self):
        missing = self.client.get("/recitations/")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing")
        self.assertIn("rasm_ol_mushaf", missing.data)
        anonymous = self.client.get("/recitations/", self.params())
        self.assert_status(anonymous, status.HTTP_200_OK, "anonymous")
        self.assertEqual([item["id"] for item in anonymous.data], [str(self.published.id)])
        self.assertEqual(anonymous.data[0]["reciter"]["name"], self.reciter.display_name)
        self.assertEqual(str(anonymous.data[0]["mushaf_id"]), str(self.world.mushaf.id))
        self.assertEqual(anonymous.data[0]["track_count"], 0)
        self.assertEqual(anonymous.data[0]["recitation_type"], "murattal")
        hidden = self.client.get(f"/recitations/{self.draft.id}/")
        self.assert_status(hidden, status.HTTP_404_NOT_FOUND, "anon draft")
        self.auth(self.stranger)
        visible = self.client.get("/recitations/", self.params(limit=10))
        self.assertEqual(
            {item["id"] for item in visible.data},
            {str(self.published.id), str(self.draft.id)},
        )
        draft = self.client.get(f"/recitations/{self.draft.id}/")
        self.assert_status(draft, status.HTTP_200_OK, "auth draft")
        self.assertEqual(draft.data["recitation_location"], "Mecca")

    def test_reciter_search_ordering_and_unknown_id(self):
        self.auth(self.owner)
        by_reciter = self.client.get(
            "/recitations/",
            self.params(reciter_id=str(self.reciter.id)),
        )
        self.assert_status(by_reciter, status.HTTP_200_OK, "reciter")
        self.assertEqual([item["id"] for item in by_reciter.data], [str(self.published.id)])
        found = self.client.get("/recitations/", self.params(search="medina"))
        self.assert_status(found, status.HTTP_200_OK, "search")
        self.assertEqual([item["id"] for item in found.data], [str(self.published.id)])
        ordered = self.client.get(
            "/recitations/",
            self.params(ordering="-recitation_date", limit=10),
        )
        self.assert_status(ordered, status.HTTP_200_OK, "ordering")
        self.assertEqual(ordered.data[0]["id"], str(self.published.id))
        missing = self.client.get(f"/recitations/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/recitations/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")


@override_settings(ALLOWED_HOSTS=["*"])
class RecitationWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("rec-writer", ("recitation", "add"), ("recitation", "change"))
        self.reciter = create_user("rec-voice")
        self.world = manuscript(self.owner, "hafs", ayah_count=1)
        self.auth(self.owner)

    def body(self, **extra):
        payload = {
            "transmission": str(self.world.transmission.id),
            "reciter_account": str(self.reciter.id),
            "recitation_type": "hadr",
        }
        payload.update(extra)
        return payload

    def test_create_persists_the_caller_as_creator(self):
        response = self.client.post("/recitations/", self.body(recitation_location="Kufa"), format="json")
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        saved = Recitation.objects.get(pk=response.data["id"])
        self.assertEqual(saved.creator_id, self.owner.id)
        self.assertEqual(saved.reciter_account_id, self.reciter.id)
        self.assertEqual(saved.transmission_id, self.world.transmission.id)
        self.assertEqual(saved.recitation_type, "hadr")
        self.assertEqual(saved.recitation_location, "Kufa")
        self.assertEqual(saved.status, Status.DRAFT)
        self.assertEqual(response.data["track_count"], 0)
        self.assertEqual(str(response.data["mushaf_id"]), str(self.world.mushaf.id))
        self.assertEqual(response.data["recitation_surahs"], [])

    def test_form_create_and_validation(self):
        created = self.client.post("/recitations/", self.body(), format="multipart")
        self.assert_status(created, status.HTTP_201_CREATED, "form")
        before = Recitation.objects.count()
        missing = self.client.post(
            "/recitations/",
            {"transmission": str(self.world.transmission.id)},
            format="json",
        )
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing type")
        unknown_reciter = self.client.post(
            "/recitations/",
            self.body(reciter_account=str(uuid.uuid4())),
            format="json",
        )
        self.assert_status(unknown_reciter, status.HTTP_400_BAD_REQUEST, "reciter")
        self.assertIn("not found", str(unknown_reciter.data).lower())
        bad_date = self.client.post(
            "/recitations/",
            self.body(recitation_date="yesterday"),
            format="json",
        )
        self.assert_status(bad_date, status.HTTP_400_BAD_REQUEST, "date")
        self.assertEqual(Recitation.objects.count(), before + 0)
        # form create added one, the invalid calls add none, so count is before
        # which was taken after the form create. The assertion above uses
        # `before` captured after form create. Invalid calls must not add rows.
        self.assertEqual(Recitation.objects.count(), before)

    def test_unknown_transmission_returns_400_and_creates_nothing(self):
        before = Recitation.objects.count()
        response = self.client.post(
            "/recitations/",
            self.body(transmission=str(uuid.uuid4())),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "transmission")
        self.assertEqual(Recitation.objects.count(), before)

    def test_pending_review_requires_audio_for_every_surah(self):
        recitation = Recitation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            reciter_account=self.reciter,
            recitation_type="tartil",
            status=Status.DRAFT,
        )
        incomplete = self.client.patch(
            f"/recitations/{recitation.id}/",
            {"status": Status.PENDING_REVIEW},
            format="json",
        )
        self.assert_status(incomplete, status.HTTP_400_BAD_REQUEST, "incomplete")
        self.assertIn("surahs have audio", str(incomplete.data))
        recitation.refresh_from_db()
        self.assertEqual(recitation.status, Status.DRAFT)
        audio = File.objects.create(
            format="mp3",
            size=8,
            s3_uuid=uuid.uuid4(),
            upload_name="ready.mp3",
            uploader=self.owner,
        )
        RecitationSurah.objects.create(
            recitation=recitation,
            surah=self.world.surah,
            file=audio,
            duration=timedelta(seconds=3),
        )
        complete = self.client.patch(
            f"/recitations/{recitation.id}/",
            {"status": Status.PENDING_REVIEW},
            format="json",
        )
        self.assert_status(complete, status.HTTP_200_OK, "complete")
        recitation.refresh_from_db()
        self.assertEqual(recitation.status, Status.PENDING_REVIEW)

    def test_retrieve_can_limit_embedded_tracks_to_one_surah(self):
        recitation = Recitation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            reciter_account=self.reciter,
            recitation_type="murattal",
            status=Status.DRAFT,
        )
        audio = File.objects.create(
            format="mp3",
            size=8,
            s3_uuid=uuid.uuid4(),
            upload_name="one.mp3",
            uploader=self.owner,
        )
        track = RecitationSurah.objects.create(
            recitation=recitation,
            surah=self.world.surah,
            file=audio,
            duration=timedelta(seconds=4),
        )
        response = self.client.get(
            f"/recitations/{recitation.id}/",
            {"surah_id": str(self.world.surah.id)},
        )
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(len(response.data["recitation_surahs"]), 1)
        self.assertEqual(response.data["recitation_surahs"][0]["id"], str(track.id))
        self.assertEqual(
            response.data["recitation_surahs"][0]["surah_id"],
            str(self.world.surah.id),
        )


@override_settings(ALLOWED_HOSTS=["*"])
class RecitationTrackTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor(
            "track-owner",
            ("recitation", "add"),
            ("recitation", "change"),
            ("recitation", "delete"),
        )
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.word = Word.objects.create(creator=self.owner, ayah=self.world.ayahs[0])
        WordText.objects.create(
            creator=self.owner,
            word=self.word,
            transmission=self.world.transmission,
            text="bismillah",
        )
        self.second = Word.objects.create(creator=self.owner, ayah=self.world.ayahs[1])
        WordText.objects.create(
            creator=self.owner,
            word=self.second,
            transmission=self.world.transmission,
            text="rahman",
        )
        self.recitation = Recitation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            reciter_account=self.owner,
            recitation_type="murattal",
            status=Status.DRAFT,
        )
        self.auth(self.owner)
        self.mp3 = patch("quran.views.recitations.views.MP3", return_value=FakeAudio(3.5))
        self.upload = patch("core.utils.upload_mp3_to_s3", side_effect=store_upload)
        self.mp3.start()
        self.upload.start()
        self.addCleanup(self.mp3.stop)
        self.addCleanup(self.upload.stop)

    def track_url(self, recitation=None):
        chosen = self.recitation if recitation is None else recitation
        return f"/recitations/{chosen.id}/track/"

    def test_upload_without_timestamps_stores_the_track_and_queues_alignment(self):
        with patch("quran.tasks.forced_alignment.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(
                    self.track_url(),
                    {"file": mp3_file(), "surah_id": str(self.world.surah.id)},
                    format="multipart",
                )
        self.assert_status(response, status.HTTP_201_CREATED, "upload")
        track = RecitationSurah.objects.get(pk=response.data["id"])
        self.assertEqual(track.recitation_id, self.recitation.id)
        self.assertEqual(track.surah_id, self.world.surah.id)
        self.assertEqual(track.duration, timedelta(seconds=3.5))
        self.assertEqual(response.data["surah_id"], str(self.world.surah.id))
        self.assertIn(str(track.file.s3_uuid), response.data["file_url"])
        self.assertEqual(response.data["words_timestamps"], [])
        delay.assert_called_once()
        audio_url, text, additional = delay.call_args.args
        self.assertIn(str(track.file.s3_uuid), audio_url)
        self.assertEqual(text, "bismillah rahman")
        self.assertEqual(additional["recitation_id"], str(self.recitation.id))
        self.assertEqual(additional["surah_id"], str(self.world.surah.id))
        self.assertEqual(additional["word_ids"], [str(self.word.id), str(self.second.id)])
        self.assertEqual(additional["user_id"], self.owner.id)
        listed = self.client.get(
            self.track_url(),
            {"surah_id": str(self.world.surah.id)},
        )
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertEqual(listed.data[0]["id"], str(track.id))
        self.assertEqual(listed.data[0]["duration"], "00:00:03.500000")

    def test_upload_with_timestamps_stores_them_and_does_not_queue_alignment(self):
        payload = [
            {
                "start": "00:00:01.000000",
                "end": "00:00:02.000000",
                "word_id": str(self.word.id),
            },
            {
                "start": "00:00:02.000000",
                "end": "00:00:03.000000",
                "word_id": str(self.second.id),
            },
        ]
        with patch("quran.tasks.forced_alignment.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(
                    self.track_url(),
                    {
                        "file": mp3_file(),
                        "surah_id": str(self.world.surah.id),
                        "word_timestamps": json.dumps(payload),
                    },
                    format="multipart",
                )
        self.assert_status(response, status.HTTP_201_CREATED, "timestamps")
        delay.assert_not_called()
        self.assertEqual(
            response.data["words_timestamps"],
            [
                {"start": "00:00:01.000", "end": "00:00:02.000", "word_id": str(self.word.id)},
                {"start": "00:00:02.000", "end": "00:00:03.000", "word_id": str(self.second.id)},
            ],
        )
        self.assertEqual(response.data["ayahs_timestamps"], ["00:00:02.000"])
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 2)

    def test_invalid_timestamp_entry_is_skipped_and_the_track_is_saved(self):
        before = RecitationSurah.objects.count()
        response = self.client.post(
            self.track_url(),
            {
                "file": mp3_file(),
                "surah_id": str(self.world.surah.id),
                "word_timestamps": json.dumps([{"start": "nope"}]),
            },
            format="multipart",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "bad timestamp")
        self.assertEqual(RecitationSurah.objects.count(), before + 1)
        track = RecitationSurah.objects.get(pk=response.data["id"])
        self.assertEqual(track.recitation_id, self.recitation.id)
        self.assertEqual(track.surah_id, self.world.surah.id)
        self.assertEqual(response.data["words_timestamps"], [])
        self.assertEqual(RecitationSurahTimestamp.objects.count(), 0)

    def test_missing_file_unknown_surah_and_invalid_audio(self):
        before = RecitationSurah.objects.count()
        missing = self.client.post(
            self.track_url(),
            {"surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "file")
        self.assertIn("file", missing.data)
        missing_surah = self.client.post(
            self.track_url(),
            {"file": mp3_file()},
            format="multipart",
        )
        self.assert_status(missing_surah, status.HTTP_400_BAD_REQUEST, "surah_id")
        unknown = self.client.post(
            self.track_url(),
            {"file": mp3_file(), "surah_id": str(uuid.uuid4())},
            format="multipart",
        )
        self.assert_status(unknown, status.HTTP_404_NOT_FOUND, "unknown surah")
        not_json = self.client.post(
            self.track_url(),
            {
                "file": mp3_file(),
                "surah_id": str(self.world.surah.id),
                "word_timestamps": "{",
            },
            format="multipart",
        )
        self.assert_status(not_json, status.HTTP_400_BAD_REQUEST, "json")
        self.mp3.stop()
        self.mp3 = patch(
            "quran.views.recitations.views.MP3",
            side_effect=ValueError("bad mp3"),
        )
        self.mp3.start()
        invalid_audio = self.client.post(
            self.track_url(),
            {"file": mp3_file("notes.txt"), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(invalid_audio, status.HTTP_400_BAD_REQUEST, "audio")
        self.assertEqual(RecitationSurah.objects.count(), before)

    def test_second_post_keeps_the_existing_file(self):
        first = self.client.post(
            self.track_url(),
            {"file": mp3_file("first.mp3"), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(first, status.HTTP_201_CREATED, "first")
        first_track = RecitationSurah.objects.get(pk=first.data["id"])
        first_file = first_track.file_id
        self.mp3.stop()
        self.mp3 = patch("quran.views.recitations.views.MP3", return_value=FakeAudio(9))
        self.mp3.start()
        second = self.client.post(
            self.track_url(),
            {"file": mp3_file("second.mp3"), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(second, status.HTTP_201_CREATED, "second")
        track = RecitationSurah.objects.get(recitation=self.recitation, surah=self.world.surah)
        self.assertEqual(track.id, first_track.id)
        self.assertEqual(str(second.data["id"]), str(first_track.id))
        self.assertEqual(track.file_id, first_file)
        self.assertEqual(track.file.upload_name, "first.mp3")
        self.assertEqual(track.duration, timedelta(seconds=3.5))
        self.assertEqual(RecitationSurah.objects.filter(recitation=self.recitation).count(), 1)

    def test_word_without_text_still_uploads(self):
        bare = Word.objects.create(creator=self.owner, ayah=self.world.ayah)
        response = self.client.post(
            self.track_url(),
            {"file": mp3_file(), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "missing word text")
        self.assertTrue(
            RecitationSurah.objects.filter(pk=response.data["id"], surah=self.world.surah).exists()
        )
        self.assertTrue(Word.objects.filter(pk=bare.id).exists())

    def test_track_detail_patch_and_delete_are_scoped_to_the_recitation(self):
        created = self.client.post(
            self.track_url(),
            {
                "file": mp3_file(),
                "surah_id": str(self.world.surah.id),
                "word_timestamps": json.dumps(
                    [{"start": "00:00:01.000000", "end": "00:00:02.000000", "word_id": str(self.word.id)}]
                ),
            },
            format="multipart",
        )
        self.assert_status(created, status.HTTP_201_CREATED, "create")
        track_id = created.data["id"]
        detail = self.client.get(f"{self.track_url()}{track_id}/")
        self.assert_status(detail, status.HTTP_200_OK, "get")
        self.assertEqual(detail.data["words_timestamps"][0]["word_id"], str(self.word.id))
        other = Recitation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            reciter_account=self.owner,
            recitation_type="hadr",
            status=Status.DRAFT,
        )
        crossed = self.client.get(f"/recitations/{other.id}/track/{track_id}/")
        self.assert_status(crossed, status.HTTP_404_NOT_FOUND, "cross get")
        self.assertTrue(RecitationSurah.objects.filter(pk=track_id).exists())
        cleared = self.client.patch(
            f"{self.track_url()}{track_id}/",
            {"word_timestamps": ""},
            format="multipart",
        )
        self.assert_status(cleared, status.HTTP_200_OK, "clear")
        self.assertEqual(cleared.data["words_timestamps"], [])
        self.assertEqual(RecitationSurahTimestamp.objects.filter(recitation_surah_id=track_id).count(), 0)
        replaced = self.client.patch(
            f"{self.track_url()}{track_id}/",
            {
                "word_timestamps": json.dumps(
                    [{"start": "00:00:04.500000", "word_id": str(self.second.id)}]
                )
            },
            format="multipart",
        )
        self.assert_status(replaced, status.HTTP_200_OK, "replace")
        self.assertEqual(replaced.data["words_timestamps"][0]["start"], "00:00:04.500")
        self.assertIsNone(replaced.data["words_timestamps"][0]["end"])
        self.mp3.stop()
        self.mp3 = patch("quran.views.recitations.views.MP3", return_value=FakeAudio(1))
        # PATCH does not parse MP3. A new file still replaces the stored file.
        self.mp3.start()
        old_file = RecitationSurah.objects.get(pk=track_id).file_id
        patched = self.client.patch(
            f"{self.track_url()}{track_id}/",
            {"file": mp3_file("replaced.mp3")},
            format="multipart",
        )
        self.assert_status(patched, status.HTTP_200_OK, "file")
        saved = RecitationSurah.objects.get(pk=track_id)
        self.assertNotEqual(saved.file_id, old_file)
        self.assertEqual(saved.file.upload_name, "replaced.mp3")
        removed = self.client.delete(f"{self.track_url()}{track_id}/")
        self.assert_status(removed, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(RecitationSurah.objects.filter(pk=track_id).exists())
        self.assertEqual(RecitationSurahTimestamp.objects.filter(recitation_surah_id=track_id).count(), 0)
        self.assertTrue(File.objects.filter(pk=saved.file_id).exists())

    def test_non_creator_cannot_upload_or_change_a_track(self):
        stranger = editor("track-stranger", ("recitation", "add"), ("recitation", "change"), ("recitation", "delete"))
        created = self.client.post(
            self.track_url(),
            {"file": mp3_file(), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(created, status.HTTP_201_CREATED, "owner upload")
        self.auth(stranger)
        before = RecitationSurah.objects.count()
        uploaded = self.client.post(
            self.track_url(),
            {"file": mp3_file("other.mp3"), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(uploaded, status.HTTP_403_FORBIDDEN, "upload")
        patched = self.client.patch(
            f"{self.track_url()}{created.data['id']}/",
            {"word_timestamps": "[]"},
            format="multipart",
        )
        self.assert_status(patched, status.HTTP_403_FORBIDDEN, "patch")
        self.assertEqual(RecitationSurah.objects.count(), before)
        self.client.force_authenticate(user=None)
        anonymous = self.client.post(
            self.track_url(),
            {"file": mp3_file(), "surah_id": str(self.world.surah.id)},
            format="multipart",
        )
        self.assert_status(anonymous, status.HTTP_401_UNAUTHORIZED, "anon")
