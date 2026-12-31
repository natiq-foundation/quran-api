from quran.serializers import SurahSerializer
from quran.serializers import SurahDetailSerializer
from rest_framework import permissions, viewsets, filters, serializers
from rest_framework.response import Response
from django.core.exceptions import ValidationError as DjangoValidationError
from django_filters.rest_framework import DjangoFilterBackend
from django.db.models import Prefetch
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
    OpenApiTypes,
    OpenApiParameter,
)
from rest_framework.decorators import action
from core import permissions as core_permissions
from core.pagination import CustomLimitOffsetPagination
from quran.models import Ayah, RasmOlMushaf, Surah, SurahName
from quran.visibility import restrict_to_visible_mushafs
from quran.transmission_query import transmission_id_from_request
from quran.bookmarks import annotate_caller_bookmarks
from quran.serializers import (
    SurahSerializer,
    SurahDetailSerializer,
    SurahNameSerializer,
    SurahNameWithIdSerializer,
)


@extend_schema_view(
    list=extend_schema(
        summary="List all Surahs (Quran chapters)",
        parameters=[
            OpenApiParameter(
                name="rasm_ol_mushaf",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=True,
                description="Slug of the Rasm Ol Mushaf to filter Surahs by. Common value: 'hafs'. Any string is accepted. (e.g. 'hafs', 'warsh', etc.)",
            ),
            OpenApiParameter(
                name="search",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Search Surahs by any of their names (name, pronunciation, translation, or transliteration), number, period, or search terms.",
            ),
        ],
        tags=["general", "surahs"],
    ),
    retrieve=extend_schema(
        summary="Retrieve a specific Surah by id", tags=["general", "surahs"]
    ),
    create=extend_schema(summary="Create a new Surah record"),
    update=extend_schema(summary="Update an existing Surah record"),
    partial_update=extend_schema(summary="Partially update a Surah record"),
    destroy=extend_schema(summary="Delete a Surah record"),
)
class SurahViewSet(viewsets.ModelViewSet):
    queryset = Surah.objects.all().order_by("number")
    permission_classes = [
        core_permissions.IsCreatorOrReadOnly,
        core_permissions.IsCreatorOfParentOrReadOnly,
        permissions.DjangoModelPermissionsOrAnonReadOnly,
    ]
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        filters.OrderingFilter,
    ]
    search_fields = [
        "names__name",
        "names__pronunciation",
        "names__translation",
        "names__transliteration",
        "search_terms",
        "period",
        "number",
    ]
    ordering_fields = ["created_at"]
    pagination_class = CustomLimitOffsetPagination
    lookup_field = "id"

    @property
    def allow_missing_parent(self):
        # Missing or unknown mushaf_id on create is a serializer 400.
        return getattr(self, "action", None) == "create"

    def get_parent_for_permission(self, request):
        # Name writes are nested under a surah. The parent for those POSTs is
        # the surah in the URL, not a mushaf id in the body.
        if getattr(self, "action", None) in {"names", "edit_name"}:
            surah_id = self.kwargs.get(self.lookup_field) or self.kwargs.get("id")
            if surah_id:
                return Surah.objects.filter(id=surah_id).first()
            return None
        mushaf_id = request.data.get("mushaf_id", None)
        if mushaf_id:
            return RasmOlMushaf.objects.filter(id=mushaf_id).first()
        return None

    def get_serializer_class(
        self,
    ) -> type[SurahDetailSerializer] | type[SurahSerializer]:
        if self.action == "retrieve":
            return SurahDetailSerializer
        return SurahSerializer

    def get_queryset(self):
        surah_fields = [
            "id",
            "number",
            "period",
            "search_terms",
            "creator",
        ]
        mushaf_slug = self.request.query_params.get("rasm_ol_mushaf")
        queryset = Surah.objects.all()
        sajdah_ayahs = Prefetch(
            "ayahs",
            queryset=Ayah.objects.filter(sajdah__in=["vajib", "mustahab"])
            .only("id", "number", "sajdah", "surah_id")
            .order_by("number"),
            to_attr="sajdah_ayahs",
        )
        if self.action == "retrieve":
            ayahs = annotate_caller_bookmarks(
                Ayah.objects.all()
                .order_by("number")
                .prefetch_related("words__word_texts", "words__breakers"),
                self.request.user,
            )
            queryset = queryset.prefetch_related(
                "rom_surahs_surah",
                Prefetch("ayahs", queryset=ayahs),
                "names",
                sajdah_ayahs,
            ).only(*surah_fields)
        else:
            queryset = queryset.prefetch_related(
                "rom_surahs_surah", "names", sajdah_ayahs
            ).only(*surah_fields)
        mushaf_slug = self.request.query_params.get("rasm_ol_mushaf")
        if self.action == "list" and not mushaf_slug:
            raise serializers.ValidationError(
                {"rasm_ol_mushaf": "This query parameter is required."}
            )
        queryset = restrict_to_visible_mushafs(
            queryset,
            self.request.user,
            surah_lookup="pk",
            mushaf_slug=mushaf_slug,
        )
        return queryset.order_by("number").distinct()

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["transmission_id"] = transmission_id_from_request(self.request)
        return context

    def perform_create(self, serializer) -> None:
        last_surah = Surah.objects.order_by("-number").first()
        next_number = 1 if last_surah is None else last_surah.number + 1
        serializer.save(creator=self.request.user, number=next_number)

    @extend_schema(
        methods=["GET"],
        summary="List names for this Surah",
        request=None,
        responses={200: SurahNameWithIdSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        summary="Create a name for this Surah",
        request=SurahNameSerializer,
        responses={
            200: {
                "type": "object",
                "properties": {"status": {"type": "string", "example": "created"}},
            }
        },
    )
    @action(detail=True, methods=["post", "get"], url_path="names")
    def names(self, request, *args, **kwargs) -> Response:
        surah: Surah = self.get_object()
        new_surah_name = request.data

        if request.method.lower() == "get":
            serializer = SurahNameWithIdSerializer(surah.names.all(), many=True)
            return Response(serializer.data)

        serializer = SurahNameSerializer(data=self._name_payload(new_surah_name))
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data.get("name")
        pron = serializer.validated_data.get("pronunciation")
        translit = serializer.validated_data.get("transliteration")
        translation = serializer.validated_data.get("translation")

        SurahName.objects.update_or_create(
            name=name,
            pronunciation=pron,
            transliteration=translit,
            translation=translation,
            surah=surah,
        )

        return Response({"status": "created"})

    @extend_schema(
        methods=["POST"],
        operation_id="surahs_names_create_2",
        summary="Update a name for this Surah",
        request=SurahNameSerializer,
        parameters=[
            OpenApiParameter(
                name="name_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the surah name.",
            )
        ],
        responses={
            200: {
                "type": "object",
                "properties": {"status": {"type": "string", "example": "updated"}},
            }
        },
    )
    @extend_schema(
        methods=["DELETE"],
        summary="Delete a name for this Surah",
        request=None,
        parameters=[
            OpenApiParameter(
                name="name_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the surah name.",
            )
        ],
        responses={
            200: {
                "type": "object",
                "properties": {"status": {"type": "string", "example": "Removed"}},
            }
        },
    )
    @action(
        detail=True, methods=["post", "delete"], url_path="names/(?P<name_id>[^/.]+)"
    )
    def edit_name(self, request, *args, **kwargs) -> Response:
        surah: Surah = self.get_object()
        name_id = kwargs.get("name_id")
        new_surah_name = request.data

        surah_name = self._surah_name_or_none(surah, name_id)
        if surah_name is None:
            return Response(
                {"detail": "Surah name not found."},
                status=404,
            )

        if request.method.lower() == "delete":
            surah_name.delete()
            return Response({"status": "Removed"})

        serializer = SurahNameSerializer(data=self._name_payload(new_surah_name))
        serializer.is_valid(raise_exception=True)
        surah_name.name = serializer.validated_data.get("name")
        surah_name.pronunciation = serializer.validated_data.get("pronunciation")
        surah_name.transliteration = serializer.validated_data.get("transliteration")
        surah_name.translation = serializer.validated_data.get("translation")
        surah_name.save()

        return Response({"status": "updated"})

    def _name_payload(self, data):
        # QueryDict | dict keeps each value as a list, which CharField rejects.
        if hasattr(data, "dict"):
            return data.dict()
        return dict(data)

    def _surah_name_or_none(self, surah, name_id):
        try:
            return SurahName.objects.filter(id=name_id, surah=surah).first()
        except (DjangoValidationError, ValueError, TypeError):
            return None
