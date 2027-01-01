from django.db.models.fields import TextField
from django.db import models, transaction
from account.models import CustomUser
from core.models import File
from django.conf.global_settings import LANGUAGES
from core.expressions import UUIDv7


class Status(models.TextChoices):
    DRAFT = "draft", "Draft"
    PENDING_REVIEW = "pending_review", "Pending review"
    PUBLISHED = "published", "Published"


class RasmOlMushaf(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="mushafs"
    )
    slug = models.CharField(max_length=50, unique=True)
    name = models.TextField()
    status = models.CharField(
        max_length=50, choices=Status.choices, default=Status.DRAFT
    )
    is_primary = models.BooleanField(default=False)
    # preservers = ArrayField(models.ForeignKey(
    #    CustomUser, on_delete=models.CASCADE, related_name="preservers_rasmOlMushaf"
    # ))
    # collector = models.ForeignKey(
    #    CustomUser, on_delete=models.CASCADE, related_name="collector_rasmOlMushaf"
    # )
    compiler = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="compiler_rasmOlMushaf",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> TextField:
        return self.name

class RomSurahs(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="rom_surahs_creator"
    )
    rasm_ol_mushaf = models.ForeignKey(
        RasmOlMushaf, on_delete=models.CASCADE, related_name="rom_surahs_rasm_ol_mushaf"
    )
    surah = models.ForeignKey(
        "Surah", on_delete=models.CASCADE, related_name="rom_surahs_surah"
    )
    order = models.IntegerField()

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

class RomAyahs(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="rom_ayahs_creator"
    )
    rom_surah = models.ForeignKey(
        RomSurahs, on_delete=models.CASCADE, related_name="rom_ayahs_surahs"
    )
    ayah = models.ForeignKey(
        "Ayah", on_delete=models.CASCADE, related_name="rom_ayahs_ayah"
    )
    order = models.IntegerField()

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


# class RomSurahAyahs(models.Model):
#     """
#     Rasm ol mushaf <-> Surah <-> Ayahs
#     """
# 
#     id = models.UUIDField(
#         db_default=UUIDv7(), primary_key=True, editable=False, unique=True
#     )
#     creator = models.ForeignKey(
#         CustomUser, on_delete=models.CASCADE, related_name="rom_surah_ayahs_creator"
#     )
#     rasm_ol_mushaf = models.ForeignKey(
#         RasmOlMushaf, on_delete=models.CASCADE, related_name="rom_surah_ayahs_rom"
#     )
#     surah = models.ForeignKey(
#         "Surah", on_delete=models.CASCADE, related_name="rom_surah_ayahs_surah"
#     )
#     ayah = models.ForeignKey(
#         "Ayah", on_delete=models.CASCADE, related_name="rom_surah_ayahs_ayah"
#     )
# 
#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)
# 
#     class Meta:
#         constraints = [
#             models.UniqueConstraint(
#                 fields=["rasm_ol_mushaf", "surah", "ayah"],
#                 name="unique_mushaf_surah_ayah",
#             )
#         ]
# 

class Provenance(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="provenances_creator"
    )
    account = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="provenances_acc"
    )
    child_provenance = models.OneToOneField(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="parent_provenance",
    )
    role = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class Transmission(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="transmission_creator"
    )
    rasm_ol_mushaf = models.ForeignKey(
        RasmOlMushaf, on_delete=models.CASCADE, related_name="transmission"
    )
    slug = models.CharField(max_length=50, unique=True)
    name = models.TextField()
    provenances = models.ForeignKey(
        Provenance, on_delete=models.CASCADE, related_name="transmission", null=True
    )
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["rasm_ol_mushaf"],
                condition=models.Q(is_primary=True),
                name="unique_primary_transmission_per_mushaf",
            )
        ]

    def save(self, *args, **kwargs) -> None:
        # uuidv7 is a database default, so pk can already be set on an unsaved
        # row. _state.adding is what distinguishes INSERT from UPDATE.
        with transaction.atomic():
            siblings = Transmission.objects.filter(
                rasm_ol_mushaf_id=self.rasm_ol_mushaf_id
            )
            if not self._state.adding and self.pk:
                siblings = siblings.select_for_update().exclude(pk=self.pk)
            else:
                siblings = siblings.select_for_update()
            # Existing fixtures create the first transmission without
            # is_primary=True. Promote that first row so list endpoints that
            # default to the primary transmission still return its content.
            if self._state.adding and not self.is_primary and not siblings.exists():
                self.is_primary = True
            if self.is_primary:
                siblings.filter(is_primary=True).update(is_primary=False)
            super().save(*args, **kwargs)


