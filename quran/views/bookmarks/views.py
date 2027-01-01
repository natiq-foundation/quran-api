import uuid

from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from rest_framework import mixins, permissions, serializers, status, viewsets
from rest_framework.response import Response

from core.pagination import CustomLimitOffsetPagination
from quran.models import Ayah, Bookmark
from quran.serializers import BookmarkCreateSerializer, BookmarkSerializer
from quran.transmission_query import transmission_id_from_request
from quran.visibility import restrict_to_visible_mushafs


def _uuid_query_param(request, name):
    value = request.query_params.get(name)
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise serializers.ValidationError({name: "A valid UUID is required."})


class BookmarkViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Bookmark.objects.all()
    serializer_class = BookmarkSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = CustomLimitOffsetPagination
    lookup_field = "id"
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_serializer_class(self):
        if self.action == "create":
            return BookmarkCreateSerializer
        return BookmarkSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["include_surah"] = "every_ayah"
        context["text_format"] = "text"
        context["transmission_id"] = transmission_id_from_request(self.request)
        return context

    def get_queryset(self):
        sajdah_ayahs = Prefetch(
            "ayah__surah__ayahs",
            queryset=Ayah.objects.filter(sajdah__in=["vajib", "mustahab"])
            .only("id", "number", "sajdah", "surah_id")
            .order_by("number"),
            to_attr="sajdah_ayahs",
        )
        queryset = (
            Bookmark.objects.select_related("ayah", "ayah__surah")
            .prefetch_related(
                "ayah__words__word_texts",
                "ayah__words__breakers",
                "ayah__breakers",
                "ayah__surah__names",
                "ayah__surah__rom_surahs_surah",
                sajdah_ayahs,
            )
            .order_by("-created_at")
        )
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()

        user = self.request.user
        if not getattr(user, "is_authenticated", False):
            return queryset.none()

        queryset = restrict_to_visible_mushafs(
            queryset.filter(user=user),
            user,
            surah_lookup="ayah__surah",
        )

        if self.action == "list":
            surah_id = _uuid_query_param(self.request, "surah")
            if surah_id is not None:
                queryset = queryset.filter(ayah__surah_id=surah_id)

            ayah_id = _uuid_query_param(self.request, "ayah")
            if ayah_id is not None:
                queryset = queryset.filter(ayah_id=ayah_id)

        return queryset

    def create(self, request, *args, **kwargs) -> Response:
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ayah = serializer.validated_data["ayah"]
        user = request.user
        created = False
        try:
            with transaction.atomic():
                bookmark, created = Bookmark.objects.get_or_create(
                    user=user, ayah=ayah
                )
        except IntegrityError:
            bookmark = Bookmark.objects.get(user=user, ayah=ayah)
            created = False

        bookmark = self.get_queryset().get(pk=bookmark.pk)
        output = BookmarkSerializer(
            bookmark, context=self.get_serializer_context()
        )
        return Response(
            output.data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
