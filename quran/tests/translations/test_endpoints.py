"""HTTP coverage for translations, ayah translations, and translation import.

Write permissions live in ``quran.tests.permissions``. Import task behavior lives in
``quran.tests.mushafs.test_import``'s sibling task tests, not the HTTP action.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import json
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from quran.models import AyahTranslation, Status, Translation, Transmission
from quran.tests.utils import create_user
from quran.tests.utils import QuranAPITestCase, editor, make_mushaf, manuscript


@override_settings(ALLOWED_HOSTS=["*"])
class TranslationReadTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("tr-owner")
        self.stranger = create_user("tr-stranger")
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.published = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="en",
            status=Status.PUBLISHED,
            source="Published English",
        )
        self.draft = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.stranger,
            language="fa",
            status=Status.DRAFT,
            source="Draft Persian",
        )
        self.pending = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="ar",
            status=Status.PENDING_REVIEW,
            source="Pending Arabic",
        )
        AyahTranslation.objects.create(
            creator=self.owner,
            translation=self.published,
            ayah=self.world.ayahs[0],
            text="In the name",
            bismillah="In the name of God",
        )
        AyahTranslation.objects.create(
            creator=self.owner,
            translation=self.published,
            ayah=self.world.ayahs[1],
            text="The merciful",
        )
        now = timezone.now()
        Translation.objects.filter(pk=self.published.pk).update(created_at=now - timedelta(days=2))
        Translation.objects.filter(pk=self.draft.pk).update(created_at=now - timedelta(days=1))

    def params(self, **extra):
        return {"rasm_ol_mushaf": self.world.mushaf.slug, **extra}

    def test_list_requires_a_mushaf_slug(self):
        missing = self.client.get("/translations/")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing")
        self.assertIn("rasm_ol_mushaf", missing.data)
        unknown = self.client.get("/translations/", {"rasm_ol_mushaf": "missing"})
        self.assert_status(unknown, status.HTTP_200_OK, "unknown")
        self.assertEqual(unknown.data, [])

    def test_anonymous_hides_draft_and_pending_and_authenticated_sees_them(self):
        anonymous = self.client.get("/translations/", self.params())
        self.assert_status(anonymous, status.HTTP_200_OK, "anonymous")
        self.assertEqual([item["id"] for item in anonymous.data], [str(self.published.id)])
        self.assertEqual(anonymous.data[0]["language"], "en")
        self.assertEqual(anonymous.data[0]["translator"]["name"], self.owner.display_name)
        self.assertEqual(anonymous.data[0]["language_is_rtl"], False)
        self.assertEqual(str(anonymous.data[0]["transmission_id"]), str(self.world.transmission.id))
        self.auth(self.stranger)
        visible = self.client.get("/translations/", self.params(limit=10))
        self.assert_status(visible, status.HTTP_200_OK, "authenticated")
        self.assertEqual(
            {item["status"] for item in visible.data},
            {Status.PUBLISHED, Status.DRAFT, Status.PENDING_REVIEW},
        )
        hidden = self.client.get(f"/translations/{self.draft.id}/")
        self.client.force_authenticate(user=None)
        denied = self.client.get(f"/translations/{self.draft.id}/")
        self.assert_status(denied, status.HTTP_404_NOT_FOUND, "anon draft")
        self.assert_status(hidden, status.HTTP_200_OK, "auth draft")
        self.assertEqual(hidden.data["source"], "Draft Persian")
        self.assertTrue(hidden.data["language_is_rtl"])

    def test_language_search_ordering_and_pagination(self):
        self.auth(self.owner)
        persian = self.client.get("/translations/", self.params(language="fa"))
        self.assert_status(persian, status.HTTP_200_OK, "language")
        self.assertEqual([item["id"] for item in persian.data], [str(self.draft.id)])
        found = self.client.get("/translations/", self.params(search="merciful"))
        self.assert_status(found, status.HTTP_200_OK, "search")
        self.assertEqual([item["id"] for item in found.data], [str(self.published.id)])
        ordered = self.client.get("/translations/", self.params(ordering="-created_at", limit=10))
        self.assert_status(ordered, status.HTTP_200_OK, "ordering")
        self.assertEqual(ordered.data[0]["id"], str(self.pending.id))
        page = self.client.get("/translations/", self.params(limit=1, offset=0, ordering="created_at"))
        self.assert_status(page, status.HTTP_200_OK, "page")
        self.assertEqual(page.data[0]["id"], str(self.published.id))

    def test_unknown_id_is_404(self):
        self.auth(self.owner)
        missing = self.client.get(f"/translations/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/translations/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")


@override_settings(ALLOWED_HOSTS=["*"])
class TranslationWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor(
            "tr-writer",
            ("translation", "add"),
            ("translation", "change"),
        )
        self.owner.is_staff = True
        self.owner.save(update_fields=["is_staff"])
        self.translator = create_user("tr-translator")
        self.world = manuscript(self.owner, "hafs", ayah_count=1)
        self.auth(self.owner)

    def test_create_uses_the_existing_transmission(self):
        response = self.client.post(
            "/translations/",
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.translator.id),
                "language": "ur",
                "source": "Urdu source",
                "release_date": "2020-01-02",
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        saved = Translation.objects.get(pk=response.data["id"])
        self.assertEqual(saved.creator_id, self.owner.id)
        self.assertEqual(saved.translator_id, self.translator.id)
        self.assertEqual(saved.transmission_id, self.world.transmission.id)
        self.assertEqual(saved.language, "ur")
        self.assertEqual(saved.source, "Urdu source")
        self.assertEqual(saved.status, Status.DRAFT)
        self.assertEqual(str(saved.release_date), "2020-01-02")

    def test_create_makes_a_transmission_when_the_mushaf_has_none(self):
        bare = make_mushaf(self.owner, "bare")
        before = Transmission.objects.filter(rasm_ol_mushaf=bare).count()
        response = self.client.post(
            "/translations/",
            {
                "rasm_ol_mushaf_id": str(bare.id),
                "translator_id": str(self.translator.id),
                "language": "fr",
            },
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "new transmission")
        self.assertEqual(Transmission.objects.filter(rasm_ol_mushaf=bare).count(), before + 1)
        saved = Translation.objects.get(pk=response.data["id"])
        self.assertEqual(saved.transmission.rasm_ol_mushaf_id, bare.id)
        self.assertEqual(saved.transmission.creator_id, self.owner.id)

    def test_create_validation(self):
        before = Translation.objects.count()
        cases = (
            {"translator_id": str(self.translator.id), "language": "ur"},
            {"rasm_ol_mushaf_id": str(self.world.mushaf.id), "language": "ur"},
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.translator.id),
                "language": "not-a-language",
            },
            {
                "rasm_ol_mushaf_id": str(uuid.uuid4()),
                "translator_id": str(self.translator.id),
                "language": "ur",
            },
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(uuid.uuid4()),
                "language": "ur",
            },
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.translator.id),
                "language": "ur",
                "source": "s" * 301,
            },
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.translator.id),
                "language": "ur",
                "release_date": "yesterday",
            },
        )
        for body in cases:
            with self.subTest(body=sorted(body)):
                response = self.client.post("/translations/", body, format="json")
                self.assert_status(response, status.HTTP_400_BAD_REQUEST, "invalid")
        self.assertEqual(Translation.objects.count(), before)
        duplicate_setup = self.client.post(
            "/translations/",
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.translator.id),
                "language": "ur",
                "source": "s" * 300,
            },
            format="json",
        )
        self.assert_status(duplicate_setup, status.HTTP_201_CREATED, "boundary source")
        duplicate = self.client.post(
            "/translations/",
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.translator.id),
                "language": "ur",
            },
            format="json",
        )
        self.assert_status(duplicate, status.HTTP_400_BAD_REQUEST, "duplicate")

    def test_form_create(self):
        response = self.client.post(
            "/translations/",
            {
                "rasm_ol_mushaf_id": str(self.world.mushaf.id),
                "translator_id": str(self.owner.id),
                "language": "de",
                "source": "German",
            },
            format="multipart",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "form")
        self.assertEqual(Translation.objects.get(pk=response.data["id"]).language, "de")

    def test_pending_review_requires_every_ayah_and_then_saves(self):
        draft = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="id",
            status=Status.DRAFT,
        )
        incomplete = self.client.patch(
            f"/translations/{draft.id}/",
            {"status": Status.PENDING_REVIEW},
            format="json",
        )
        self.assert_status(incomplete, status.HTTP_400_BAD_REQUEST, "incomplete")
        self.assertIn("incomplete", str(incomplete.data))
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.DRAFT)
        AyahTranslation.objects.create(
            creator=self.owner,
            translation=draft,
            ayah=self.world.ayah,
            text="satu",
        )
        complete = self.client.patch(
            f"/translations/{draft.id}/",
            {"status": Status.PENDING_REVIEW},
            format="json",
        )
        self.assert_status(complete, status.HTTP_200_OK, "complete")
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.PENDING_REVIEW)

    def test_setting_primary_unsets_the_previous_primary_of_that_language(self):
        previous = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.translator,
            language="de",
            status=Status.DRAFT,
            is_primary=True,
        )
        current = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="de",
            status=Status.DRAFT,
            is_primary=False,
        )
        response = self.client.patch(
            f"/translations/{current.id}/",
            {"is_primary": True, "language": "de"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "primary")
        current.refresh_from_db()
        previous.refresh_from_db()
        self.assertTrue(current.is_primary)
        self.assertFalse(previous.is_primary)

    def test_setting_primary_with_no_existing_primary_succeeds(self):
        current = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="tr",
            status=Status.DRAFT,
            is_primary=False,
        )
        response = self.client.patch(
            f"/translations/{current.id}/",
            {"is_primary": True},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "first primary")
        current.refresh_from_db()
        self.assertTrue(current.is_primary)

    def test_put_missing_language_returns_400_and_leaves_the_row(self):
        draft = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="nl",
            status=Status.DRAFT,
            source="Dutch",
        )
        response = self.client.put(
            f"/translations/{draft.id}/",
            {"source": "Changed"},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "put")
        draft.refresh_from_db()
        self.assertEqual(draft.source, "Dutch")
        self.assertEqual(draft.language, "nl")

    def test_delete_removes_the_translation_and_its_ayah_rows(self):
        from quran.tests.utils import grant

        creator = grant(create_user("tr-deleter"), "translation", "delete")
        world = manuscript(creator, "delete-me", surah_number=4)
        translation = Translation.objects.create(
            creator=creator,
            transmission=world.transmission,
            translator=creator,
            language="sv",
            status=Status.DRAFT,
        )
        ayah_translation = AyahTranslation.objects.create(
            creator=creator,
            translation=translation,
            ayah=world.ayah,
            text="hej",
        )
        self.auth(creator)
        response = self.client.delete(f"/translations/{translation.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Translation.objects.filter(pk=translation.id).exists())
        self.assertFalse(AyahTranslation.objects.filter(pk=ayah_translation.id).exists())
        self.assertTrue(world.ayah.__class__.objects.filter(pk=world.ayah.id).exists())


@override_settings(ALLOWED_HOSTS=["*"])
class TranslationImportTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("tr-import", ("translation", "add"))
        self.owner.is_staff = True
        self.owner.save(update_fields=["is_staff"])
        self.auth(self.owner)

    def upload(self, name, content):
        return SimpleUploadedFile(name, content, content_type="application/json")

    @patch("quran.tasks.import_translation_task.delay")
    def test_json_upload_queues_the_task(self, delay):
        payload = {"language": "en", "ayahs": []}
        response = self.client.post(
            "/translations/import/",
            {"file": self.upload("translation.json", json.dumps(payload).encode())},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_202_ACCEPTED, "import")
        delay.assert_called_once()
        data, user_id = delay.call_args.args
        self.assertEqual(data, payload)
        self.assertEqual(user_id, self.owner.id)

    @patch("quran.tasks.import_translation_task.delay")
    def test_import_without_a_file_returns_400(self, delay):
        missing = self.client.post("/translations/import/", {}, format="multipart")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing")
        self.assertIn("No file", str(missing.data))
        delay.assert_not_called()

    @patch("quran.tasks.import_translation_task.delay")
    def test_import_rejects_non_json_invalid_and_oversize_files(self, delay):
        wrong = self.client.post(
            "/translations/import/",
            {"file": self.upload("notes.txt", b"{}")},
            format="multipart",
        )
        self.assert_status(wrong, status.HTTP_400_BAD_REQUEST, "txt")
        invalid = self.client.post(
            "/translations/import/",
            {"file": self.upload("translation.json", b"{")},
            format="multipart",
        )
        self.assert_status(invalid, status.HTTP_400_BAD_REQUEST, "invalid")
        huge = self.upload(
            "translation.json",
            b"{" + b" " * (30 * 1024 * 1024) + b"}",
        )
        oversize = self.client.post(
            "/translations/import/",
            {"file": huge},
            format="multipart",
        )
        self.assert_status(oversize, status.HTTP_400_BAD_REQUEST, "oversize")
        delay.assert_not_called()

    @patch("quran.tasks.import_translation_task.delay")
    def test_anonymous_and_user_without_add_cannot_import(self, delay):
        upload = {"file": self.upload("translation.json", b"{}")}
        self.client.force_authenticate(user=None)
        anonymous = self.client.post("/translations/import/", upload, format="multipart")
        self.assert_status(anonymous, status.HTTP_401_UNAUTHORIZED, "anon")
        self.auth(create_user("tr-nobody"))
        forbidden = self.client.post("/translations/import/", upload, format="multipart")
        self.assert_status(forbidden, status.HTTP_403_FORBIDDEN, "no add")
        delay.assert_not_called()


@override_settings(ALLOWED_HOSTS=["*"])
class AyahTranslationEndpointTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor(
            "ayah-tr",
            ("translation", "add"),
            ("translation", "change"),
        )
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.other = manuscript(self.owner, "warsh", surah_number=3, ayah_count=1)
        self.translation = Translation.objects.create(
            creator=self.owner,
            transmission=self.world.transmission,
            translator=self.owner,
            language="en",
            status=Status.DRAFT,
        )
        self.auth(self.owner)

    def ayah_url(self, ayah, translation=None):
        chosen = self.translation if translation is None else translation
        return f"/translations/{chosen.id}/ayahs/{ayah.id}/"

    def test_upsert_creates_then_updates_and_scopes_to_the_translation(self):
        created = self.client.post(
            self.ayah_url(self.world.ayahs[0]),
            {"text": "First", "bismillah": "Opening"},
            format="json",
        )
        self.assert_status(created, status.HTTP_201_CREATED, "create")
        self.assertEqual(created.data["text"], "First")
        self.assertEqual(created.data["bismillah"], "Opening")
        self.assertEqual(created.data["ayah_id"], str(self.world.ayahs[0].id))
        row = AyahTranslation.objects.get(pk=created.data["id"])
        self.assertEqual(row.creator_id, self.owner.id)
        self.assertEqual(row.translation_id, self.translation.id)
        updated = self.client.put(
            self.ayah_url(self.world.ayahs[0]),
            {"text": "Revised"},
            format="json",
        )
        self.assert_status(updated, status.HTTP_200_OK, "update")
        self.assertEqual(AyahTranslation.objects.filter(translation=self.translation).count(), 1)
        row.refresh_from_db()
        self.assertEqual(row.text, "Revised")
        self.assertIsNone(row.bismillah)
        form = self.client.post(
            self.ayah_url(self.world.ayahs[1]),
            {"text": "Second"},
            format="multipart",
        )
        self.assert_status(form, status.HTTP_201_CREATED, "form")
        listed = self.client.get(f"/translations/{self.translation.id}/ayahs/")
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertEqual([item["text"] for item in listed.data], ["Revised", "Second"])
        self.assertEqual(listed.data[0]["bismillah"], None)
        self.assertIsNone(listed.data[1]["bismillah"])
        filtered = self.client.get(
            f"/translations/{self.translation.id}/ayahs/",
            {"surah_id": str(self.world.surah.id), "limit": 1},
        )
        self.assert_status(filtered, status.HTTP_200_OK, "filter")
        self.assertEqual([item["text"] for item in filtered.data], ["Revised"])
        other = Translation.objects.create(
            creator=self.owner,
            transmission=self.other.transmission,
            translator=self.owner,
            language="fr",
            status=Status.DRAFT,
        )
        crossed = self.client.get(self.ayah_url(self.world.ayahs[0], other))
        self.assert_status(crossed, status.HTTP_404_NOT_FOUND, "cross translation")
        self.assertEqual(AyahTranslation.objects.filter(translation=self.translation).count(), 2)

    def test_upsert_rejects_missing_text_unknown_ayah_and_foreign_mushaf(self):
        before = AyahTranslation.objects.count()
        missing = self.client.post(self.ayah_url(self.world.ayah), {}, format="json")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing text")
        blank = self.client.post(self.ayah_url(self.world.ayah), {"text": ""}, format="json")
        self.assert_status(blank, status.HTTP_400_BAD_REQUEST, "blank text")
        unknown = self.client.post(
            f"/translations/{self.translation.id}/ayahs/{uuid.uuid4()}/",
            {"text": "nope"},
            format="json",
        )
        self.assert_status(unknown, status.HTTP_404_NOT_FOUND, "unknown ayah")
        foreign = self.client.post(
            self.ayah_url(self.other.ayah),
            {"text": "wrong mushaf"},
            format="json",
        )
        self.assert_status(foreign, status.HTTP_400_BAD_REQUEST, "foreign ayah")
        self.assertEqual(AyahTranslation.objects.count(), before)

    def test_non_creator_cannot_upsert(self):
        stranger = editor("ayah-tr-stranger", ("translation", "add"), ("translation", "change"))
        self.auth(stranger)
        before = AyahTranslation.objects.count()
        response = self.client.post(
            self.ayah_url(self.world.ayah),
            {"text": "nope"},
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "non-creator")
        self.assertEqual(AyahTranslation.objects.count(), before)

    def test_get_returns_the_saved_row(self):
        row = AyahTranslation.objects.create(
            creator=self.owner,
            translation=self.translation,
            ayah=self.world.ayah,
            text="Hello",
            bismillah="Opening",
        )
        response = self.client.get(self.ayah_url(self.world.ayah))
        self.assert_status(response, status.HTTP_200_OK, "get")
        self.assertEqual(response.data["id"], str(row.id))
        self.assertEqual(response.data["text"], "Hello")
        self.assertEqual(response.data["bismillah"], "Opening")
