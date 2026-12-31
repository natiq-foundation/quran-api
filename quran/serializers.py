from rest_framework.utils.serializer_helpers import ReturnDict
from rest_framework import serializers
from django.db import models, transaction
from django.conf.global_settings import LANGUAGES
from drf_spectacular.utils import extend_schema_field
from core.rtl_languages import RTL_LANGUAGE_CODES
from datetime import timedelta

from quran.models import (
    RasmOlMushaf,
    RomSurahs,
    Surah,
    SurahName,
    Ayah,
    Bookmark,
    Takhtit,
    Word,
    WordText,
    Translation,
    AyahTranslation,
    AyahBreaker,
    WordBreaker,
    Provenance,
    Recitation,
    Transmission,
    RecitationSurah,
)
from account.models import CustomUser

class RecursiveField(serializers.Serializer):
    def to_representation(self, value):
        serializer = self.parent.__class__(value, context=self.context)
        return serializer.data

    def to_internal_value(self, data):
        serializer = self.parent.__class__(data=data, context=self.context)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class TransmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transmission
        fields = ["id", "slug", "name", "provenances", "is_primary"]
        read_only_fields = ["id"]

    def validate_slug(self, value):
        duplicates = Transmission.objects.filter(slug=value)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError(
                "transmission with this slug already exists."
            )
        return value


class MushafSerializer(serializers.ModelSerializer):
    # Transmission.rasm_ol_mushaf uses related_name="transmission".
    transmissions = TransmissionSerializer(
        source="transmission", read_only=True, many=True
    )

    class Meta:
        model = RasmOlMushaf
        fields = [
            "id",
            "slug",
            "name",
            "status",
            # "collector",
            "compiler",
            "is_primary",
            "transmissions",
        ]
        read_only_fields = ["creator"]

    def create(self, validated_data):
        return RasmOlMushaf.objects.create(**validated_data)


class SurahNameSerializer(serializers.ModelSerializer):
    class Meta:
        model = SurahName
        fields = ["name", "pronunciation", "translation", "transliteration"]
        read_only_fields = ["creator"]


class SurahNameWithIdSerializer(SurahNameSerializer):
    class Meta(SurahNameSerializer.Meta):
        fields = ["id", *SurahNameSerializer.Meta.fields]


class SurahBismillahSerializer(serializers.Serializer):
    is_ayah = serializers.BooleanField()
    text = serializers.CharField(allow_null=True)


class SurahSajdahSerializer(serializers.Serializer):
    ayah_id = serializers.UUIDField()
    ayah_number = serializers.IntegerField()
    sajdah = serializers.ChoiceField(choices=[c for c in Ayah.SAJDAH_CHOICES if c[0] != "none"])


class SurahSerializer(serializers.ModelSerializer):
    mushaf_id = serializers.UUIDField(write_only=True, required=True)
    number_of_ayahs = serializers.SerializerMethodField(read_only=True)
    bismillah = serializers.SerializerMethodField(read_only=True)
    sajdahs = serializers.SerializerMethodField(read_only=True)
    names = SurahNameSerializer(many=True, required=False)

    class Meta:
        model = Surah
        fields = [
            "id",
            # "rom_surahs_surah",
            "mushaf_id",
            "names",
            "number",
            "period",
            "search_terms",
            "number_of_ayahs",
            "bismillah",
            "sajdahs",
        ]
        read_only_fields = ["creator", "number"]

    @extend_schema_field(SurahBismillahSerializer(allow_null=True))
    def get_bismillah(self, instance):
        if not instance.has_bismillah:
            return None
        # Get the first ayah of this surah
        first_ayah = instance.ayahs.order_by("number").first()
        text = instance.bismillah_text
        is_ayah = first_ayah.is_bismillah if first_ayah else False
        return {"is_ayah": is_ayah, "text": text}

    @extend_schema_field(serializers.IntegerField())
    def get_number_of_ayahs(self, instance):
        return instance.ayahs.count()

    @extend_schema_field(SurahSajdahSerializer(many=True))
    def get_sajdahs(self, instance):
        ayahs = getattr(instance, "sajdah_ayahs", None)
        if ayahs is None:
            ayahs = instance.ayahs.filter(
                sajdah__in=["vajib", "mustahab"]
            ).order_by("number")
        return [
            {
                "ayah_id": ayah.id,
                "ayah_number": ayah.number,
                "sajdah": ayah.sajdah,
            }
            for ayah in ayahs
        ]

    def get_names(self, instance):
        return instance.names.all()

    def _save_names(self, surah, names):
        """Replace this surah's names. An empty list clears them."""
        surah.names.all().delete()
        if not names:
            return
        SurahName.objects.bulk_create(
            [
                SurahName(
                    surah=surah,
                    name=item["name"],
                    pronunciation=item.get("pronunciation") or None,
                    translation=item.get("translation") or None,
                    transliteration=item.get("transliteration") or None,
                )
                for item in names
                if item.get("name")
            ]
        )

    def create(self, validated_data):
        mushaf_id = validated_data.pop("mushaf_id")
        names = validated_data.pop("names", None)
        creator = validated_data.get("creator") or self.context["request"].user
        validated_data["creator"] = creator
        try:
            mushaf = RasmOlMushaf.objects.get(id=mushaf_id)
        except RasmOlMushaf.DoesNotExist:
            raise serializers.ValidationError({"mushaf_id": "Mushaf not found."})
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and not (
            getattr(user, "is_staff", False) or getattr(user, "is_superuser", False)
        ):
            if mushaf.creator_id != getattr(user, "id", None):
                raise serializers.ValidationError(
                    {"mushaf_id": "You do not have permission to add a surah to this mushaf."}
                )
            if mushaf.status in ("draft", "pending_review") and mushaf.creator_id != user.id:
                raise serializers.ValidationError(
                    {"mushaf_id": "You do not have permission to add a surah to this mushaf."}
                )
        with transaction.atomic():
            surah = super().create(validated_data)
            last_link = (
                RomSurahs.objects.filter(rasm_ol_mushaf=mushaf)
                .order_by("-order")
                .first()
            )
            RomSurahs.objects.create(
                creator=creator,
                rasm_ol_mushaf=mushaf,
                surah=surah,
                order=1 if last_link is None else last_link.order + 1,
            )
            if names:
                self._save_names(surah, names)
        return surah

    def update(self, instance, validated_data):
        names = validated_data.pop("names", None)
        validated_data.pop("mushaf_id", None)
        with transaction.atomic():
            surah = super().update(instance, validated_data)
            if names is not None:
                self._save_names(surah, names)
        return surah