class Surah(models.Model):
    PERIOD_CHOICES = [
        ("makki", "Makki"),
        ("madani", "Madani"),
    ]

    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="surahs"
    )
    number = models.IntegerField()
    period = models.CharField(
        max_length=50, choices=PERIOD_CHOICES, blank=True, null=True
    )
    has_bismillah = models.BooleanField(default=True)
    bismillah_text = models.TextField(blank=True, null=True)
    search_terms = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["number"]
        # TODO: Check this later
        # unique_together = ["rasm_ol_mushafs", "number"]

    def __str__(self) -> str:
        return f"{self.number}"


class Ayah(models.Model):
    SAJDAH_CHOICES = [("none", "None"), ("vajib", "Vajib"), ("mustahab", "Mustahab")]

    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="ayahs"
    )
    surah = models.ForeignKey(Surah, on_delete=models.CASCADE, related_name="ayahs")
    number = models.IntegerField()
    sajdah = models.CharField(
        max_length=20, choices=SAJDAH_CHOICES, default="none", null=True
    )
    is_bismillah = models.BooleanField(default=False)
    length = models.IntegerField(
        default=0, help_text="Character count of the ayah text (joined words)"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["number"]
        unique_together = ["surah", "number"]

    def __str__(self) -> str:
        return f"{self.number}"

    def calculate_length(self) -> int:
        """Calculate the character count of the ayah text by joining all words."""
        parts = []
        for word in self.words.all().order_by("id"):
            word_text = word.word_texts.first()
            if word_text and word_text.text:
                parts.append(word_text.text)
        if not parts:
            return 0
        return len(" ".join(parts))

    def save(self, *args, **kwargs) -> None:
        """Override save to automatically calculate and update length."""
        # uuidv7 is a database default, so pk can already be set on an unsaved
        # row. _state.adding is what distinguishes INSERT from UPDATE.
        if not self._state.adding:
            update_fields = kwargs.get("update_fields")
            if update_fields is None or "length" in update_fields:
                self.length = self.calculate_length()
        super().save(*args, **kwargs)


class Bookmark(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    user = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="bookmarks"
    )
    ayah = models.ForeignKey(Ayah, on_delete=models.CASCADE, related_name="bookmarks")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "ayah"],
                name="unique_user_ayah_bookmark",
            )
        ]

    def __str__(self) -> str:
        return f"{self.user_id} - {self.ayah_id}"


class Word(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="words"
    )
    ayah = models.ForeignKey(Ayah, on_delete=models.CASCADE, related_name="words")
    # text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs) -> None:
        """Override save to update the parent ayah's length."""
        previous_ayah_id = None
        if not self._state.adding:
            previous_ayah_id = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("ayah_id", flat=True)
                .first()
            )
        super().save(*args, **kwargs)
        ayah_ids = {self.ayah_id}
        if previous_ayah_id and previous_ayah_id != self.ayah_id:
            ayah_ids.add(previous_ayah_id)
        for ayah in Ayah.objects.filter(pk__in=ayah_ids):
            ayah.length = ayah.calculate_length()
            ayah.save(update_fields=["length"])

    def delete(self, *args, **kwargs) -> None:
        """Override delete to update the parent ayah's length."""
        ayah = self.ayah
        super().delete(*args, **kwargs)
        # Update the parent ayah's length
        ayah.length = ayah.calculate_length()
        ayah.save(update_fields=["length"])


class WordText(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="words_texts"
    )
    word = models.ForeignKey(Word, on_delete=models.CASCADE, related_name="word_texts")
    transmission = models.ForeignKey(
        Transmission, on_delete=models.CASCADE, related_name="word_texts"
    )
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> TextField:
        return self.text


class Translation(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="translations"
    )
    transmission = models.ForeignKey(
        Transmission, on_delete=models.CASCADE, related_name="translations"
    )
    translator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="translated_works"
    )
    language = models.CharField(
        max_length=7, choices=LANGUAGES
    )  # ISO 639-1 language code
    release_date = models.DateField(blank=True, null=True)
    source = models.CharField(max_length=300, blank=True, null=True)
    # approved = models.BooleanField(default=False)
    status = models.CharField(
        max_length=50, choices=Status.choices, default=Status.DRAFT
    )
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ["translator", "language"]

    def __str__(self) -> str:
        return f"{self.mushaf.name} - {self.language} by {self.translator.username}"


