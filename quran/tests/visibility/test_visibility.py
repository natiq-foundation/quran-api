"""Who can read ayahs, surahs, words, and mushafs.

Staff and superusers see every mushaf. Anonymous users see published
mushafs only. A logged-in user sees published mushafs plus the ones
they created. Ayah, surah, and word rows are visible when that surah
is linked to such a mushaf through ``RomSurahs``.

The mushaf list does not use that rule for logged-in users. Anonymous
callers see published mushafs only, and any authenticated caller still
sees every status. ``MushafListVisibilityTests`` asserts that current
list behavior. It is wider than the ayah, surah, and word endpoints:
a logged-in non-creator can list someone else's draft mushaf and still
cannot read that mushaf's ayahs, surahs, or words.

Failures are left failing. Nothing here is skipped or marked xfail,
and these tests do not change the application code.
"""

from types import SimpleNamespace

from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from quran.models import Ayah, RasmOlMushaf, RomAyahs, RomSurahs, Status, Surah, Word
from quran.tests.utils import create_user, unique


def build_manuscript(creator, *, label, name, mushaf_status, surah_number):
    """One mushaf and the surah, ayah, and word linked to it.

    ``RomSurahs`` ties the surah to the mushaf. ``RomAyahs`` ties the
    ayah to that same link. Word reads follow the ayah's surah.
    """
    mushaf = RasmOlMushaf.objects.create(
        creator=creator,
        slug=unique(label),
        name=name,
        status=mushaf_status,
    )
    surah = Surah.objects.create(
        creator=creator,
        number=surah_number,
        period="makki",
        has_bismillah=True,
    )
    rom_surah = RomSurahs.objects.create(
        creator=creator,
        rasm_ol_mushaf=mushaf,
        surah=surah,
        order=1,
    )
    ayah = Ayah.objects.create(
        creator=creator,
        surah=surah,
        number=1,
        sajdah="none",
    )
    word = Word.objects.create(creator=creator, ayah=ayah)
    RomAyahs.objects.create(
        creator=creator,
        rom_surah=rom_surah,
        ayah=ayah,
        order=1,
    )
    return SimpleNamespace(
        label=label,
        mushaf=mushaf,
        surah=surah,
        ayah=ayah,
        word=word,
    )