class SurahInAyahSerializer(serializers.ModelSerializer):
    names = SurahNameWithIdSerializer(read_only=True, many=True)

    class Meta:
        model = Surah
        fields = ["id", "names"]
        read_only_fields = ["creator"]


class AyahCountedBreakerSerializer(serializers.Serializer):
    name = serializers.CharField()
    number = serializers.IntegerField()


class AyahWordBreakerSerializer(serializers.Serializer):
    name = serializers.CharField()


class AyahWordTextSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    text = serializers.CharField(allow_blank=True)
    breakers = AyahWordBreakerSerializer(many=True, required=False)


# `text` is a string when text_format=text and an array of words when text_format=word.
AYAH_TEXT_SCHEMA = {
    "oneOf": [
        {
            "type": "string",
            "description": "Joined ayah text. Returned when text_format is 'text' (the default).",
        },
        {
            "type": "array",
            "description": "Per-word text. Returned when text_format is 'word'.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "format": "uuid"},
                    "text": {"type": "string"},
                    "breakers": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"name": {"type": "string"}},
                            "required": ["name"],
                        },
                    },
                },
                "required": ["id", "text"],
            },
        },
    ]
}


class AyahSerializer(serializers.ModelSerializer):
    text = serializers.SerializerMethodField()
    breakers = serializers.SerializerMethodField()
    surah = serializers.SerializerMethodField()
    surah_number = serializers.SerializerMethodField()

    class Meta:
        model = Ayah
        fields = [
            "id",
            "number",
            "sajdah",
            "text",
            "breakers",
            "is_bismillah",
            "surah",
            "surah_number",
            "length",
        ]
        read_only_fields = ["creator"]

    def validate(self, attrs):
        if self.instance is None:
            return attrs
        number = attrs.get("number", self.instance.number)
        surah = attrs.get("surah", self.instance.surah)
        duplicates = Ayah.objects.filter(surah=surah, number=number).exclude(
            pk=self.instance.pk
        )
        if duplicates.exists():
            raise serializers.ValidationError(
                {"number": "An ayah with this number already exists in this surah."}
            )
        return attrs

    @extend_schema_field(SurahSerializer(allow_null=True))
    def get_surah(self, instance) -> ReturnDict | None:
        include_surah = self.context.get("include_surah")

        if include_surah == "every_ayah":
            return SurahSerializer(instance.surah).data
        elif instance.number == 1 and include_surah == "first_ayahs":
            return SurahSerializer(instance.surah).data

        return None

    @extend_schema_field(serializers.IntegerField())
    def get_surah_number(self, instance):
        return instance.surah.number

    def _word_texts_for_transmission(self, word):
        texts = list(word.word_texts.all())
        transmission_id = self.context.get("transmission_id")
        if transmission_id is None:
            return texts
        matched = [
            word_text
            for word_text in texts
            if word_text.transmission_id == transmission_id
        ]
        return matched or texts

    def _word_surface(self, word) -> str:
        texts = self._word_texts_for_transmission(word)
        if not texts:
            return ""
        return texts[0].text

    @extend_schema_field(AYAH_TEXT_SCHEMA)
    def get_text(self, instance):
        words = list(instance.words.all().order_by("id"))
        if not words:
            return [] if self.context.get("text_format") == "word" else ""

        if self.context.get("text_format") == "word":
            result = []
            for word in words:
                word_data = {"id": word.id, "text": self._word_surface(word)}
                breakers = [{"name": breaker.type} for breaker in word.breakers.all()]
                if breakers:
                    word_data["breakers"] = breakers
                result.append(word_data)
            return result

        return " ".join(self._word_surface(word) for word in words)

    @extend_schema_field(AyahCountedBreakerSerializer(many=True, allow_null=True))
    def get_breakers(self, instance):
        breakers = instance.breakers.all()
        if not breakers.exists():
            return None

        # Get all breakers up to current ayah across all surahs
        current_surah = instance.surah
        current_number = instance.number

        mushaf_ids = list(
            current_surah.rom_surahs_surah.values_list(
                "rasm_ol_mushaf_id", flat=True
            )
        )
        all_breakers = AyahBreaker.objects.filter(
            models.Q(ayah__surah__number__lt=current_surah.number)
            | models.Q(ayah__surah=current_surah, ayah__number__lte=current_number)
        )
        if mushaf_ids:
            all_breakers = all_breakers.filter(
                ayah__surah__rom_surahs_surah__rasm_ol_mushaf_id__in=mushaf_ids
            )
        all_breakers = all_breakers.order_by(
            "ayah__surah__number", "ayah__number"
        ).distinct()

        # Keep running count of breakers
        breaker_counts = {}
        ayah_breakers = {}

        for breaker in all_breakers:
            # Update count for this breaker type
            if breaker.type not in breaker_counts:
                breaker_counts[breaker.type] = 1
            else:
                breaker_counts[breaker.type] += 1

            # Store current counts for this ayah
            if breaker.ayah_id not in ayah_breakers:
                ayah_breakers[breaker.ayah_id] = []

            # Only add if type not already in this ayah's breakers
            if not any(
                b["name"] == breaker.type for b in ayah_breakers[breaker.ayah_id]
            ):
                ayah_breakers[breaker.ayah_id].append(
                    {"name": breaker.type, "number": breaker_counts[breaker.type]}
                )

        # Return breakers for current ayah
        return ayah_breakers.get(instance.id, None)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        # bismillah is not an ayah field today. If a caller added it, fold it
        # into the embedded surah for ayah 1 and do not also leave it on top.
        if (
            instance.number == 1
            and representation.get("bismillah") is not None
            and isinstance(representation.get("surah"), dict)
        ):
            representation["surah"]["bismillah"] = representation.pop("bismillah")
        # Only emit the flag when it is true. False and anonymous callers omit
        # the key so shared or cached ayah payloads stay unchanged.
        if getattr(instance, "is_bookmarked", False):
            request = self.context.get("request")
            user = getattr(request, "user", None)
            if getattr(user, "is_authenticated", False):
                representation["is_bookmarked"] = True
        else:
            representation.pop("is_bookmarked", None)
        return representation

    def create(self, validated_data):
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)


