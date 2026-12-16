"""Shared fixtures for Quran HTTP tests.

Imported by test modules only. Not part of the API.
"""

import uuid
from types import SimpleNamespace

from rest_framework.test import APITestCase

from quran.models import (
    Ayah,
    RasmOlMushaf,
    RomSurahs,
    Status,
    Surah,
    Transmission,
)
from quran.tests import create_user, grant, unique


class QuranAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()
        # Unhandled view errors become HTTP 500 responses so assertions can
        # report the status and body instead of aborting the test method.
        self.client.raise_request_exception = False

    def auth(self, user):
        self.client.force_authenticate(user=user)

    def assert_status(self, response, expected, action):
        self.assertEqual(
            response.status_code,
            expected,
            f"{action} returned {response.status_code}: {response.content[:1200]!r}",
        )


def editor(username, *model_actions):
    """User granted ``action_model`` permissions. ``model_actions`` is (model, action)."""
    user = create_user(username)
    by_model = {}
    for model_name, action in model_actions:
        by_model.setdefault(model_name, []).append(action)
    for model_name, actions in by_model.items():
        user = grant(user, model_name, *actions)
    return user


def make_mushaf(creator, label, *, status=Status.PUBLISHED, name=None):
    return RasmOlMushaf.objects.create(
        creator=creator,
        slug=unique(label)[:50],
        name=name or label,
        status=status,
    )


def make_surah(creator, number, *, period="makki"):
    return Surah.objects.create(
        creator=creator,
        number=number,
        period=period,
        has_bismillah=True,
        bismillah_text="بسم الله الرحمن الرحيم",
    )


def link_surah(creator, mushaf, surah, order=1):
    return RomSurahs.objects.create(
        creator=creator,
        rasm_ol_mushaf=mushaf,
        surah=surah,
        order=order,
    )


def make_ayah(creator, surah, number, *, sajdah="none", is_bismillah=False):
    return Ayah.objects.create(
        creator=creator,
        surah=surah,
        number=number,
        sajdah=sajdah,
        is_bismillah=is_bismillah,
    )


def make_transmission(creator, mushaf, label, *, name=None):
    return Transmission.objects.create(
        creator=creator,
        rasm_ol_mushaf=mushaf,
        slug=unique(label)[:50],
        name=name or label,
    )


def manuscript(creator, label, *, surah_number=1, ayah_count=1, status=Status.PUBLISHED):
    """Published-by-default mushaf with a linked surah and ayahs."""
    mushaf = make_mushaf(creator, label, status=status, name=label)
    surah = make_surah(creator, surah_number)
    link_surah(creator, mushaf, surah, 1)
    ayahs = [
        make_ayah(creator, surah, number, is_bismillah=(number == 1))
        for number in range(1, ayah_count + 1)
    ]
    transmission = make_transmission(creator, mushaf, label)
    return SimpleNamespace(
        mushaf=mushaf,
        surah=surah,
        ayahs=ayahs,
        ayah=ayahs[0],
        transmission=transmission,
    )


def fresh_id():
    return uuid.uuid4()