@override_settings(ALLOWED_HOSTS=["*"])
class ContentVisibilityTests(APITestCase):
    """Ayah, surah, and word reads follow the mushaf publication rule."""

    def setUp(self):
        self.published_creator = create_user("published-creator")
        self.draft_creator = create_user("draft-creator")
        self.pending_creator = create_user("pending-creator")
        self.stranger = create_user("stranger")
        self.staff = create_user("staff", is_staff=True)
        self.superuser = create_user("superuser")
        self.superuser.is_superuser = True
        self.superuser.is_staff = False
        self.superuser.save(update_fields=["is_superuser", "is_staff"])

        self.published = build_manuscript(
            self.published_creator,
            label="published",
            name="Published mushaf",
            mushaf_status=Status.PUBLISHED,
            surah_number=1,
        )
        self.draft = build_manuscript(
            self.draft_creator,
            label="draft",
            name="Draft mushaf",
            mushaf_status=Status.DRAFT,
            surah_number=2,
        )
        self.pending = build_manuscript(
            self.pending_creator,
            label="pending",
            name="Pending mushaf",
            mushaf_status=Status.PENDING_REVIEW,
            surah_number=3,
        )
        self.manuscripts = (self.published, self.draft, self.pending)
        self.id_labels = {}
        for manuscript in self.manuscripts:
            self.id_labels[str(manuscript.ayah.id)] = f"{manuscript.label} ayah"
            self.id_labels[str(manuscript.surah.id)] = f"{manuscript.label} surah"
            self.id_labels[str(manuscript.word.id)] = f"{manuscript.label} word"
            self.id_labels[str(manuscript.mushaf.id)] = f"{manuscript.label} mushaf"

    def content_viewers(self):
        """Anonymous, a non-creator, each creator, and staff or superuser.

        A creator sees the published mushaf and the unpublished mushaf
        they own. They do not see the other creator's unpublished mushaf.
        """
        published_only = (self.published,)
        return (
            ("anonymous", None, published_only),
            ("non_creator", self.stranger, published_only),
            ("published_creator", self.published_creator, published_only),
            ("draft_creator", self.draft_creator, (self.published, self.draft)),
            ("pending_creator", self.pending_creator, (self.published, self.pending)),
            ("staff", self.staff, self.manuscripts),
            ("superuser", self.superuser, self.manuscripts),
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def listed_labels(self, response, what):
        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            f"{what} returned {response.status_code}: {response.content!r}",
        )
        self.assertIsInstance(
            response.data,
            list,
            f"{what} body was {response.data!r}",
        )
        return {
            self.id_labels.get(str(item["id"]), str(item["id"]))
            for item in response.data
        }

    def assert_labels(self, actual, expected, what):
        self.assertEqual(
            actual,
            expected,
            f"{what}: actual {sorted(actual)} expected {sorted(expected)}",
        )

    def labels_for(self, manuscripts, kind):
        return {f"{manuscript.label} {kind}" for manuscript in manuscripts}

    def test_list_returns_only_content_from_visible_mushafs(self):
        for viewer, user, visible in self.content_viewers():
            with self.subTest(viewer=viewer):
                self.authenticate(user)
                ayahs = self.listed_labels(
                    self.client.get("/ayahs/", {"limit": 100}),
                    f"{viewer} ayah list",
                )
                words = self.listed_labels(
                    self.client.get("/words/", {"limit": 100}),
                    f"{viewer} word list",
                )
                # Surah list requires a mushaf slug. Asking for every
                # fixture slug and combining the rows is the whole list
                # this caller is allowed to see.
                surahs = set()
                for manuscript in self.manuscripts:
                    found = self.listed_labels(
                        self.client.get(
                            "/surahs/",
                            {
                                "rasm_ol_mushaf": manuscript.mushaf.slug,
                                "limit": 100,
                            },
                        ),
                        f"{viewer} surah list for {manuscript.label}",
                    )
                    surahs |= found
                self.assert_labels(
                    ayahs,
                    self.labels_for(visible, "ayah"),
                    f"{viewer} ayah list",
                )
                self.assert_labels(
                    surahs,
                    self.labels_for(visible, "surah"),
                    f"{viewer} surah list",
                )
                self.assert_labels(
                    words,
                    self.labels_for(visible, "word"),
                    f"{viewer} word list",
                )

    def test_retrieve_hidden_row_is_404_and_visible_row_is_200(self):
        resources = (
            ("ayahs", "ayah"),
            ("surahs", "surah"),
            ("words", "word"),
        )
        for viewer, user, visible in self.content_viewers():
            for route, attr in resources:
                for manuscript in self.manuscripts:
                    with self.subTest(viewer=viewer, route=route, row=manuscript.label):
                        self.authenticate(user)
                        obj = getattr(manuscript, attr)
                        response = self.client.get(f"/{route}/{obj.id}/")
                        expected = (
                            status.HTTP_200_OK
                            if manuscript in visible
                            else status.HTTP_404_NOT_FOUND
                        )
                        self.assertEqual(
                            response.status_code,
                            expected,
                            f"{viewer} retrieve {route} {manuscript.label} "
                            f"returned {response.status_code}: {response.content!r}",
                        )
                        if expected == status.HTTP_200_OK:
                            self.assertEqual(
                                str(response.data["id"]),
                                str(obj.id),
                                f"{viewer} retrieve {route} {manuscript.label} "
                                f"body {response.content!r}",
                            )

    def test_random_ayah_comes_only_from_visible_mushafs(self):
        # count larger than the table makes random.sample return every
        # eligible ayah, so a hidden row cannot hide in an unlucky draw.
        count = Ayah.objects.count() + 5
        for viewer, user, visible in self.content_viewers():
            with self.subTest(viewer=viewer, mushaf="any"):
                self.authenticate(user)
                response = self.client.get("/ayahs/random/", {"count": count})
                actual = self.listed_labels(response, f"{viewer} random ayah")
                self.assert_labels(
                    actual,
                    self.labels_for(visible, "ayah"),
                    f"{viewer} random ayah",
                )
            for manuscript in self.manuscripts:
                with self.subTest(viewer=viewer, mushaf=manuscript.label):
                    self.authenticate(user)
                    response = self.client.get(
                        "/ayahs/random/",
                        {
                            "count": count,
                            "rasm_ol_mushaf": manuscript.mushaf.slug,
                        },
                    )
                    if manuscript in visible:
                        actual = self.listed_labels(
                            response,
                            f"{viewer} random ayah mushaf={manuscript.label}",
                        )
                        self.assert_labels(
                            actual,
                            {f"{manuscript.label} ayah"},
                            f"{viewer} random ayah mushaf={manuscript.label}",
                        )
                    else:
                        self.assertEqual(
                            response.status_code,
                            status.HTTP_404_NOT_FOUND,
                            f"{viewer} random ayah mushaf={manuscript.label} "
                            f"returned {response.status_code}: {response.content!r}",
                        )
                        self.assertEqual(
                            str(response.data.get("detail")),
                            "No Ayah available.",
                            f"{viewer} random ayah mushaf={manuscript.label} "
                            f"body {response.content!r}",
                        )

    def test_surah_list_draft_slug_follows_visibility(self):
        for viewer, user, visible in self.content_viewers():
            with self.subTest(viewer=viewer):
                self.authenticate(user)
                response = self.client.get(
                    "/surahs/",
                    {"rasm_ol_mushaf": self.draft.mushaf.slug, "limit": 100},
                )
                actual = self.listed_labels(
                    response,
                    f"{viewer} surah list for draft slug",
                )
                if self.draft in visible:
                    self.assert_labels(
                        actual,
                        {"draft surah"},
                        f"{viewer} surah list for draft slug",
                    )
                else:
                    self.assert_labels(
                        actual,
                        set(),
                        f"{viewer} surah list for draft slug",
                    )