class WordTextSerializer(serializers.ModelSerializer):
    class Meta:
        model = WordText
        fields = ["id", "text"]
        read_only_fields = ["creator"]


class WordSerializer(serializers.ModelSerializer):
    # Public name stays ``texts``. The related manager on Word is ``word_texts``.
    texts = WordTextSerializer(source="word_texts", read_only=True, many=True)
    ayah = serializers.PrimaryKeyRelatedField(
        queryset=Ayah.objects.all(), required=False
    )
    ayah_id = serializers.UUIDField(write_only=True, required=False)

    class Meta:
        model = Word
        fields = ["id", "ayah", "ayah_id", "texts"]
        read_only_fields = ["creator"]

    def __init__(self, *args, **kwargs) -> None:
        # Nested under an ayah, the parent id is redundant. Callers pass
        # no_ayah_id=True (see AyahSerializerView.words). The instance stays
        # in *args so retrieve and update do not fall through to create().
        no_ayah_id = kwargs.pop("no_ayah_id", False)
        super().__init__(*args, **kwargs)
        if no_ayah_id:
            self.fields.pop("ayah", None)
            self.fields.pop("ayah_id", None)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        transmission_id = self.context.get("transmission_id")
        if transmission_id is None:
            return representation
        texts = list(instance.word_texts.all())
        matched = [
            word_text
            for word_text in texts
            if word_text.transmission_id == transmission_id
        ]
        chosen = matched or texts
        representation["texts"] = WordTextSerializer(
            chosen, many=True, context=self.context
        ).data
        return representation

    def validate(self, attrs):
        ayah = attrs.get("ayah")
        ayah_id = attrs.pop("ayah_id", None)
        if ayah is None and ayah_id is not None:
            try:
                attrs["ayah"] = Ayah.objects.get(pk=ayah_id)
            except Ayah.DoesNotExist:
                raise serializers.ValidationError({"ayah_id": "Ayah not found."})
        if self.instance is None and attrs.get("ayah") is None:
            raise serializers.ValidationError(
                {"ayah": "This field is required (or provide ayah_id)."}
            )
        destination = attrs.get("ayah")
        if (
            self.instance is not None
            and destination is not None
            and destination.pk != self.instance.ayah_id
        ):
            request = self.context.get("request")
            user = getattr(request, "user", None)
            from quran.visibility import can_assign_word_to_ayah

            if user is None or not can_assign_word_to_ayah(user, destination):
                raise serializers.ValidationError(
                    {"ayah": "You do not have permission to move this word to that ayah."}
                )
        return attrs


