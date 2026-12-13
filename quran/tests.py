"""Permission coverage for the Quran write API.

Anonymous clients may list and retrieve. Writes require the matching Django
model permission (``add_*``, ``change_*``, ``delete_*``). Creator checks and
limited-field checks stay in force on top of that permission.

Cases that the viewsets do not implement are left failing. They are not
skipped and the application code is not changed to make them pass.
"""

import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase
from types import SimpleNamespace

from quran.models import (
    Ayah,
    Provenance,
    RasmOlMushaf,
    Recitation,
    RomSurahs,
    Status,
    Surah,
    SurahName,
    Takhtit,
    Translation,
    Transmission,
    Word,
    WordText,
)

User = get_user_model()

ANONYMOUS_WRITE_STATUSES = (
    status.HTTP_401_UNAUTHORIZED,
    status.HTTP_403_FORBIDDEN,
)


def unique(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def grant(user, model_name, *actions):
    codenames = [f"{action}_{model_name}" for action in actions]
    perms = list(
        Permission.objects.filter(
            content_type__app_label="quran",
            codename__in=codenames,
        )
    )
    found = {perm.codename for perm in perms}
    missing = [codename for codename in codenames if codename not in found]
    if missing:
        raise AssertionError(f"missing quran permissions: {missing}")
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def create_user(username, *, is_staff=False):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password=f"{username}-password",
        display_name=username,
        is_staff=is_staff,
    )


def _provenance_chain(owner):
    child = Provenance.objects.create(creator=owner, account=owner, role="student")
    return Provenance.objects.create(
        creator=owner,
        account=owner,
        role="teacher",
        child_provenance=child,
    )


def build_world(owner):
    """Objects the eight viewsets can read or edit, owned by ``owner``."""
    mushaf = RasmOlMushaf.objects.create(
        creator=owner,
        slug=unique("hafs"),
        name="Hafs",
        status=Status.PUBLISHED,
    )
    draft_mushaf = RasmOlMushaf.objects.create(
        creator=owner,
        slug=unique("draft"),
        name="Draft mushaf",
        status=Status.DRAFT,
    )
    surah = Surah.objects.create(
        creator=owner,
        number=1,
        period="makki",
        has_bismillah=True,
    )
    RomSurahs.objects.create(
        creator=owner,
        rasm_ol_mushaf=mushaf,
        surah=surah,
        order=1,
    )
    # Ayah.save() calls calculate_length() whenever `self.pk` is set. With a
    # database-generated uuidv7 primary key that check is true before INSERT,
    # so objects.create() raises. bulk_create skips save() and still stores
    # the row the API tests read.
    Ayah.objects.bulk_create(
        [
            Ayah(creator=owner, surah=surah, number=1, sajdah="none"),
            Ayah(creator=owner, surah=surah, number=2, sajdah="none"),
        ]
    )
    ayah = Ayah.objects.get(surah=surah, number=1)
    word_ayah = Ayah.objects.get(surah=surah, number=2)
    provenance = _provenance_chain(owner)
    transmission = Transmission.objects.create(
        creator=owner,
        rasm_ol_mushaf=mushaf,
        slug=unique("hafs-asim"),
        name="Hafs an Asim",
        provenances=provenance,
    )
    WordText.objects.create(
        creator=owner,
        word=Word.objects.create(creator=owner, ayah=word_ayah),
        transmission=transmission,
        text="allah",
    )
    word = word_ayah.words.get()
    translation = Translation.objects.create(
        creator=owner,
        transmission=transmission,
        translator=owner,
        language="en",
        status=Status.PUBLISHED,
        source="Published source",
    )
    draft_translation = Translation.objects.create(
        creator=owner,
        transmission=transmission,
        translator=owner,
        language="fa",
        status=Status.DRAFT,
        source="Draft source",
    )
    recitation = Recitation.objects.create(
        creator=owner,
        transmission=transmission,
        reciter_account=owner,
        recitation_type="murattal",
        status=Status.PUBLISHED,
    )
    draft_recitation = Recitation.objects.create(
        creator=owner,
        transmission=transmission,
        reciter_account=owner,
        recitation_type="mujawwad",
        status=Status.DRAFT,
    )
    takhtit = Takhtit.objects.create(
        creator=owner,
        rasm_ol_mushaf=mushaf,
        account=owner,
    )
    return SimpleNamespace(
        mushaf=mushaf,
        draft_mushaf=draft_mushaf,
        surah=surah,
        ayah=ayah,
        word_ayah=word_ayah,
        word=word,
        provenance=provenance,
        transmission=transmission,
        translation=translation,
        draft_translation=draft_translation,
        recitation=recitation,
        draft_recitation=draft_recitation,
        takhtit=takhtit,
    )