class AyahTranslation(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="ayah_translations"
    )
    translation = models.ForeignKey(
        Translation, on_delete=models.CASCADE, related_name="ayah_translations"
    )
    ayah = models.ForeignKey(
        Ayah, on_delete=models.CASCADE, related_name="translations"
    )
    text = models.TextField()
    bismillah = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # class Meta:
    #    unique_together = ['translation', 'ayah']

    def __str__(self) -> str:
        return f"{self.translation.language} - {self.ayah}"


class AyahBreakerType(models.TextChoices):
    PAGE = "page", "Page"
    JUZ = "juz", "Juz"
    HIZB = "hizb", "Hizb"
    RUB = "rub", "Rub"
    MANZIL = "manzil", "Manzil"
    RUKU = "ruku", "Ruku"


class Takhtit(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="takhtits"
    )
    rasm_ol_mushaf = models.ForeignKey(
        RasmOlMushaf, on_delete=models.CASCADE, related_name="takhtits"
    )
    account = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="takhtit_accounts"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return str(self.account)


class AyahBreaker(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="ayah_breakers"
    )
    ayah = models.ForeignKey(Ayah, on_delete=models.CASCADE, related_name="breakers")
    owner = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="owned_ayah_breakers",
        null=True,
        blank=True,
    )
    takhtit = models.ForeignKey(
        Takhtit,
        on_delete=models.CASCADE,
        related_name="ayah_breakers",
        null=True,
        blank=True,
    )
    type = models.CharField(max_length=20, choices=AyahBreakerType.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.type} - {self.ayah}"


class WordBreaker(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="word_breakers"
    )
    word = models.ForeignKey(Word, on_delete=models.CASCADE, related_name="breakers")
    owner = models.ForeignKey(
        CustomUser,
        on_delete=models.CASCADE,
        related_name="owned_word_breakers",
        null=True,
        blank=True,
    )
    takhtit = models.ForeignKey(
        Takhtit,
        on_delete=models.CASCADE,
        related_name="word_breakers",
        null=True,
        blank=True,
    )
    TYPE_CHOICES = [
        ("line", "Line"),
    ]
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default="line")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.type} - {self.word}"


class Recitation(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    creator = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="recitations"
    )
    transmission = models.ForeignKey(
        Transmission, on_delete=models.CASCADE, related_name="recitations"
    )
    reciter_account = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="recited_works"
    )
    is_primary = models.BooleanField(default=False)
    recitation_date = models.DateField(blank=True, null=True)
    recitation_location = models.TextField(blank=True, null=True)
    recitation_type = models.TextField()
    status = models.CharField(
        max_length=50, choices=Status.choices, default=Status.DRAFT
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return (
            f"Recitation by {self.reciter_account.username} on {self.recitation_date}"
        )


class RecitationSurah(models.Model):
    """Associates a Recitation with a specific Surah and the corresponding audio file."""

    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    recitation = models.ForeignKey(
        Recitation, on_delete=models.CASCADE, related_name="recitation_surahs"
    )
    surah = models.ForeignKey(
        Surah, on_delete=models.CASCADE, related_name="recitation_surahs"
    )
    file = models.ForeignKey(
        File, on_delete=models.CASCADE, related_name="recitation_surahs"
    )
    duration = models.DurationField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ["recitation", "surah"]

    def __str__(self) -> str:
        return f"{self.recitation} - Surah {self.surah.number}"


class RecitationSurahTimestamp(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    recitation_surah = models.ForeignKey(
        RecitationSurah, on_delete=models.CASCADE, related_name="timestamps"
    )
    start_time = models.TimeField()
    end_time = models.TimeField(null=True, blank=True)
    word = models.ForeignKey(
        Word,
        on_delete=models.CASCADE,
        related_name="recitation_timestamps",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_time"]

    def __str__(self) -> str:
        return f"Timestamp for {self.recitation_surah} at {self.start_time}"


class SurahName(models.Model):
    id = models.UUIDField(
        db_default=UUIDv7(), primary_key=True, editable=False, unique=True
    )
    surah = models.ForeignKey(Surah, on_delete=models.CASCADE, related_name="names")
    name = models.CharField(max_length=50)
    pronunciation = models.TextField(blank=True, null=True)
    translation = models.TextField(blank=True, null=True)
    transliteration = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