class AyahSerializerView(AyahSerializer):
    surah = SurahInAyahSerializer(read_only=True)
    rasm_ol_mushaf = serializers.SerializerMethodField()
    words = WordSerializer(many=True, read_only=True, no_ayah_id=True)

    class Meta(AyahSerializer.Meta):
        fields = AyahSerializer.Meta.fields + ["surah", "rasm_ol_mushaf", "words"]

    @extend_schema_field(MushafSerializer(allow_null=True))
    def get_rasm_ol_mushaf(self, instance) -> ReturnDict | None:
        mappings = RomSurahs.objects.filter(surah=instance.surah)
        mushaf_slug = self.context.get("rasm_ol_mushaf")
        if mushaf_slug:
            mappings = mappings.filter(rasm_ol_mushaf__slug=mushaf_slug)
        m = mappings.select_related("rasm_ol_mushaf").first()
        if m is None:
            return None

        return MushafSerializer(m.rasm_ol_mushaf).data


# Separate serializer for ayahs in surah
class AyahInSurahSerializer(AyahSerializer):
    class Meta(AyahSerializer.Meta):
        fields = ["id", "number", "sajdah", "is_bismillah", "text"]


class SurahDetailSerializer(SurahSerializer):
    ayahs = AyahInSurahSerializer(many=True, read_only=True)

    class Meta(SurahSerializer.Meta):
        fields = SurahSerializer.Meta.fields + ["ayahs"]


class AyahTranslationNestedSerializer(serializers.ModelSerializer):
    ayah_id = serializers.UUIDField(source="ayah.id", read_only=True)
    bismillah = serializers.SerializerMethodField()

    class Meta:
        model = AyahTranslation
        fields = ["ayah_id", "text", "bismillah"]
        read_only_fields = ["creator"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_bismillah(self, obj):
        # Only include bismillah for the first ayah in the surah (ayah number 1)
        if hasattr(obj, "ayah") and getattr(obj.ayah, "number", None) == 1:
            return obj.bismillah
        return None


class LangCodeField(serializers.ChoiceField):
    """A field for ISO 639-1 language codes using Django LANGUAGES."""

    def __init__(self, **kwargs) -> None:
        # Extract language codes from Django LANGUAGES
        language_codes = [code for code, name in LANGUAGES]
        super().__init__(choices=language_codes, **kwargs)


class TranslationCreateSerializer(serializers.ModelSerializer):
    rasm_ol_mushaf_id = serializers.PrimaryKeyRelatedField(
        source="rasm_ol_mushaf",
        queryset=RasmOlMushaf.objects.all(),
        write_only=True,
    )

    translator_id = serializers.PrimaryKeyRelatedField(
        source="translator", queryset=CustomUser.objects.all()
    )

    class Meta:
        model = Translation
        fields = [
            "id",
            "rasm_ol_mushaf_id",
            "translator_id",
            "language",
            "release_date",
            "source",
            "status",
        ]
        read_only_fields = ["creator", "id"]

    def validate(self, attrs):
        mushaf = attrs.get("rasm_ol_mushaf")
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if mushaf is not None and user is not None:
            from quran.visibility import can_attach_to_mushaf

            if not can_attach_to_mushaf(user, mushaf):
                raise serializers.ValidationError(
                    {
                        "rasm_ol_mushaf_id": (
                            "You cannot attach a translation to an unpublished mushaf you do not own."
                        )
                    }
                )
        return attrs

    def create(self, validated_data):
        mushaf = validated_data.pop("rasm_ol_mushaf")
        creator = validated_data.get("creator") or self.context["request"].user
        validated_data["creator"] = creator
        transmission = (
            Transmission.objects.filter(rasm_ol_mushaf=mushaf, is_primary=True).first()
            or Transmission.objects.filter(rasm_ol_mushaf=mushaf)
            .order_by("created_at")
            .first()
        )
        if transmission is None:
            from uuid import uuid4

            transmission = Transmission.objects.create(
                creator=creator,
                rasm_ol_mushaf=mushaf,
                slug=f"tr-{uuid4().hex[:12]}",
                name=mushaf.name,
            )
        validated_data["transmission"] = transmission
        return super().create(validated_data)


class TranslationUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Translation
        fields = [
            "id",
            "language",
            "release_date",
            "source",
            "status",
            "is_primary",
        ]
        read_only_fields = ["creator", "id"]


class TranslationSerializer(serializers.ModelSerializer):
    transmission_id = serializers.SerializerMethodField()
    translator_id = serializers.SerializerMethodField()
    language = LangCodeField()
    language_is_rtl = serializers.SerializerMethodField()

    class Meta:
        model = Translation
        fields = [
            "id",
            "transmission_id",
            "translator_id",
            "language",
            "language_is_rtl",
            "release_date",
            "source",
            "status",
            "is_primary",
        ]
        read_only_fields = ["creator"]

    def get_transmission_id(self, obj) -> str | None:
        return str(obj.transmission.id) if obj.transmission else None

    def get_translator_id(self, obj) -> str | None:
        return str(obj.translator.id) if obj.translator else None

    def get_language_is_rtl(self, obj) -> bool:
        code = (obj.language or "").strip().lower()
        base = code.split("-")[0]
        return code in RTL_LANGUAGE_CODES or base in RTL_LANGUAGE_CODES

    def create(self, validated_data):
        from quran.models import Mushaf
        from account.models import CustomUser

        mushaf_id = validated_data.pop("mushaf_id")
        translator_id = validated_data.pop("translator_id")
        mushaf = Mushaf.objects.get(id=mushaf_id)
        translator = CustomUser.objects.get(id=translator_id)
        validated_data["mushaf"] = mushaf
        validated_data["translator"] = translator
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        # rep["mushaf_id"] = str(instance.mushaf.id)
        rep["translator_id"] = str(instance.translator.id)
        return rep


class AyahTranslationUpsertSerializer(serializers.Serializer):
    """Body for creating or updating one ayah translation.

    The translation id and ayah id come from the URL. ``bismillah`` is the
    translated bismillah text, not a boolean.
    """

    text = serializers.CharField()
    bismillah = serializers.CharField(
        required=False, allow_null=True, allow_blank=True
    )


class AyahTranslationDetailSerializer(serializers.ModelSerializer):
    ayah_id = serializers.UUIDField(source="ayah.id", read_only=True)

    class Meta:
        model = AyahTranslation
        fields = ["id", "ayah_id", "text", "bismillah"]
        read_only_fields = ["id", "ayah_id"]


class AyahTranslationSerializer(serializers.ModelSerializer):
    translation_id = serializers.UUIDField(write_only=True)
    ayah_id = serializers.UUIDField(write_only=True)

    class Meta:
        model = AyahTranslation
        fields = ["id", "translation_id", "ayah_id", "text", "bismillah"]
        read_only_fields = ["creator"]

    def create(self, validated_data):
        from quran.models import Translation, Ayah

        translation_id = validated_data.pop("translation_id")
        ayah_id = validated_data.pop("ayah_id")
        translation = Translation.objects.get(id=translation_id)
        ayah = Ayah.objects.get(id=ayah_id)
        validated_data["translation"] = translation
        validated_data["ayah"] = ayah
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        rep["ayah_id"] = str(instance.ayah.id)
        return rep


class AyahBreakerSerializer(serializers.ModelSerializer):
    class Meta:
        model = AyahBreaker
        fields = ["id", "type"]
        read_only_fields = ["creator"]

    def create(self, validated_data):
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)