def draft_mushaf_for(test, creator):
    return RasmOlMushaf.objects.create(
        creator=creator,
        slug=unique("staff-mushaf"),
        name="Staff mushaf",
        status=Status.DRAFT,
    )


def draft_translation_for(test, creator):
    return Translation.objects.create(
        creator=creator,
        transmission=test.world.transmission,
        translator=creator,
        language="ar",
        status=Status.DRAFT,
        source="Staff source",
    )


def draft_recitation_for(test, creator):
    return Recitation.objects.create(
        creator=creator,
        transmission=test.world.transmission,
        reciter_account=creator,
        recitation_type="tartil",
        status=Status.DRAFT,
    )


def mushaf_query(test):
    return f"?rasm_ol_mushaf={test.world.mushaf.slug}"


SPECS = [
    {
        "class_name": "MushafWritePermissionTests",
        "route": "mushafs",
        "perm": "rasmolmushaf",
        "model": RasmOlMushaf,
        "visible": lambda test: test.world.mushaf,
        "editable": lambda test: test.world.draft_mushaf,
        "create_payload": lambda test: {
            "slug": unique("created-mushaf"),
            "name": "Created mushaf",
        },
        "update_payload": lambda test, obj: {
            "slug": obj.slug,
            "name": "Updated mushaf",
        },
        "partial_payload": lambda test, obj: {"name": "Patched mushaf"},
        "limited_fields": {"status": "published"},
        "published_lock": "Published Mushaf cannot be edited.",
        "draft_for": draft_mushaf_for,
    },
    {
        "class_name": "SurahWritePermissionTests",
        "route": "surahs",
        "perm": "surah",
        "model": Surah,
        "list_query": mushaf_query,
        "checks_parent_creator": True,
        "visible": lambda test: test.world.surah,
        "editable": lambda test: test.world.surah,
        "create_payload": lambda test: {
            "mushaf_id": str(test.world.mushaf.id),
            "rasm_ol_mushaf_id": str(test.world.mushaf.id),
            "period": "makki",
        },
        "update_payload": lambda test, obj: {
            "mushaf_id": str(test.world.mushaf.id),
            "number": obj.number,
            "period": "madani",
        },
        "partial_payload": lambda test, obj: {"period": "madani"},
    },
    {
        "class_name": "AyahWritePermissionTests",
        "route": "ayahs",
        "perm": "ayah",
        "model": Ayah,
        "checks_parent_creator": True,
        "visible": lambda test: test.world.ayah,
        "editable": lambda test: test.world.ayah,
        "create_payload": lambda test: {
            "surah_id": str(test.world.surah.id),
            "text": "created ayah text",
        },
        "update_payload": lambda test, obj: {
            "number": obj.number,
            "is_bismillah": False,
            "sajdah": "none",
        },
        "partial_payload": lambda test, obj: {"sajdah": "mustahab"},
    },
    {
        "class_name": "WordWritePermissionTests",
        "route": "words",
        "perm": "word",
        "model": Word,
        "checks_parent_creator": True,
        "visible": lambda test: test.world.word,
        "editable": lambda test: test.world.word,
        "create_payload": lambda test: {"ayah_id": str(test.world.word_ayah.id)},
        "update_payload": lambda test, obj: {"ayah": str(test.world.word_ayah.id)},
        "partial_payload": lambda test, obj: {"ayah": str(test.world.ayah.id)},
    },
    {
        "class_name": "TranslationWritePermissionTests",
        "route": "translations",
        "perm": "translation",
        "model": Translation,
        "list_query": mushaf_query,
        "visible": lambda test: test.world.translation,
        "editable": lambda test: test.world.draft_translation,
        "create_payload": lambda test: {
            "rasm_ol_mushaf_id": str(test.world.mushaf.id),
            "translator_id": str(test.owner.id),
            "language": "ur",
            "source": "Created translation",
        },
        "update_payload": lambda test, obj: {
            "language": obj.language,
            "source": "Updated translation",
            "status": Status.DRAFT,
        },
        "partial_payload": lambda test, obj: {"source": "Patched translation"},
        "limited_fields": {"status": "published", "is_primary": True},
        "published_lock": "Published Translation cannot be edited.",
        "draft_for": draft_translation_for,
    },
    {
        "class_name": "RecitationWritePermissionTests",
        "route": "recitations",
        "perm": "recitation",
        "model": Recitation,
        "list_query": mushaf_query,
        "visible": lambda test: test.world.recitation,
        "editable": lambda test: test.world.draft_recitation,
        "create_payload": lambda test: {
            "transmission": str(test.world.transmission.id),
            "reciter_account": str(test.owner.id),
            "recitation_type": "hadr",
        },
        "update_payload": lambda test, obj: {
            "transmission": str(test.world.transmission.id),
            "reciter_account": str(test.owner.id),
            "recitation_type": "updated-type",
            "status": Status.DRAFT,
        },
        "partial_payload": lambda test, obj: {"recitation_location": "Medina"},
        "limited_fields": {"status": "published"},
        "published_lock": "Published Recitation cannot be edited.",
        "draft_for": draft_recitation_for,
    },
    {
        "class_name": "TakhtitWritePermissionTests",
        "route": "takhtits",
        "perm": "takhtit",
        "model": Takhtit,
        "visible": lambda test: test.world.takhtit,
        "editable": lambda test: test.world.takhtit,
        "create_payload": lambda test: {
            "rasm_ol_mushaf": str(test.world.mushaf.id),
            "account": str(test.owner.id),
        },
        "update_payload": lambda test, obj: {
            "rasm_ol_mushaf": str(test.world.mushaf.id),
            "account": str(test.owner.id),
        },
        "partial_payload": lambda test, obj: {"account": str(test.owner.id)},
    },
    {
        "class_name": "ProvenanceWritePermissionTests",
        "route": "provenances",
        "perm": "provenance",
        "model": Provenance,
        "visible": lambda test: test.world.provenance,
        "editable": lambda test: test.world.provenance,
        # update() deletes the child row, which drops the parent out of the
        # viewset queryset. Give each write its own chain so a buggy update
        # cannot turn the following delete check into a 404.
        "isolated_target": lambda test: _provenance_chain(test.owner),
        "create_payload": lambda test: {
            "account_id": str(test.owner.id),
            "role": "narrator",
        },
        "update_payload": lambda test, obj: {
            "account_id": str(test.owner.id),
            "role": "updated-role",
            "recipient": None,
        },
        "partial_payload": lambda test, obj: {
            "account_id": str(test.owner.id),
            "role": "patched-role",
            "recipient": None,
        },
    },
]