@override_settings(ALLOWED_HOSTS=["*"])
class MushafListVisibilityTests(APITestCase):
    """Mushaf list visibility, which is wider than the content endpoints.

    Anonymous users see published mushafs only. Logged-in users still
    see draft and pending-review mushafs, including manuscripts they
    did not create. Ayah, surah, and word reads do not do this.
    """

    def setUp(self):
        self.published_creator = create_user("published-creator")
        self.draft_creator = create_user("draft-creator")
        self.pending_creator = create_user("pending-creator")
        self.stranger = create_user("stranger")
        self.staff = create_user("staff", is_staff=True)
        self.superuser = create_user("superuser")
        self.superuser.is_superuser = True
        self.superuser.is_staff = False
        self.superuser.save(update_fields=["is_superuser", "is_staff"])

        self.published = build_manuscript(
            self.published_creator,
            label="published",
            name="Published mushaf",
            mushaf_status=Status.PUBLISHED,
            surah_number=1,
        )
        self.draft = build_manuscript(
            self.draft_creator,
            label="draft",
            name="Draft mushaf",
            mushaf_status=Status.DRAFT,
            surah_number=2,
        )
        self.pending = build_manuscript(
            self.pending_creator,
            label="pending",
            name="Pending mushaf",
            mushaf_status=Status.PENDING_REVIEW,
            surah_number=3,
        )
        self.slug_labels = {
            self.published.mushaf.slug: "published",
            self.draft.mushaf.slug: "draft",
            self.pending.mushaf.slug: "pending_review",
        }
        self.every_status = {
            ("published", Status.PUBLISHED),
            ("draft", Status.DRAFT),
            ("pending_review", Status.PENDING_REVIEW),
        }

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def listed_statuses(self, response, what):
        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            f"{what} returned {response.status_code}: {response.content!r}",
        )
        self.assertIsInstance(
            response.data,
            list,
            f"{what} body was {response.data!r}",
        )
        return {
            (self.slug_labels.get(item["slug"], item["slug"]), item["status"])
            for item in response.data
        }

    def test_anonymous_sees_only_published_mushafs(self):
        response = self.client.get("/mushafs/", {"limit": 100})
        actual = self.listed_statuses(response, "anonymous mushaf list")
        self.assertEqual(
            actual,
            {("published", Status.PUBLISHED)},
            f"anonymous mushaf list: actual {sorted(actual)} "
            f"expected {[('published', Status.PUBLISHED)]}",
        )

    def test_logged_in_users_see_every_mushaf_status(self):
        viewers = (
            ("non_creator", self.stranger),
            ("published_creator", self.published_creator),
            ("draft_creator", self.draft_creator),
            ("pending_creator", self.pending_creator),
            ("staff", self.staff),
            ("superuser", self.superuser),
        )
        for viewer, user in viewers:
            with self.subTest(viewer=viewer):
                self.authenticate(user)
                response = self.client.get("/mushafs/", {"limit": 100})
                actual = self.listed_statuses(response, f"{viewer} mushaf list")
                self.assertEqual(
                    actual,
                    self.every_status,
                    f"{viewer} mushaf list: actual {sorted(actual)} "
                    f"expected {sorted(self.every_status)}",
                )