class WordBreakerSerializer(serializers.ModelSerializer):
    class Meta:
        model = WordBreaker
        fields = ["id", "name"]
        read_only_fields = ["creator"]

    def create(self, validated_data):
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)


class AyahAddSerializer(serializers.Serializer):
    surah_id = serializers.UUIDField()
    text = serializers.CharField()
    is_bismillah = serializers.BooleanField(default=False)
    sajdah = serializers.CharField(required=False, allow_null=True)

    def to_representation(self, instance):
        return {
            "id": str(instance.id),
            "number": instance.number,
            "surah_id": str(instance.surah.id),
            "is_bismillah": instance.is_bismillah,
            "sajdah": instance.sajdah,
            "length": instance.length,
        }

    def create(self, validated_data):
        # Get the text and remove it from validated_data
        text = validated_data.pop("text")
        surah_id = validated_data.pop("surah_id")

        # Get the surah by id
        surah = Surah.objects.get(id=surah_id)

        # Get the latest ayah number in this surah and increment it
        latest_ayah = Ayah.objects.filter(surah=surah).order_by("-number").first()
        next_number = 1 if latest_ayah is None else latest_ayah.number + 1

        # Create the ayah
        ayah_data = {
            "surah": surah,
            "creator": self.context["request"].user,
            "number": next_number,
            "is_bismillah": validated_data.get("is_bismillah", False),
            "sajdah": validated_data.get("sajdah", None),
        }
        ayah = Ayah.objects.create(**ayah_data)

        # Create words from the text. Word text lives on WordText, which is
        # scoped to a transmission of this surah's mushaf when one exists.
        if text:
            creator = self.context["request"].user
            transmission = (
                Transmission.objects.filter(
                    rasm_ol_mushaf__rom_surahs_rasm_ol_mushaf__surah=surah
                )
                .distinct()
                .first()
            )
            for word_text in text.split(" "):
                if not word_text:
                    continue
                word = Word.objects.create(ayah=ayah, creator=creator)
                if transmission is not None:
                    WordText.objects.create(
                        creator=creator,
                        word=word,
                        transmission=transmission,
                        text=word_text,
                    )

        # Calculate and update the length after creating words
        ayah.length = ayah.calculate_length()
        ayah.save(update_fields=["length"])

        return ayah


