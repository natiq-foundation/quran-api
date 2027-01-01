from django.db import models, transaction
from django.contrib.auth.models import AbstractUser

# from core.models import Phrase
from core.expressions import UUIDv7


class CustomUser(AbstractUser):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    first_name = None
    last_name = None
    display_name = models.CharField(max_length=255)
    birth_date = models.DateTimeField(blank=True, null=True)
    death_date = models.DateTimeField(blank=True, null=True)
    is_dead = models.BooleanField(default=False)


class UserName(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="names")
    language = models.CharField(max_length=3)

    GIVEN_NAME = "given_name"
    FAMILY_NAME = "family_name"
    NASAB_NAME = "nasab_name"
    NICK_NAME = "nick_name"
    TITLE_NAME = "title_name"
    LAQAB_NAME = "laqab_name"
    KUNYAH_NAME = "kunyah_name"
    NISBAH_NAME = "nisbah_name"

    NAME_TYPE_CHOICES = [
        (GIVEN_NAME, "Given Name"),
        (FAMILY_NAME, "Family Name"),
        (NASAB_NAME, "Nasab"),
        (NICK_NAME, "Nick Name"),
        (TITLE_NAME, "Title"),
        (LAQAB_NAME, "Laqab"),
        (KUNYAH_NAME, "Kunyah"),
        (NISBAH_NAME, "Nisbah"),
    ]
    type = models.CharField(
        max_length=16,
        choices=NAME_TYPE_CHOICES,
    )
    text = models.TextField()
    is_primary = models.BooleanField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs) -> None:
        # uuidv7 is a database default, so pk can already be set on an unsaved
        # row. _state.adding is what distinguishes INSERT from UPDATE.
        with transaction.atomic():
            if self.is_primary and self.user_id:
                siblings = UserName.objects.filter(
                    user_id=self.user_id, is_primary=True
                )
                if not self._state.adding and self.pk:
                    siblings = siblings.exclude(pk=self.pk)
                siblings.update(is_primary=False)
            super().save(*args, **kwargs)


class MessengerAccount(models.Model):
    """Links a local user to an external messenger identity.

    Eitaa (and later other providers) always get their own User row. There is
    no linking to an existing password account.
    """

    EITAA = "eitaa"
    PROVIDER_CHOICES = [
        (EITAA, "Eitaa"),
    ]

    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    user = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="messenger_accounts"
    )
    provider = models.CharField(max_length=32, choices=PROVIDER_CHOICES)
    external_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "external_id"],
                name="account_messengeraccount_provider_external_id_uniq",
            )
        ]

    def __str__(self) -> str:
        return f"{self.provider}:{self.external_id}"