class WritePermissionChecks:
    """Shared cases. Subclasses set ``spec`` and are discovered as tests."""

    spec = None

    def setUp(self):
        self.owner = create_user("owner")
        self.reader = create_user("reader")
        self.other = create_user("other")
        self.staff = create_user("staff", is_staff=True)
        self.world = build_world(self.owner)
        self.visible = self.spec["visible"](self)
        self.editable = self.spec["editable"](self)

    def collection(self):
        query = self.spec.get("list_query")
        suffix = query(self) if query else ""
        return f"/{self.spec['route']}/{suffix}"

    def detail(self, obj):
        return f"/{self.spec['route']}/{obj.pk}/"

    def auth(self, user):
        self.client.force_authenticate(user=user)

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"{self.spec['route']} {action} returned {response.status_code}: "
            f"{response.content!r}",
        )

    def perform_write(self, action, obj):
        if action == "create":
            return self.client.post(
                f"/{self.spec['route']}/",
                self.spec["create_payload"](self),
                format="json",
            )
        if action == "update":
            return self.client.put(
                self.detail(obj),
                self.spec["update_payload"](self, obj),
                format="json",
            )
        if action == "partial_update":
            return self.client.patch(
                self.detail(obj),
                self.spec["partial_payload"](self, obj),
                format="json",
            )
        return self.client.delete(self.detail(obj))

    def write_calls(self, obj):
        return tuple(
            (action, lambda action=action: self.perform_write(action, obj))
            for action in ("create", "update", "partial_update", "delete")
        )

    def test_anonymous_can_list(self):
        response = self.client.get(self.collection())
        self.assert_status(response, status.HTTP_200_OK, "list")
        ids = [str(item["id"]) for item in response.data]
        self.assertIn(str(self.visible.pk), ids)

    def test_anonymous_can_retrieve(self):
        response = self.client.get(self.detail(self.visible))
        self.assert_status(response, status.HTTP_200_OK, "retrieve")
        self.assertEqual(
            str(response.data.get("id")),
            str(self.visible.pk),
            response.content,
        )

    def test_anonymous_writes_are_rejected(self):
        before = self.spec["model"].objects.count()
        for action, call in self.write_calls(self.visible):
            with self.subTest(action=action):
                response = call()
                self.assertIn(
                    response.status_code,
                    ANONYMOUS_WRITE_STATUSES,
                    f"{self.spec['route']} anonymous {action} returned "
                    f"{response.status_code}: {response.content!r}",
                )
        self.assertEqual(self.spec["model"].objects.count(), before)
        self.visible.refresh_from_db()

    def test_authenticated_user_without_model_permission_cannot_write(self):
        self.auth(self.reader)
        before = self.spec["model"].objects.count()
        for action, call in self.write_calls(self.editable):
            with self.subTest(action=action):
                response = call()
                self.assert_status(response, status.HTTP_403_FORBIDDEN, action)
        self.assertEqual(self.spec["model"].objects.count(), before)
        self.editable.refresh_from_db()

    def test_user_with_permission_can_create(self):
        self.owner = grant(self.owner, self.spec["perm"], "add")
        self.auth(self.owner)
        before = self.spec["model"].objects.count()
        response = self.client.post(
            f"/{self.spec['route']}/",
            self.spec["create_payload"](self),
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        self.assertEqual(self.spec["model"].objects.count(), before + 1)

    def test_user_with_permission_can_update(self):
        self.owner = grant(self.owner, self.spec["perm"], "change")
        self.auth(self.owner)
        response = self.client.put(
            self.detail(self.editable),
            self.spec["update_payload"](self, self.editable),
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "update")

    def test_user_with_permission_can_partial_update(self):
        self.owner = grant(self.owner, self.spec["perm"], "change")
        self.auth(self.owner)
        response = self.client.patch(
            self.detail(self.editable),
            self.spec["partial_payload"](self, self.editable),
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "partial_update")

    def test_user_with_permission_can_delete(self):
        self.owner = grant(self.owner, self.spec["perm"], "delete")
        self.auth(self.owner)
        response = self.client.delete(self.detail(self.editable))
        self.assert_status(response, status.HTTP_204_NO_CONTENT, "delete")
        self.assertFalse(
            self.spec["model"].objects.filter(pk=self.editable.pk).exists()
        )

    def test_non_creator_with_model_permission_cannot_update_or_delete(self):
        self.other = grant(self.other, self.spec["perm"], "change", "delete")
        self.auth(self.other)
        isolated = self.spec.get("isolated_target")
        for action in ("update", "partial_update", "delete"):
            with self.subTest(action=action):
                obj = isolated(self) if isolated else self.editable
                response = self.perform_write(action, obj)
                self.assert_status(response, status.HTTP_403_FORBIDDEN, action)
                self.assertTrue(self.spec["model"].objects.filter(pk=obj.pk).exists())

    def test_user_with_add_permission_cannot_create_under_another_users_parent(self):
        if not self.spec.get("checks_parent_creator"):
            self.skipTest("this viewset does not check the parent creator")
        self.other = grant(self.other, self.spec["perm"], "add")
        self.auth(self.other)
        before = self.spec["model"].objects.count()
        response = self.client.post(
            f"/{self.spec['route']}/",
            self.spec["create_payload"](self),
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "create")
        self.assertEqual(self.spec["model"].objects.count(), before)

    def test_non_staff_cannot_set_limited_fields(self):
        limited = self.spec.get("limited_fields")
        if not limited:
            self.skipTest("this viewset has no limited fields")
        self.owner = grant(self.owner, self.spec["perm"], "add", "change")
        self.auth(self.owner)
        for field, value in limited.items():
            with self.subTest(field=field, value=value):
                create_payload = self.spec["create_payload"](self)
                create_payload[field] = value
                created = self.client.post(
                    f"/{self.spec['route']}/",
                    create_payload,
                    format="json",
                )
                self.assert_status(created, status.HTTP_403_FORBIDDEN, "create")
                self.assertIn(field, str(created.data))
                patched = self.client.patch(
                    self.detail(self.editable),
                    {field: value},
                    format="json",
                )
                self.assert_status(patched, status.HTTP_403_FORBIDDEN, "partial_update")
                self.assertIn(field, str(patched.data))

    def test_non_staff_cannot_edit_published_record(self):
        message = self.spec.get("published_lock")
        if not message:
            self.skipTest("this viewset does not lock published records")
        self.owner = grant(self.owner, self.spec["perm"], "change")
        self.auth(self.owner)
        response = self.client.patch(
            self.detail(self.visible),
            self.spec["partial_payload"](self, self.visible),
            format="json",
        )
        self.assert_status(response, status.HTTP_403_FORBIDDEN, "partial_update")
        self.assertIn(message, str(response.data))

    def test_staff_creator_can_set_published_status(self):
        draft_for = self.spec.get("draft_for")
        if draft_for is None:
            self.skipTest("this viewset does not limit status")
        obj = draft_for(self, self.staff)
        self.staff = grant(self.staff, self.spec["perm"], "change")
        self.auth(self.staff)
        response = self.client.patch(
            self.detail(obj),
            {"status": Status.PUBLISHED},
            format="json",
        )
        self.assert_status(response, status.HTTP_200_OK, "partial_update")
        obj.refresh_from_db()
        self.assertEqual(obj.status, Status.PUBLISHED)


_OMIT = object()

SURAH_NAMES = [
    {
        "name": "Al-Fatiha",
        "pronunciation": "al-fatiha",
        "translation": "The Opening",
        "transliteration": "al-fatihah",
    },
    {
        "name": "The Opening",
        "pronunciation": "the opening",
        "translation": "Opening",
        "transliteration": "opening",
    },
]


def _name_rows(surah):
    return list(
        surah.names.order_by("name").values(
            "name",
            "pronunciation",
            "translation",
            "transliteration",
            "surah_id",
        )
    )


def _expected_names(surah_id, names):
    return sorted(
        (
            {
                "name": item["name"],
                "pronunciation": item["pronunciation"],
                "translation": item["translation"],
                "transliteration": item["transliteration"],
                "surah_id": surah_id,
            }
            for item in names
        ),
        key=lambda row: row["name"],
    )


class SurahNameChecks:
    def _surah_body(self, names=_OMIT, **extra):
        body = {
            "mushaf_id": str(self.world.mushaf.id),
            "rasm_ol_mushaf_id": str(self.world.mushaf.id),
            "period": "makki",
        }
        if names is not _OMIT:
            body["names"] = names
        body.update(extra)
        return body

    def test_create_saves_one_surah_name_per_entry(self):
        self.owner = grant(self.owner, self.spec["perm"], "add")
        self.auth(self.owner)
        response = self.client.post(
            f"/{self.spec['route']}/",
            self._surah_body(SURAH_NAMES),
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        surah = Surah.objects.get(pk=response.data["id"])
        self.assertEqual(_name_rows(surah), _expected_names(surah.id, SURAH_NAMES))
        self.assertTrue(
            RomSurahs.objects.filter(
                surah=surah, rasm_ol_mushaf=self.world.mushaf
            ).exists()
        )

    def test_create_without_names_saves_no_surah_name_rows(self):
        self.owner = grant(self.owner, self.spec["perm"], "add")
        self.auth(self.owner)
        cases = {"missing": _OMIT, "empty": []}
        for label, names in cases.items():
            with self.subTest(names=label):
                before = SurahName.objects.count()
                response = self.client.post(
                    f"/{self.spec['route']}/",
                    self._surah_body(names),
                    format="json",
                )
                self.assert_status(response, status.HTTP_201_CREATED, "create")
                surah = Surah.objects.get(pk=response.data["id"])
                self.assertEqual(_name_rows(surah), [])
                self.assertEqual(SurahName.objects.count(), before)

    def test_update_with_names_replaces_existing_rows(self):
        self.owner = grant(self.owner, self.spec["perm"], "change")
        self.auth(self.owner)
        replacement = [
            {
                "name": "Al-Baqara",
                "pronunciation": "al-baqara",
                "translation": "The Cow",
                "transliteration": "al-baqarah",
            }
        ]
        for action in ("update", "partial_update"):
            with self.subTest(action=action):
                old = SurahName.objects.create(
                    surah=self.editable,
                    name=f"Old {action}",
                    pronunciation="old-p",
                    translation="old-t",
                    transliteration="old-tr",
                )
                body = self._surah_body(replacement, period="madani")
                if action == "update":
                    response = self.client.put(
                        self.detail(self.editable), body, format="json"
                    )
                else:
                    response = self.client.patch(
                        self.detail(self.editable), body, format="json"
                    )
                self.assert_status(response, status.HTTP_200_OK, action)
                self.assertFalse(SurahName.objects.filter(pk=old.pk).exists())
                self.assertEqual(
                    _name_rows(self.editable),
                    _expected_names(self.editable.id, replacement),
                )

    def test_update_without_names_leaves_existing_rows(self):
        self.owner = grant(self.owner, self.spec["perm"], "change")
        self.auth(self.owner)
        for action in ("update", "partial_update"):
            with self.subTest(action=action):
                SurahName.objects.create(
                    surah=self.editable,
                    name=f"Keep {action}",
                    pronunciation="keep-p",
                    translation="keep-t",
                    transliteration="keep-tr",
                )
                before = _name_rows(self.editable)
                body = self._surah_body(period="madani")
                if action == "update":
                    response = self.client.put(
                        self.detail(self.editable), body, format="json"
                    )
                else:
                    response = self.client.patch(
                        self.detail(self.editable), body, format="json"
                    )
                self.assert_status(response, status.HTTP_200_OK, action)
                self.assertEqual(_name_rows(self.editable), before)

    def test_invalid_name_does_not_leave_surah_rows(self):
        self.owner = grant(self.owner, self.spec["perm"], "add")
        self.auth(self.owner)
        before = (
            Surah.objects.count(),
            SurahName.objects.count(),
            RomSurahs.objects.count(),
        )
        response = self.client.post(
            f"/{self.spec['route']}/",
            self._surah_body(
                [
                    {
                        "name": "x" * 51,
                        "pronunciation": "too-long",
                        "translation": "Too long",
                        "transliteration": "too-long",
                    }
                ]
            ),
            format="json",
        )
        self.assert_status(response, status.HTTP_400_BAD_REQUEST, "create")
        self.assertEqual(
            (
                Surah.objects.count(),
                SurahName.objects.count(),
                RomSurahs.objects.count(),
            ),
            before,
        )


class AyahLengthChecks:
    def test_created_ayah_text_length_is_seventeen(self):
        self.owner = grant(self.owner, self.spec["perm"], "add")
        self.auth(self.owner)
        text = "created ayah text"
        response = self.client.post(
            f"/{self.spec['route']}/",
            {"surah_id": str(self.world.surah.id), "text": text},
            format="json",
        )
        self.assert_status(response, status.HTTP_201_CREATED, "create")
        ayah = Ayah.objects.get(pk=response.data["id"])
        stored = list(
            WordText.objects.filter(word__ayah=ayah)
            .order_by("word__created_at", "word_id")
            .values_list("text", flat=True)
        )
        self.assertEqual(" ".join(stored), text)
        self.assertEqual(len(text), 17)
        self.assertEqual(ayah.length, 17)
        self.assertEqual(response.data["length"], 17)


def _build_test_case(spec):
    bases = [WritePermissionChecks]
    if spec["route"] == "surahs":
        bases.insert(0, SurahNameChecks)
    if spec["route"] == "ayahs":
        bases.insert(0, AyahLengthChecks)
    cls = type(spec["class_name"], tuple(bases + [APITestCase]), {"spec": spec})
    cls.__module__ = __name__
    return override_settings(ALLOWED_HOSTS=["*"])(cls)


for _spec in SPECS:
    globals()[_spec["class_name"]] = _build_test_case(_spec)