class RecitationSerializer(serializers.ModelSerializer):
    transmission = serializers.UUIDField(write_only=True)
    reciter_account = serializers.UUIDField(write_only=True)
    track_count = serializers.SerializerMethodField(read_only=True)
    total_duration = serializers.SerializerMethodField(read_only=True)
    reciter_account_id = serializers.SerializerMethodField(read_only=True)
    mushaf_id = serializers.SerializerMethodField(read_only=True)
    recitation_surahs = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model = Recitation
        fields = [
            "id",
            "transmission",
            "status",
            "reciter_account",
            "recitation_date",
            "recitation_location",
            "track_count",
            "total_duration",
            "recitation_type",
            "is_primary",
            "created_at",
            "updated_at",
            "reciter_account_id",
            "mushaf_id",
            "recitation_surahs",
        ]
        read_only_fields = ["creator"]

    def get_track_count(self, obj) -> int:
        return len(list(obj.recitation_surahs.all()))

    def get_transmission(self, obj) -> str | None:
        return str(obj.transmission.id) if obj.transmission else None

    def get_reciter_account(self, obj) -> str | None:
        return str(obj.reciter_account.id) if obj.reciter_account else None

    @extend_schema_field(serializers.DurationField())
    def get_total_duration(self, obj):
        return sum(
            (track.duration for track in obj.recitation_surahs.all()), timedelta()
        )

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_reciter_account_id(self, obj):
        reciter = getattr(obj, "reciter_account", None)
        return reciter.id if reciter else None

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_mushaf_id(self, obj):
        transmission = getattr(obj, "transmission", None)
        if transmission is None:
            return None
        return transmission.rasm_ol_mushaf_id

    def get_recitation_surahs(self, obj):
        recitation_surahs = obj.recitation_surahs.all()
        request = self.context.get("request")
        view = self.context.get("view")
        if request and view and getattr(view, "action", None) == "retrieve":
            surah_id = request.query_params.get("surah_id")
            if surah_id:
                recitation_surahs = recitation_surahs.filter(surah__id=surah_id)
        return RecitationSurahSerializer(
            recitation_surahs, many=True, context=self.context
        ).data

    def _resolve_relations(self, validated_data):
        from account.models import CustomUser

        transmission_id = validated_data.get("transmission")
        if transmission_id is not None and not isinstance(transmission_id, Transmission):
            try:
                validated_data["transmission"] = Transmission.objects.get(
                    id=transmission_id
                )
            except Transmission.DoesNotExist:
                raise serializers.ValidationError(
                    {"transmission": "Transmission not found."}
                )
        reciter_account_id = validated_data.get("reciter_account")
        if reciter_account_id is not None and not isinstance(
            reciter_account_id, CustomUser
        ):
            try:
                validated_data["reciter_account"] = CustomUser.objects.get(
                    id=reciter_account_id
                )
            except CustomUser.DoesNotExist:
                raise serializers.ValidationError(
                    {"reciter_account": "User not found"}
                )
        return validated_data

    def validate(self, attrs):
        transmission = attrs.get("transmission")
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if transmission is not None and user is not None and self.instance is None:
            if not isinstance(transmission, Transmission):
                transmission = Transmission.objects.filter(id=transmission).select_related(
                    "rasm_ol_mushaf"
                ).first()
            if transmission is not None:
                from quran.visibility import can_attach_to_transmission

                if not can_attach_to_transmission(user, transmission):
                    raise serializers.ValidationError(
                        {
                            "transmission": (
                                "You cannot attach a recitation to an unpublished mushaf or transmission you do not own."
                            )
                        }
                    )
        return attrs

    def create(self, validated_data):
        validated_data = self._resolve_relations(validated_data)
        # Initial RecitationSurah association is created via dedicated endpoints (e.g., upload).
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data = self._resolve_relations(validated_data)
        return super().update(instance, validated_data)


class TranslatorDetailSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class ReciterDetailSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class TranslationListSerializer(serializers.ModelSerializer):
    transmission_id = serializers.SerializerMethodField()
    translator = serializers.SerializerMethodField()
    language_is_rtl = serializers.SerializerMethodField()

    class Meta:
        model = Translation
        fields = [
            "id",
            "transmission_id",
            "translator",
            "language",
            "language_is_rtl",
            "release_date",
            "source",
            "status",
            "is_primary",
        ]
        read_only_fields = ["creator"]

    def get_transmission_id(self, obj) -> str | None:
        return str(obj.transmission.id) if obj.transmission else None

    @extend_schema_field(TranslatorDetailSerializer(allow_null=True))
    def get_translator(self, obj):
        if not obj.translator:
            return None
        name_parts = []
        if obj.translator.display_name:
            name_parts.append(obj.translator.display_name)
        name = " ".join(name_parts) if name_parts else obj.translator.username
        return {"id": str(obj.translator.id), "name": name}

    def get_language_is_rtl(self, obj) -> bool:
        code = (obj.language or "").strip().lower()
        base = code.split("-")[0]
        return code in RTL_LANGUAGE_CODES or base in RTL_LANGUAGE_CODES


class WordTimestampSerializer(serializers.Serializer):
    start = serializers.CharField()
    end = serializers.CharField(allow_null=True)
    word_id = serializers.UUIDField(allow_null=True)


