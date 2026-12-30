"""Coverage for the ensure_superuser management command.

The command creates or updates a superuser from DJANGO_SUPERUSER_USERNAME,
DJANGO_SUPERUSER_EMAIL, and DJANGO_SUPERUSER_PASSWORD. Missing env vars
skip the command. DJANGO_SUPERUSER_PASSWORD_RESET=1 resets the password
of an existing user.

Failures are left failing. Nothing here is skipped or marked xfail, and
these tests do not change the application code.
"""

import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from account.tests.utils import PASSWORD, create_user

User = get_user_model()

ENV_KEYS = (
    "DJANGO_SUPERUSER_USERNAME",
    "DJANGO_SUPERUSER_EMAIL",
    "DJANGO_SUPERUSER_PASSWORD",
    "DJANGO_SUPERUSER_PASSWORD_RESET",
)


def run_command():
    out = StringIO()
    call_command("ensure_superuser", stdout=out)
    return out.getvalue()


class EnsureSuperuserCommandTests(TestCase):
    def setUp(self):
        self.env = {
            "DJANGO_SUPERUSER_USERNAME": "ensuredadmin",
            "DJANGO_SUPERUSER_EMAIL": "ensured@example.com",
            "DJANGO_SUPERUSER_PASSWORD": PASSWORD,
            "DJANGO_SUPERUSER_PASSWORD_RESET": "0",
        }

    def test_skips_when_required_env_vars_are_missing(self):
        cleared = {key: "" for key in ENV_KEYS}
        with patch.dict(os.environ, cleared, clear=False):
            for key in ENV_KEYS:
                os.environ.pop(key, None)
            output = run_command()
        self.assertIn("Skipping ensure_superuser", output)
        self.assertFalse(User.objects.filter(username="ensuredadmin").exists())

    def test_creates_a_superuser_from_env(self):
        with patch.dict(os.environ, self.env, clear=False):
            output = run_command()
        self.assertIn("Created superuser: ensuredadmin", output)
        user = User.objects.get(username="ensuredadmin")
        self.assertEqual(user.email, "ensured@example.com")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.check_password(PASSWORD))

    def test_existing_superuser_is_left_unchanged_when_already_current(self):
        with patch.dict(os.environ, self.env, clear=False):
            run_command()
            output = run_command()
        self.assertIn("Superuser already up-to-date: ensuredadmin", output)
        self.assertEqual(User.objects.filter(username="ensuredadmin").count(), 1)

    def test_updates_email_and_staff_flags_on_an_existing_user(self):
        user = create_user("ensuredadmin", email="old@example.com")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        with patch.dict(os.environ, self.env, clear=False):
            output = run_command()
        self.assertIn("Updated superuser: ensuredadmin", output)
        user.refresh_from_db()
        self.assertEqual(user.email, "ensured@example.com")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.check_password(PASSWORD))

    def test_password_reset_flag_updates_the_password(self):
        with patch.dict(os.environ, self.env, clear=False):
            run_command()
        reset_env = {
            **self.env,
            "DJANGO_SUPERUSER_PASSWORD": "ReplacementPass123!",
            "DJANGO_SUPERUSER_PASSWORD_RESET": "1",
        }
        with patch.dict(os.environ, reset_env, clear=False):
            output = run_command()
        self.assertIn("Updated superuser: ensuredadmin", output)
        user = User.objects.get(username="ensuredadmin")
        self.assertTrue(user.check_password("ReplacementPass123!"))
        self.assertFalse(user.check_password(PASSWORD))

    def test_password_is_not_reset_without_the_flag(self):
        with patch.dict(os.environ, self.env, clear=False):
            run_command()
        unchanged = {
            **self.env,
            "DJANGO_SUPERUSER_PASSWORD": "ReplacementPass123!",
            "DJANGO_SUPERUSER_PASSWORD_RESET": "0",
        }
        with patch.dict(os.environ, unchanged, clear=False):
            output = run_command()
        self.assertIn("Superuser already up-to-date: ensuredadmin", output)
        user = User.objects.get(username="ensuredadmin")
        self.assertTrue(user.check_password(PASSWORD))
        self.assertFalse(user.check_password("ReplacementPass123!"))
