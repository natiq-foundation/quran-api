"""HTTP coverage for surah reads, writes, and surah-name actions.

Write permissions and nested name replacement on surah create/update live
in ``quran.tests.permissions``. Visibility lives in ``quran.tests.visibility.test_visibility``.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import uuid
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from quran.models import Ayah, RomSurahs, Surah, SurahName
from quran.tests.utils import create_user, grant
from quran.tests.utils import (
    QuranAPITestCase,
    editor,
    link_surah,
    make_ayah,
    make_mushaf,
    make_surah,
    manuscript,
)


@override_settings(ALLOWED_HOSTS=["*"])
class SurahQueryTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = create_user("surah-reader")
        self.world = manuscript(self.owner, "hafs", ayah_count=2)
        self.ayah_two = self.world.ayahs[1]
        self.ayah_two.sajdah = "vajib"
        self.ayah_two.save(update_fields=["sajdah"])
        SurahName.objects.create(
            surah=self.world.surah,
            name="Al-Fatiha",
            pronunciation="al-fatiha",
            translation="The Opening",
            transliteration="al-fatihah",
        )
        self.other = manuscript(self.owner, "warsh", surah_number=2, ayah_count=1)
        now = timezone.now()
        Surah.objects.filter(pk=self.world.surah.pk).update(created_at=now - timedelta(days=2))
        Surah.objects.filter(pk=self.other.surah.pk).update(created_at=now - timedelta(days=1))

    def test_list_requires_a_mushaf_slug(self):
        missing = self.client.get("/surahs/")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing")
        self.assertIn("rasm_ol_mushaf", missing.data)
        blank = self.client.get("/surahs/", {"rasm_ol_mushaf": ""})
        self.assert_status(blank, status.HTTP_400_BAD_REQUEST, "blank")
        unknown = self.client.get("/surahs/", {"rasm_ol_mushaf": "no-such-mushaf"})
        self.assert_status(unknown, status.HTTP_200_OK, "unknown slug")
        self.assertEqual(unknown.data, [])

    def test_list_search_ordering_and_pagination(self):
        params = {"rasm_ol_mushaf": self.world.mushaf.slug}
        found = self.client.get("/surahs/", {**params, "search": "fatiha"})
        self.assert_status(found, status.HTTP_200_OK, "search")
        self.assertEqual([item["id"] for item in found.data], [str(self.world.surah.id)])
        self.assertNotIn("ayahs", found.data[0])
        self.assertEqual(found.data[0]["number"], 1)
        self.assertEqual(found.data[0]["number_of_ayahs"], 2)
        self.assertEqual(found.data[0]["names"][0]["name"], "Al-Fatiha")
        self.assertEqual(found.data[0]["bismillah"]["is_ayah"], True)
        self.assertEqual(found.data[0]["sajdahs"][0]["ayah_number"], 2)
        self.assertEqual(found.data[0]["sajdahs"][0]["sajdah"], "vajib")
        page = self.client.get("/surahs/", {**params, "limit": 1, "offset": 1})
        self.assert_status(page, status.HTTP_200_OK, "page")
        self.assertEqual(page.data, [])
        both = manuscript(self.owner, "both", surah_number=3)
        link_surah(self.owner, self.world.mushaf, both.surah, 2)
        ordered = self.client.get(
            "/surahs/",
            {"rasm_ol_mushaf": self.world.mushaf.slug, "ordering": "-created_at"},
        )
        self.assert_status(ordered, status.HTTP_200_OK, "ordering")
        self.assertEqual(ordered.data[0]["id"], str(both.surah.id))

    def test_retrieve_includes_ayahs_and_unknown_id_is_404(self):
        response = self.client.get(f"/surahs/{self.world.surah.id}/")
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(
            [item["number"] for item in response.data["ayahs"]],
            [1, 2],
        )
        self.assertEqual(response.data["ayahs"][0]["text"], "")
        missing = self.client.get(f"/surahs/{uuid.uuid4()}/")
        self.assert_status(missing, status.HTTP_404_NOT_FOUND, "missing")
        malformed = self.client.get("/surahs/not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")

    def test_head_and_options(self):
        head = self.client.head("/surahs/", {"rasm_ol_mushaf": self.world.mushaf.slug})
        self.assert_status(head, status.HTTP_200_OK, "head")
        options = self.client.options(f"/surahs/{self.world.surah.id}/")
        self.assert_status(options, status.HTTP_200_OK, "options")


@override_settings(ALLOWED_HOSTS=["*"])
class SurahWriteTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor("surah-owner", ("surah", "add"), ("surah", "change"), ("surah", "delete"))
        self.world = manuscript(self.owner, "hafs", ayah_count=1)
        self.auth(self.owner)

    def create_body(self, **extra):
        body = {
            "mushaf_id": str(self.world.mushaf.id),
            "rasm_ol_mushaf_id": str(self.world.mushaf.id),
            "period": "madani",
        }
        body.update(extra)
        return body

    def test_create_assigns_the_next_number_and_links_the_mushaf(self):
        response = self.client.post("/surahs/", self.create_body(number=999), format="json")
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        surah = Surah.objects.get(pk=response.data["id"])
        self.assertEqual(surah.number, self.world.surah.number + 1)
        self.assertEqual(surah.creator_id, self.owner.id)
        self.assertEqual(surah.period, "madani")
        link = RomSurahs.objects.get(surah=surah, rasm_ol_mushaf=self.world.mushaf)
        self.assertEqual(link.order, 2)
        self.assertEqual(link.creator_id, self.owner.id)
        self.assertEqual(response.data["number"], surah.number)

    def test_form_create_and_invalid_period(self):
        created = self.client.post("/surahs/", self.create_body(), format="multipart")
        self.assert_status(created, status.HTTP_201_CREATED, "form")
        before = (Surah.objects.count(), RomSurahs.objects.count())
        invalid = self.client.post(
            "/surahs/",
            self.create_body(period="meccan"),
            format="json",
        )
        self.assert_status(invalid, status.HTTP_400_BAD_REQUEST, "period")
        self.assertEqual((Surah.objects.count(), RomSurahs.objects.count()), before)

    def test_missing_mushaf_returns_400_and_unknown_mushaf_is_forbidden(self):
        before = Surah.objects.count()
        missing = self.client.post(
            "/surahs/",
            {"period": "makki", "rasm_ol_mushaf_id": str(self.world.mushaf.id)},
            format="json",
        )
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing mushaf_id")
        unknown = self.client.post(
            "/surahs/",
            self.create_body(mushaf_id=str(uuid.uuid4())),
            format="json",
        )
        self.assert_status(unknown, status.HTTP_400_BAD_REQUEST, "unknown mushaf")
        self.assertEqual(Surah.objects.count(), before)

    def test_superuser_unknown_mushaf_returns_400_and_creates_nothing(self):
        superuser = create_user("surah-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        before = (Surah.objects.count(), RomSurahs.objects.count())
        response = self.client.post(
            "/surahs/",
            self.create_body(mushaf_id=str(uuid.uuid4())),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "superuser unknown")
        self.assertEqual((Surah.objects.count(), RomSurahs.objects.count()), before)

    def test_put_does_not_change_the_read_only_number(self):
        response = self.client.put(
            f"/surahs/{self.world.surah.id}/",
            self.create_body(number=50, period="madani"),
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "put")
        self.world.surah.refresh_from_db()
        self.assertEqual(self.world.surah.number, 1)
        self.assertEqual(self.world.surah.period, "madani")

    def test_delete_removes_ayahs_names_and_links_and_keeps_the_mushaf(self):
        name = SurahName.objects.create(surah=self.world.surah, name="Opening")
        ayah = self.world.ayah
        response = self.client.delete(f"/surahs/{self.world.surah.id}/")
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(Surah.objects.filter(pk=self.world.surah.id).exists())
        self.assertFalse(Ayah.objects.filter(pk=ayah.id).exists())
        self.assertFalse(SurahName.objects.filter(pk=name.id).exists())
        self.assertFalse(RomSurahs.objects.filter(surah_id=self.world.surah.id).exists())
        self.assertTrue(self.world.mushaf.__class__.objects.filter(pk=self.world.mushaf.id).exists())

    def test_post_on_detail_is_not_allowed(self):
        superuser = create_user("surah-method-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        response = self.client.post(f"/surahs/{self.world.surah.id}/", {}, format="json")
        self.assert_status(response, status.HTTP_405_METHOD_NOT_ALLOWED, "post detail")


def name_body(**extra):
    body = {
        "name": "Al-Baqara",
        "pronunciation": "al-baqara",
        "translation": "The Cow",
        "transliteration": "al-baqarah",
    }
    body.update(extra)
    return body


@override_settings(ALLOWED_HOSTS=["*"])
class SurahNameEndpointTests(QuranAPITestCase):
    def setUp(self):
        super().setUp()
        self.owner = editor(
            "name-owner",
            ("surah", "add"),
            ("surah", "change"),
            ("surah", "delete"),
        )
        self.world = manuscript(self.owner, "hafs", surah_number=1)
        self.other_surah = make_surah(self.owner, 2)
        link_surah(self.owner, self.world.mushaf, self.other_surah, 2)
        self.foreign = SurahName.objects.create(
            surah=self.other_surah,
            name="Foreign",
            pronunciation="foreign",
            translation="Foreign",
            transliteration="foreign",
        )
        self.auth(self.owner)

    def names_url(self, surah=None):
        chosen = self.world.surah if surah is None else surah
        return f"/surahs/{chosen.id}/names/"

    def test_get_lists_names_and_post_persists_one_row(self):
        created = self.client.post(self.names_url(), name_body(), format="json")
        self.assert_status(created, status.HTTP_200_OK, "create")
        self.assertEqual(created.data, {"status": "created"})
        row = SurahName.objects.get(surah=self.world.surah, name="Al-Baqara")
        self.assertEqual(row.translation, "The Cow")
        listed = self.client.get(self.names_url())
        self.assert_status(listed, status.HTTP_200_OK, "list")
        match = [item for item in listed.data if item["name"] == "Al-Baqara"]
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]["id"], str(row.id))
        self.assertEqual(match[0]["transliteration"], "al-baqarah")
        again = self.client.post(self.names_url(), name_body(), format="json")
        self.assert_status(again, status.HTTP_200_OK, "repeat")
        self.assertEqual(SurahName.objects.filter(surah=self.world.surah, name="Al-Baqara").count(), 1)

    def test_form_post_and_validation(self):
        superuser = create_user("name-form-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        form = self.client.post(self.names_url(), name_body(name="Form Name"), format="multipart")
        self.assert_status(form, status.HTTP_200_OK, "form")
        self.assertTrue(SurahName.objects.filter(name="Form Name", surah=self.world.surah).exists())
        before = SurahName.objects.count()
        missing = self.client.post(self.names_url(), {"pronunciation": "x"}, format="json")
        self.assert_status(missing, status.HTTP_400_BAD_REQUEST, "missing name")
        too_long = self.client.post(self.names_url(), name_body(name="n" * 51), format="json")
        self.assert_status(too_long, status.HTTP_400_BAD_REQUEST, "long name")
        boundary = self.client.post(self.names_url(), name_body(name="n" * 50), format="json")
        self.assert_status(boundary, status.HTTP_200_OK, "name 50")
        self.assertEqual(SurahName.objects.filter(name="n" * 50).count(), 1)
        self.assertEqual(SurahName.objects.count(), before + 1)

    def test_anonymous_can_list_and_cannot_create(self):
        SurahName.objects.create(surah=self.world.surah, name="Public")
        self.client.force_authenticate(user=None)
        listed = self.client.get(self.names_url())
        self.assert_status(listed, status.HTTP_200_OK, "anon list")
        self.assertIn("Public", [item["name"] for item in listed.data])
        before = SurahName.objects.count()
        created = self.client.post(self.names_url(), name_body(), format="json")
        self.assert_status(created, status.HTTP_401_UNAUTHORIZED, "anon create")
        self.assertEqual(SurahName.objects.count(), before)

    def test_non_creator_cannot_create_or_delete(self):
        stranger = grant(create_user("name-stranger"), "surah", "add", "delete")
        self.auth(stranger)
        before = SurahName.objects.count()
        created = self.client.post(self.names_url(), name_body(), format="json")
        self.assert_status(created, status.HTTP_403_FORBIDDEN, "create")
        removed = self.client.delete(f"{self.names_url()}{self.foreign.id}/")
        self.assert_status(removed, status.HTTP_403_FORBIDDEN, "delete")
        self.assertEqual(SurahName.objects.count(), before)
        self.assertTrue(SurahName.objects.filter(pk=self.foreign.id).exists())

    def test_update_and_delete_a_name_of_this_surah(self):
        superuser = create_user("name-edit-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        row = SurahName.objects.create(surah=self.world.surah, name="Old", pronunciation="old")
        updated = self.client.post(
            f"{self.names_url()}{row.id}/",
            name_body(),
            format="json",
        )
        self.assert_status(updated, status.HTTP_200_OK, "update")
        self.assertEqual(updated.data, {"status": "updated"})
        row.refresh_from_db()
        self.assertEqual(row.name, "Al-Baqara")
        self.assertEqual(row.surah_id, self.world.surah.id)
        removed = self.client.delete(f"{self.names_url()}{row.id}/")
        self.assert_status(removed, status.HTTP_200_OK, "delete")
        self.assertEqual(removed.data, {"status": "Removed"})
        self.assertFalse(SurahName.objects.filter(pk=row.id).exists())

    def test_delete_does_not_remove_another_surahs_name(self):
        removed = self.client.delete(f"{self.names_url()}{self.foreign.id}/")
        self.assert_status(removed, status.HTTP_404_NOT_FOUND, "cross delete")
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.name, "Foreign")
        self.assertEqual(self.foreign.surah_id, self.other_surah.id)

    def test_update_does_not_move_another_surahs_name(self):
        superuser = create_user("name-move-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        moved = self.client.post(
            f"{self.names_url()}{self.foreign.id}/",
            name_body(name="Stolen"),
            format="json",
        )
        self.assert_status(moved, status.HTTP_404_NOT_FOUND, "cross update")
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.name, "Foreign")
        self.assertEqual(self.foreign.surah_id, self.other_surah.id)

    def test_unknown_name_id_is_404_and_creates_nothing(self):
        # Superuser skips IsCreatorOfParentOrReadOnly, which otherwise
        # rejects every names POST before this handler runs.
        superuser = create_user("name-super")
        superuser.is_superuser = True
        superuser.save(update_fields=["is_superuser"])
        self.auth(superuser)
        missing = uuid.uuid4()
        before = SurahName.objects.count()
        updated = self.client.post(f"{self.names_url()}{missing}/", name_body(), format="json")
        self.assert_status(updated, status.HTTP_404_NOT_FOUND, "unknown update")
        self.assertFalse(SurahName.objects.filter(pk=missing).exists())
        self.assertEqual(SurahName.objects.count(), before)

    def test_delete_unknown_name_id_is_404(self):
        missing = uuid.uuid4()
        before = SurahName.objects.count()
        removed = self.client.delete(f"{self.names_url()}{missing}/")
        self.assert_status(removed, status.HTTP_404_NOT_FOUND, "unknown delete")
        malformed = self.client.delete(f"{self.names_url()}not-a-uuid/")
        self.assert_status(malformed, status.HTTP_404_NOT_FOUND, "malformed")
        self.assertEqual(SurahName.objects.count(), before)