class RecitationSurahSerializer(serializers.ModelSerializer):
    file_url = serializers.SerializerMethodField()
    surah_id = serializers.SerializerMethodField()

    class Meta:
        model = RecitationSurah
        fields = ["id", "surah_id", "file_url", "duration"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_file_url(self, obj):
        if obj.file and hasattr(obj.file, "get_absolute_url"):
            return obj.file.get_absolute_url()
        return None

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_surah_id(self, obj) -> str | None:
        return str(obj.surah.id) if obj.surah else None


# Declared after RecitationSurahSerializer exists.
RecitationSerializer.get_recitation_surahs = extend_schema_field(
    RecitationSurahSerializer(many=True)
)(RecitationSerializer.get_recitation_surahs)


class TrackDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for a RecitationSurah (track), including timestamps."""

    file_url = serializers.SerializerMethodField()
    surah_id = serializers.SerializerMethodField()
    words_timestamps = serializers.SerializerMethodField()
    ayahs_timestamps = serializers.SerializerMethodField()

    class Meta:
        model = RecitationSurah
        fields = [
            "id",
            "surah_id",
            "file_url",
            "words_timestamps",
            "ayahs_timestamps",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "surah_id",
            "file_url",
            "words_timestamps",
            "ayahs_timestamps",
            "created_at",
            "updated_at",
        ]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_file_url(self, obj):
        if obj.file and hasattr(obj.file, "get_absolute_url"):
            return obj.file.get_absolute_url()
        return None

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_surah_id(self, obj) -> str | None:
        return str(obj.surah.id) if obj.surah else None

    @extend_schema_field(WordTimestampSerializer(many=True))
    def get_words_timestamps(self, obj):
        """Return word-level timestamps for this track."""
        from quran.models import RecitationSurahTimestamp

        result = []
        qs = (
            RecitationSurahTimestamp.objects.filter(recitation_surah=obj)
            .select_related("word")
            .order_by("start_time")
        )
        for timestamp in qs:
            start_time = timestamp.start_time.strftime("%H:%M:%S.%f")[:-3]
            end_time = (
                timestamp.end_time.strftime("%H:%M:%S.%f")[:-3]
                if timestamp.end_time
                else None
            )
            result.append(
                {
                    "start": start_time,
                    "end": end_time,
                    "word_id": str(timestamp.word.id) if timestamp.word else None,
                }
            )
        return result

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_ayahs_timestamps(self, obj):
        """Return ayah start times for this track."""
        from quran.models import RecitationSurahTimestamp, Ayah

        timestamps = list(
            RecitationSurahTimestamp.objects.filter(recitation_surah=obj).order_by(
                "start_time"
            )
        )
        if not timestamps:
            return []

        ayahs = Ayah.objects.filter(surah=obj.surah).prefetch_related("words")
        ayahs_first_words_as_id = set()
        for ayah in ayahs:
            first_word = ayah.words.values("id").first()
            if first_word:
                ayahs_first_words_as_id.add(first_word["id"])

        ayah_start_times = []
        for timestamp in timestamps[1:]:  # Skip first timestamp
            start_time = timestamp.start_time.strftime("%H:%M:%S.%f")[:-3]
            if timestamp.word_id in ayahs_first_words_as_id:
                ayah_start_times.append(start_time)
        return ayah_start_times


# Recitation list serializer (no recitation_surahs)
class RecitationListSerializer(serializers.ModelSerializer):
    reciter = serializers.SerializerMethodField()
    mushaf_id = serializers.SerializerMethodField()
    track_count = serializers.SerializerMethodField()

    class Meta:
        model = Recitation
        fields = [
            "id",
            "status",
            "recitation_date",
            "recitation_location",
            "recitation_type",
            "track_count",
            "created_at",
            "updated_at",
            "reciter",
            "mushaf_id",
        ]

    def get_track_count(self, obj) -> int:
        return len(list(obj.recitation_surahs.all()))

    @extend_schema_field(serializers.UUIDField(allow_null=True))
    def get_mushaf_id(self, obj):
        transmission = getattr(obj, "transmission", None)
        if transmission is None:
            return None
        return transmission.rasm_ol_mushaf_id

    @extend_schema_field(ReciterDetailSerializer(allow_null=True))
    def get_reciter(self, obj):
        if not obj.reciter_account:
            return None
        name_parts = []
        if obj.reciter_account.display_name:
            name_parts.append(obj.reciter_account.display_name)
        name = " ".join(name_parts) if name_parts else obj.reciter_account.username
        return {"id": str(obj.reciter_account.id), "name": name}


class TakhtitSerializer(serializers.ModelSerializer):
    # mushaf_id = serializers.UUIDField(write_only=True, required=True)
    # account_id = serializers.UUIDField(write_only=True, required=True)

    class Meta:
        model = Takhtit
        fields = [
            "id",
            "creator",
            "rasm_ol_mushaf",
            "account",
            "created_at",
        ]
        read_only_fields = ["id", "creator", "created_at", "updated_at"]

    def create(self, validated_data):
        # Remove the id fields before creating the model instance
        # validated_data.pop("mushaf_id", None)
        # validated_data.pop("account_id", None)
        return super().create(validated_data)


class AyahBreakersResponseSerializer(serializers.Serializer):
    """Serializer for the ayahs_breakers endpoint response"""

    id = serializers.UUIDField(help_text="id of the ayah")
    surah_id = serializers.UUIDField(help_text="id of the surah")
    surah_number = serializers.IntegerField(help_text="Surah number")
    ayah_number = serializers.IntegerField(help_text="Ayah number")
    length = serializers.IntegerField(help_text="Ayah text length")
    juz = serializers.IntegerField(
        allow_null=True, help_text="Juz number (null if not a juz breaker)"
    )
    hizb = serializers.IntegerField(
        allow_null=True, help_text="Hizb number (null if not a hizb breaker)"
    )
    page = serializers.IntegerField(
        allow_null=True, help_text="Page number (null if not a page breaker)"
    )
    rub = serializers.IntegerField(
        allow_null=True, help_text="Rub number (null if not a rub breaker)"
    )
    manzil = serializers.IntegerField(
        allow_null=True, help_text="Manzil number (null if not a manzil breaker)"
    )


class WordBreakersResponseSerializer(serializers.Serializer):
    """Serializer for the words_breakers endpoint response"""

    word_id = serializers.UUIDField(help_text="id of the word")
    line = serializers.IntegerField(help_text="Line number counter")


class WordBreakerDetailResponseSerializer(serializers.Serializer):
    """Serializer for individual word breaker responses"""

    word_id = serializers.UUIDField(help_text="id of the word")
    type = serializers.CharField(help_text="Breaker type (always 'line')")


class ProvenanceAccountSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    display_name = serializers.CharField(allow_null=True, allow_blank=True)


class ProvenanceSerializer(serializers.ModelSerializer):
    recipient = serializers.SerializerMethodField()
    account = serializers.SerializerMethodField()

    class Meta:
        model = Provenance
        fields = ["id", "role", "recipient", "account"]
        read_only_fields = ["creator"]

    def get_recipient(self, obj) -> ReturnDict | None:
        if obj.child_provenance:
            return ProvenanceChildSerializer(obj.child_provenance).data
        return None

    @extend_schema_field(ProvenanceAccountSerializer(allow_null=True))
    def get_account(self, obj):
        if not obj.account:
            return None
        return {
            "id": obj.account.id,
            "display_name": obj.account.display_name,
        }

    def create(self, validated_data):
        validated_data["creator"] = self.context["request"].user
        return super().create(validated_data)


class ProvenanceAddSerializer(serializers.Serializer):
    account_id = serializers.UUIDField()
    role = serializers.CharField(max_length=255)
    recipient = RecursiveField(required=False, allow_null=True)

    def _recipient_representation(self, instance):
        child = instance.child_provenance
        if child is None:
            return None
        return {
            "role": child.role,
            "recipient": self._recipient_representation(child),
        }

    def to_representation(self, instance):
        return {
            "id": str(instance.id),
            "role": instance.role,
            "recipient": self._recipient_representation(instance),
        }

    def _account_or_400(self, account_id):
        try:
            return CustomUser.objects.get(id=account_id)
        except CustomUser.DoesNotExist:
            raise serializers.ValidationError({"account_id": "Account not found."})

    def create(self, validated_data):
        recip = validated_data.get("recipient", None)
        account = self._account_or_400(validated_data["account_id"])
        proven = Provenance.objects.create(
            creator=self.context["request"].user,
            account=account,
            role=validated_data["role"],
        )
        root = proven

        if recip:
            next = recip
            while next != None:
                n_account = self._account_or_400(next["account_id"])
                c_proven = Provenance.objects.create(
                    creator=self.context["request"].user,
                    account=n_account,
                    role=next["role"],
                )
                proven.child_provenance = c_proven
                proven.save()
                proven = c_proven
                next = next["recipient"]
        return root


class ProvenanceChildSerializer(ProvenanceSerializer):
    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation.pop("id")
        return representation


class BookmarkCreateSerializer(serializers.Serializer):
    ayah = serializers.UUIDField()

    def validate_ayah(self, value):
        from quran.bookmarks import visible_ayahs_for

        request = self.context.get("request")
        user = getattr(request, "user", None)
        ayah = visible_ayahs_for(user).filter(pk=value).first()
        if ayah is None:
            raise serializers.ValidationError("Ayah not found.")
        return ayah


class BookmarkSerializer(serializers.ModelSerializer):
    ayah = serializers.SerializerMethodField()

    class Meta:
        model = Bookmark
        fields = ["id", "created_at", "ayah"]
        read_only_fields = ["id", "created_at", "ayah"]

    def get_ayah(self, instance):
        context = {
            **self.context,
            "include_surah": "every_ayah",
            "text_format": self.context.get("text_format", "text"),
        }
        data = AyahSerializer(instance.ayah, context=context).data
        data.pop("is_bookmarked", None)
        return data
