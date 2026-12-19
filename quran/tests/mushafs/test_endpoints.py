"""HTTP coverage for mushaf reads, writes, import, and transmission collection.

Permission matrices for the mushaf CRUD routes live in ``quran.tests.permissions``.
Transmission detail scoping lives in ``quran.tests.mushafs.test_transmissions``.
Mushaf list visibility lives in ``quran.tests.visibility.test_visibility``.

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
from knox.models import AuthToken
from rest_framework import status

from quran.models import RasmOlMushaf, RomSurahs, Status, Surah, Transmission
from quran.tests.utils import ANONYMOUS_WRITE_STATUSES, create_user, unique
from quran.tests.utils import (
    QuranAPITestCase,
    editor,
    link_surah,
    make_ayah,
    make_mushaf,
    make_surah,
    make_transmission,
    manuscript,
)


def mushaf_body(**extra):
    body = {"slug": unique("created")[:50], "name": "Created mushaf"}
    body.update(extra)
    return body


@override_settings(ALLOWED_HOSTS=["*"])
class MushafWriteAndValidationTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("mushaf-owner", ("rasmolmushaf", "add"), ("rasmolmushaf", "change"), ("rasmolmushaf", "delete"))
        self.other = create_user("mushaf-other")
        self.staff = editor("mushaf-staff", ("rasmolmushaf", "change"))
        self.staff.is_staff = True
        self.staff.save(update_fields=["is_staff"])
        self.world = manuscript(self.owner, "hafs")
        self.auth(self.owner)

    def test_json_and_form_create_persist_creator_and_defaults(self):
        cases = ("json", "multipart")
        for encoding in cases:
            with self.subTest(encoding=encoding):
                body = mushaf_body(name=f"Form {encoding}", is_primary=True)
                before = RasmOlMushaf.objects.count()
                response = self.client.post("/mushafs/", body, format=encoding)
                self.assert_status(response, status.HTTP_201_CREATED, encoding)
                self.assertEqual(RasmOlMushaf.objects.count(), before + 1)
                saved = RasmOlMushaf.objects.get(pk=response.data["id"])
                self.assertEqual(saved.creator_id, self.owner.id)
                self.assertEqual(saved.name, body["name"])
                self.assertEqual(saved.slug, body["slug"])
                self.assertEqual(saved.status, Status.DRAFT)
                self.assertTrue(saved.is_primary)
                self.assertEqual(response.data["name"], body["name"])
                self.assertEqual(response.data["status"], Status.DRAFT)
                self.assertEqual(response.data["is_primary"], True)
                self.assertEqual(response.data["compiler"], None)

    def test_missing_slug_or_name_returns_400_and_creates_nothing(self):
        before = RasmOlMushaf.objects.count()
        for body in ({"name": "no slug"}, {"slug": unique("noslug")[:50]}, {}):
            with self.subTest(body=sorted(body)):
                response = self.client.post("/mushafs/", body, format="json")
                self.assert_status(response, status.HTTP_400_BAD_REQUEST, "missing")
                self.assertEqual(RasmOlMushaf.objects.count(), before)

    def test_slug_length_boundary(self):
        ok = self.client.post(
            "/mushafs/",
            mushaf_body(slug="s" * 50, name="boundary"),
            format="json",
        )
        self.assert_status(ok, status.HTTP_201_CREATED, "slug 50")
        self.assertEqual(RasmOlMushaf.objects.get(pk=ok.data["id"]).slug, "s" * 50)
        before = RasmOlMushaf.objects.count()
        too_long = self.client.post(
            "/mushafs/",
            mushaf_body(slug="s" * 51, name="too long"),
            format="json",
        )
        self.assert_status(too_long, status.HTTP_400_BAD_REQUEST, "slug 51")
        self.assertIn("slug", too_long.data)
        self.assertEqual(RasmOlMushaf.objects.count(), before)

    def test_duplicate_slug_returns_400_and_keeps_the_original(self):
        before = RasmOlMushaf.objects.count()
        response = self.client.post(
            "/mushafs/",
            mushaf_body(slug=self.world.mushaf.slug, name="copy"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "duplicate slug")
        self.assertEqual(RasmOlMushaf.objects.count(), before)
        self.world.mushaf.refresh_from_db()
        self.assertEqual(self.world.mushaf.name, "hafs")

    def test_invalid_status_returns_400(self):
        before = RasmOlMushaf.objects.count()
        response = self.client.post(
            "/mushafs/",
            mushaf_body(status="not-a-status"),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "status")
        self.assertEqual(RasmOlMushaf.objects.count(), before)

    def test_unknown_compiler_returns_400(self):
        before = RasmOlMushaf.objects.count()
        response = self.client.post(
            "/mushafs/",
            mushaf_body(compiler=str(uuid.uuid4())),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "compiler")
        self.assertEqual(RasmOlMushaf.objects.count(), before)

    def test_put_and_patch_persist_and_leave_unspecified_fields(self):
        draft = make_mushaf(self.owner, "draft", status=Status.DRAFT, name="Before")
        replaced = self.client.put(
            f"/mushafs/{draft.id}/",
            {"slug": draft.slug, "name": "Replaced", "status": Status.DRAFT},
            format="json",
        )
        self.assert_status(replaced, status.HTTP_200_OK, "put")
        draft.refresh_from_db()
        self.assertEqual(draft.name, "Replaced")
        patched = self.client.patch(
            f"/mushafs/{draft.id}/",
            {"compiler": str(self.other.id)},
            format="json",
        )
        self.assert_status(patched, status.HTTP_200_OK, "patch")
        draft.refresh_from_db()
        self.assertEqual(draft.name, "Replaced")
        self.assertEqual(draft.compiler_id, self.other.id)
        self.assertEqual(str(patched.data["compiler"]), str(self.other.id))

    def test_form_encoded_patch_updates_the_name(self):
        draft = make_mushaf(self.owner, "form", status=Status.DRAFT, name="Old")
        response = self.client.patch(
            f"/mushafs/{draft.id}/",
            {"name": "From form"},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_200_OK, "form patch")
        draft.refresh_from_db()
        self.assertEqual(draft.name, "From form")

    def test_staff_can_rename_a_published_mushaf(self):
        self.auth(self.staff)
        # Staff is not the creator. IsCreatorOrReadOnly allows only the
        # creator or a superuser, so give this staff user their own mushaf.
        published = make_mushaf(self.staff, "staffpub", status=Status.PUBLISHED, name="Locked")
        response = self.client.patch(
            f"/mushafs/{published.id}/",
            {"name": "Staff rename"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "staff rename")
        published.refresh_from_db()
        self.assertEqual(published.name, "Staff rename")
        self.assertEqual(published.status, Status.PUBLISHED)

    def test_superuser_can_update_another_users_draft(self):
        superuser = create_user("mushaf-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        draft = make_mushaf(self.owner, "owned", status=Status.DRAFT, name="Owner draft")
        response = self.client.patch(
            f"/mushafs/{draft.id}/",
            {"name": "Super edit"},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "superuser")
        draft.refresh_from_db()
        self.assertEqual(draft.name, "Super edit")
        self.assertEqual(draft.creator_id, self.owner.id)

    def test_delete_removes_transmissions_and_links_and_keeps_the_surah(self):
        draft = make_mushaf(self.owner, "doomed", status=Status.DRAFT)
        surah = make_surah(self.owner, 40)
        link = link_surah(self.owner, draft, surah)
        transmission = make_transmission(self.owner, draft, "doomed")
        response = self.client.delete(f"/mushafs/{draft.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(RasmOlMushaf.objects.filter(pk=draft.id).exists())
        self.assertFalse(Transmission.objects.filter(pk=transmission.id).exists())
        self.assertFalse(RomSurahs.objects.filter(pk=link.id).exists())
        self.assertTrue(Surah.objects.filter(pk=surah.id).exists())

    def test_unknown_and_malformed_ids(self):
        missing = self.client.get(f"/mushafs/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "unknown id")
        malformed = self.client.get("/mushafs/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed id")

    def test_unsupported_methods(self):
        detail = f"/mushafs/{self.world.mushaf.id}/"
        post_detail = self.client.post(detail, {}, format="json")
        self.assert_status(post_detail, status.HTTP_405_METHOD_NOT_ALLOWED, "post detail")
        put_list = self.client.put("/mushafs/", {}, format="json")
        self.assert_status(put_list, status.HTTP_405_METHOD_NOT_ALLOWED, "put list")
        self.client.force_authenticate(user=None)
        head = self.client.head("/mushafs/")
        self.assert_status(head, status.HTTP_200_OK, "head")
        options = self.client.options("/mushafs/")
        self.assert_status(options, status.HTTP_200_OK, "options")


@override_settings(ALLOWED_HOSTS=["*"])
class MushafQueryTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("query-owner")
        self.auth(self.owner)
        self.early = make_mushaf(self.owner, "aaa", name="Alpha Manuscript")
        self.late = make_mushaf(self.owner, "zzz", name="Zulu Manuscript")
        now = timezone.now()
        RasmOlMushaf.objects.filter(pk=self.early.pk).update(created_at=now - timedelta(days=2))
        RasmOlMushaf.objects.filter(pk=self.late.pk).update(created_at=now - timedelta(days=1))
        self.early.refresh_from_db()
        self.late.refresh_from_db()

    def listed_slugs(self, response):
        self.assert_status(response, status.HTTP_200_OK, "list")
        self.assertIsInstance(response.data, list)
        return [item["slug"] for item in response.data]

    def test_search_matches_name_or_slug_case_insensitively(self):
        by_name = self.listed_slugs(self.client.get("/mushafs/", {"search": "alpha manuscript"}))
        self.assertEqual(by_name, [self.early.slug])
        by_slug = self.listed_slugs(self.client.get("/mushafs/", {"search": self.late.slug.upper()}))
        self.assertEqual(by_slug, [self.late.slug])

    def test_ordering_created_at(self):
        ascending = self.listed_slugs(self.client.get("/mushafs/", {"ordering": "created_at"}))
        self.assertEqual(ascending, [self.early.slug, self.late.slug])
        descending = self.listed_slugs(self.client.get("/mushafs/", {"ordering": "-created_at"}))
        self.assertEqual(descending, [self.late.slug, self.early.slug])

    def test_limit_and_offset_page_the_slug_order(self):
        # Default order is slug. Both fixtures are published so an anonymous
        # caller sees the same page.
        self.client.force_authenticate(user=None)
        slugs = sorted([self.early.slug, self.late.slug])
        page = self.listed_slugs(self.client.get("/mushafs/", {"limit": 1, "offset": 1}))
        self.assertEqual(page, [slugs[1]])
        empty = self.listed_slugs(self.client.get("/mushafs/", {"limit": 1, "offset": 50}))
        self.assertEqual(empty, [])

    def test_retrieve_includes_the_mushafs_transmissions(self):
        transmission = make_transmission(self.owner, self.early, "asim", name="Hafs an Asim")
        response = self.client.get(f"/mushafs/{self.early.id}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertIn("transmissions", response.data)
        self.assertEqual(
            [(item["slug"], item["name"]) for item in response.data["transmissions"]],
            [(transmission.slug, transmission.name)],
        )
        listed = self.client.get("/mushafs/", {"search": self.early.slug})
        self.assert_status(listed, status.HTTP_200_OK, "list")
        self.assertEqual(len(listed.data), 1)
        self.assertIn("transmissions", listed.data[0])
        self.assertEqual(listed.data[0]["transmissions"][0]["id"], str(transmission.id))


@override_settings(ALLOWED_HOSTS=["*"])
class MushafRetrieveVisibilityTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("vis-owner")
        self.stranger = create_user("vis-stranger")
        self.draft = make_mushaf(self.owner, "draft", status=Status.DRAFT, name="Hidden")
        self.pending = make_mushaf(self.owner, "pending", status=Status.PENDING_REVIEW, name="Pending")
        self.published = make_mushaf(self.owner, "pub", status=Status.PUBLISHED, name="Public")

    def test_anonymous_retrieve_follows_the_list_rule(self):
        published = self.client.get(f"/mushafs/{self.published.id}/")
        self.assert_status(published, status.HTTP_200_OK, "published")
        self.assertEqual(published.data["status"], Status.PUBLISHED)
        for mushaf, label in ((self.draft, "draft"), (self.pending, "pending")):
            with self.subTest(status=label):
                response = self.client.get(f"/mushafs/{mushaf.id}/")
                self.assert_status(response, status.HTTP_404_NOT_FOUND, label)

    def test_authenticated_non_creator_can_retrieve_unpublished_mushafs(self):
        # mushaf_list_queryset shows every status to any logged-in user.
        self.auth(self.stranger)
        for mushaf in (self.draft, self.pending, self.published):
            with self.subTest(mushaf=mushaf.status):
                response = self.client.get(f"/mushafs/{mushaf.id}/")
                self.assert_status(response, status.HTTP_200_OK, mushaf.status)
                self.assertEqual(str(response.data["id"]), str(mushaf.id))


@override_settings(ALLOWED_HOSTS=["*"])
class MushafPendingReviewTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("review-owner", ("rasmolmushaf", "change"))
        self.auth(self.owner)

    def test_empty_mushaf_cannot_move_to_pending_review(self):
        draft = make_mushaf(self.owner, "empty", status=Status.DRAFT)
        response = self.client.patch(
            f"/mushafs/{draft.id}/",
            {"status": Status.PENDING_REVIEW},
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "empty")
        self.assertIn("empty", str(response.data).lower())
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.DRAFT)

    def test_mushaf_with_ayahs_can_move_to_pending_review(self):
        world = manuscript(self.owner, "ready", status=Status.DRAFT, ayah_count=2)
        response = self.client.patch(
            f"/mushafs/{world.mushaf.id}/",
            {"status": Status.PENDING_REVIEW},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "ready")
        world.mushaf.refresh_from_db()
        self.assertEqual(world.mushaf.status, Status.PENDING_REVIEW)
        self.assertEqual(response.data["status"], Status.PENDING_REVIEW)


@override_settings(ALLOWED_HOSTS=["*"])
class MushafImportTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.staff = create_user("import-staff", is_staff=True)
        self.reader = create_user("import-reader")

    def upload(self, name, content):
        return SimpleUploadedFile(name, content, content_type="application/json")

    @patch("quran.tasks.import_mushaf_task.delay")
    def test_staff_json_upload_queues_import_and_writes_no_mushaf(self, delay):
        self.auth(self.staff)
        payload = {"slug": "imported", "name": "Imported"}
        before = RasmOlMushaf.objects.count()
        response = self.client.post(
            "/mushafs/import/",
            {"file": self.upload("mushaf.json", json.dumps(payload).encode())},
            format="multipart",
        )
        self.assert_status(response, status.HTTP_202_ACCEPTED, "import")
        self.assertIn("notified", str(response.data).lower())
        delay.assert_called_once()
        data, user_id = delay.call_args.args
        self.assertEqual(data, payload)
        self.assertEqual(user_id, self.staff.id)
        self.assertEqual(RasmOlMushaf.objects.count(), before)

    @patch("quran.tasks.import_mushaf_task.delay")
    def test_import_rejects_missing_non_json_and_invalid_files(self, delay):
        self.auth(self.staff)
        missing = self.client.post("/mushafs/import/", {}, format="multipart")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing file")
        self.assertIn("No file", str(missing.data))
        wrong_type = self.client.post(
            "/mushafs/import/",
            {"file": self.upload("mushaf.txt", b"{}")},
            format="multipart",
        )
        self.assert_status(wrong_type, status.HTTP_400_BAD_REQUEST, "txt")
        self.assertIn("JSON", str(wrong_type.data))
        invalid = self.client.post(
            "/mushafs/import/",
            {"file": self.upload("mushaf.json", b"{")},
            format="multipart",
        )
        self.assert_status(invalid, status.HTTP_400_BAD_REQUEST, "invalid json")
        huge = self.upload("huge.json", b"{" + b" " * (30 * 1024 * 1024) + b"}")
        oversize = self.client.post("/mushafs/import/", {"file": huge}, format="multipart")
        self.assert_status(oversize, status.HTTP_400_BAD_REQUEST, "oversize")
        self.assertIn("exceeds", str(oversize.data))
        delay.assert_not_called()
        self.assertEqual(RasmOlMushaf.objects.count(), 0)

    @patch("quran.tasks.import_mushaf_task.delay")
    def test_non_admin_and_anonymous_cannot_import(self, delay):
        upload = {"file": self.upload("mushaf.json", b"{}")}
        self.auth(self.reader)
        forbidden = self.client.post("/mushafs/import/", upload, format="multipart")
        self.assert_status(forbidden, status.HTTP_403_FORBIDDEN, "reader")
        self.client.force_authenticate(user=None)
        anonymous = self.client.post("/mushafs/import/", upload, format="multipart")
        self.assertIn(anonymous.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))
        delay.assert_not_called()


@override_settings(ALLOWED_HOSTS=["*"])
class MushafTransmissionCollectionTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("tx-owner", ("rasmolmushaf", "add"), ("rasmolmushaf", "change"))
        self.other = editor("tx-other", ("rasmolmushaf", "add"))
        self.world = manuscript(self.owner, "hafs")
        self.other_world = manuscript(self.other, "warsh", surah_number=2)
        self.auth(self.owner)

    def collection(self, mushaf=None):
        chosen = self.world.mushaf if mushaf is None else mushaf
        return f"/mushafs/{chosen.id}/transmissions/"

    def test_get_returns_only_this_mushafs_transmissions(self):
        response = self.client.get(self.collection())
        self.assert_status(response, status.HTTP_200_OK, "list")
        ids = {item["id"] for item in response.data}
        self.assertEqual(ids, {str(self.world.transmission.id)})
        self.assertEqual(response.data[0]["slug"], self.world.transmission.slug)
        self.assertEqual(response.data[0]["name"], self.world.transmission.name)
        self.assertIsNone(response.data[0]["provenances"])

    def test_anonymous_can_list_a_published_mushaf_and_not_a_draft(self):
        self.client.force_authenticate(user=None)
        published = self.client.get(self.collection())
        self.assert_status(published, status.HTTP_200_OK, "published")
        draft = make_mushaf(self.owner, "drafttx", status=Status.DRAFT)
        hidden = self.client.get(self.collection(draft))
        self.assert_status(hidden, status.HTTP_404_NOT_FOUND, "draft")

    def test_post_creates_a_transmission_owned_by_the_caller(self):
        body = {"slug": unique("new-tx")[:50], "name": "Warsh an Nafi"}
        before = Transmission.objects.filter(rasm_ol_mushaf=self.world.mushaf).count()
        response = self.client.post(self.collection(), body, format="json")
        self.assert_status(response, status.HTTP_200_OK, "create")
        self.assertEqual(
            Transmission.objects.filter(rasm_ol_mushaf=self.world.mushaf).count(),
            before + 1,
        )
        saved = Transmission.objects.get(pk=response.data["id"])
        self.assertEqual(saved.slug, body["slug"])
        self.assertEqual(saved.name, body["name"])
        self.assertEqual(saved.creator_id, self.owner.id)
        self.assertEqual(saved.rasm_ol_mushaf_id, self.world.mushaf.id)
        self.assertEqual(response.data["slug"], body["slug"])

    def test_post_same_slug_name_and_creator_does_not_duplicate(self):
        body = {
            "slug": self.world.transmission.slug,
            "name": self.world.transmission.name,
        }
        before = Transmission.objects.count()
        response = self.client.post(self.collection(), body, format="json")
        self.assert_status(response, status.HTTP_200_OK, "repeat")
        self.assertEqual(str(response.data["id"]), str(self.world.transmission.id))
        self.assertEqual(Transmission.objects.count(), before)

    def test_post_rejects_missing_fields_long_slug_and_a_taken_slug(self):
        before = Transmission.objects.count()
        missing = self.client.post(self.collection(), {"name": "no slug"}, format="json")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing slug")
        long_slug = self.client.post(
            self.collection(),
            {"slug": "t" * 51, "name": "too long"},
            format="json",
        )
        self.assert_status(long_slug, status.HTTP_400_BAD_REQUEST, "long slug")
        taken = self.client.post(
            self.collection(),
            {"slug": self.other_world.transmission.slug, "name": "collision"},
            format="json",
        )
        self.assert_status(taken, status.HTTP_400_BAD_REQUEST, "taken slug")
        self.assertTrue(
            Transmission.objects.filter(pk=self.other_world.transmission.pk).exists()
        )
        self.other_world.transmission.refresh_from_db()
        self.assertEqual(self.other_world.transmission.rasm_ol_mushaf_id, self.other_world.mushaf.id)
        self.assertEqual(Transmission.objects.count(), before)

    def test_form_post_creates_a_transmission(self):
        body = {"slug": unique("form-tx")[:50], "name": "Form transmission"}
        response = self.client.post(self.collection(), body, format="multipart")
        self.assert_status(response, status.HTTP_200_OK, "form")
        self.assertTrue(
            Transmission.objects.filter(slug=body["slug"], creator=self.owner).exists()
        )

    def test_non_creator_and_anonymous_cannot_post(self):
        body = {"slug": unique("nope")[:50], "name": "Nope"}
        before = Transmission.objects.count()
        self.auth(self.other)
        forbidden = self.client.post(self.collection(), body, format="json")
        self.assert_status(forbidden, status.HTTP_403_FORBIDDEN, "non-creator")
        self.client.force_authenticate(user=None)
        anonymous = self.client.post(self.collection(), body, format="json")
        self.assertIn(anonymous.status_code, ANONYMOUS_WRITE_STATUSES, anonymous.content)
        self.assertEqual(Transmission.objects.count(), before)

    def test_user_without_add_permission_cannot_post(self):
        reader = create_user("tx-reader")
        # Reader owns nothing. Use the owner without the add permission.
        bare = create_user("tx-bare")
        owned = make_mushaf(bare, "bare")
        self.auth(bare)
        before = Transmission.objects.count()
        response = self.client.post(
            f"/mushafs/{owned.id}/transmissions/",
            {"slug": unique("bare")[:50], "name": "Bare"},
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "no add")
        self.assertEqual(Transmission.objects.count(), before)
        self.assertIsNotNone(reader)

    def test_detail_post_creates_a_new_row_and_leaves_the_url_transmission(self):
        original = self.world.transmission
        body = {"slug": unique("extra")[:50], "name": "Extra reading"}
        self.owner = editor("tx-owner-change", ("rasmolmushaf", "change"))
        # The user created above is a different row. Re-grant the original owner.
        from quran.tests.utils import grant

        self.owner = grant(self.world.mushaf.creator, "rasmolmushaf", "change")
        self.auth(self.owner)
        response = self.client.post(
            f"/mushafs/{self.world.mushaf.id}/transmissions/{original.id}/",
            body,
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "detail post")
        original.refresh_from_db()
        self.assertEqual(original.name, "hafs")
        created = Transmission.objects.get(pk=response.data["id"])
        self.assertNotEqual(created.id, original.id)
        self.assertEqual(created.slug, body["slug"])
        self.assertEqual(created.rasm_ol_mushaf_id, self.world.mushaf.id)

    def test_detail_get_unknown_and_malformed_ids(self):
        missing = self.client.get(
            f"/mushafs/{self.world.mushaf.id}/transmissions/{uuid.uuid4()}/"
        )
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "unknown")
        malformed = self.client.get(
            f"/mushafs/{self.world.mushaf.id}/transmissions/not-a-uuid/"
        )
        self.assert_status(malformed, status.HTTP_400_BAD_REQUEST, "malformed")
        put_collection = self.client.put(self.collection(), {}, format="json")
        self.assert_status(put_collection, status.HTTP_405_METHOD_NOT_ALLOWED, "put")


@override_settings(ALLOWED_HOSTS=["*"])
class KnoxTokenAuthenticationTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("knox-owner")
        self.mushaf = make_mushaf(self.owner, "knox", status=Status.PUBLISHED, name="Knox")

    def test_valid_knox_token_can_retrieve_and_a_bad_token_is_401(self):
        _instance, token = AuthToken.objects.create(self.owner)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        response = self.client.get(f"/mushafs/{self.mushaf.id}/")
        self.assert_status(response, status.HTTP_200_OK, "valid token")
        self.assertEqual(str(response.data["id"]), str(self.mushaf.id))
        self.client.credentials(HTTP_AUTHORIZATION="Token not-a-real-token")
        rejected = self.client.get(f"/mushafs/{self.mushaf.id}/")
        self.assert_status(rejected, status.HTTP_401_UNAUTHORIZED, "bad token")
