from quran.serializers import AyahSerializerView
from quran.serializers import AyahSerializer
from quran.serializers import AyahAddSerializer
from rest_framework import permissions, viewsets, status, filters, serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
    OpenApiParameter,
    OpenApiTypes,
)
from core import permissions as core_permissions
from core.pagination import CustomLimitOffsetPagination
from quran.models import Surah, Ayah
from quran.visibility import restrict_to_visible_mushafs, visible_mushafs
from quran.transmission_query import transmission_id_from_request
from quran.bookmarks import annotate_caller_bookmarks
from quran.serializers import AyahSerializer, AyahSerializerView, AyahAddSerializer
from django.db.models import Max, Min
import random


@extend_schema_view(
    list=extend_schema(
        summary="List all Ayahs (Quran verses)",
        parameters=[
            OpenApiParameter("surah_id", OpenApiTypes.UUID, OpenApiParameter.QUERY),
            OpenApiParameter(
                name="surah_number",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter ayahs by the parent surah number.",
            ),
            OpenApiParameter(
                name="include_surah",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=["first_ayahs", "every_ayah"],
                description=(
                    "When to embed the parent surah. 'first_ayahs' (default) includes "
                    "it only on ayah number 1. 'every_ayah' includes it on every ayah."
                ),
            ),
            OpenApiParameter(
                name="text_format",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=["text", "word"],
                description=(
                    "Shape of the text field. 'text' (default) is a single string. "
                    "'word' is an array of {id, text, breakers?}."
                ),
            ),
            OpenApiParameter(
                name="text",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Search ayahs by their text. Matches any word in the ayah (case-insensitive).",
            ),
        ],
    ),
    retrieve=extend_schema(
        summary="Retrieve a specific Ayah by id",
        parameters=[
            OpenApiParameter(
                name="rasm_ol_mushaf",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Slug of the Rasm Ol Mushaf to return on the ayah. If omitted, the associated rasm ol mushaf is left unchanged. (e.g. 'hafs', 'warsh', etc.)",
            ),
            OpenApiParameter(
                name="text_format",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=["text", "word"],
                description=(
                    "Shape of the text field. 'text' (default) is a single string. "
                    "'word' is an array of {id, text, breakers?}."
                ),
            ),
        ],
    ),
    create=extend_schema(summary="Create a new Ayah record"),
    update=extend_schema(summary="Update an existing Ayah record"),
    partial_update=extend_schema(summary="Partially update an Ayah record"),
    destroy=extend_schema(summary="Delete an Ayah record"),
)
class AyahViewSet(viewsets.ModelViewSet):
    queryset = Ayah.objects.all().order_by("surah__number", "number")
    serializer_class = AyahSerializer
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
    filterset_fields = ["number"]
    search_fields = ["number", "words__word_texts__text"]
    ordering_fields = ["created_at"]
    pagination_class = CustomLimitOffsetPagination
    lookup_field = "id"

    def get_parent_for_permission(self, request):
        surah_id = request.data.get("surah_id", None)
        if surah_id:
            return Surah.objects.filter(id=surah_id).first()
        return None

    def get_queryset(self):
        ayah_fields = [
            "id",
            "surah",
            "number",
            "sajdah",
            "is_bismillah",
            "creator",
            "length",
        ]
        queryset = super().get_queryset()
        if self.action == "retrieve":
            queryset = (
                queryset.select_related("surah")
                .prefetch_related("words__word_texts", "words__breakers")
                .only(*ayah_fields)
            )
        else:
            queryset = (
                queryset.select_related("surah")
                .prefetch_related("words__word_texts", "words__breakers")
                .only(*ayah_fields)
            )

        surah_id = self.request.query_params.get("surah_id", None)
        if surah_id is not None:
            queryset = queryset.filter(surah__id=surah_id)

        surah_number = self.request.query_params.get("surah_number", None)
        if surah_number is not None:
            try:
                surah_number = int(surah_number)
            except (TypeError, ValueError):
                raise serializers.ValidationError(
                    {"surah_number": "A valid integer is required."}
                )
            queryset = queryset.filter(surah__number=surah_number)

        text = self.request.query_params.get("text")
        if text:
            queryset = queryset.filter(
                words__word_texts__text__icontains=text
            ).distinct()

        queryset = restrict_to_visible_mushafs(
            queryset, self.request.user, surah_lookup="surah"
        )
        return annotate_caller_bookmarks(queryset, self.request.user)

    @extend_schema(
        summary="Get random Ayah(s)",
        parameters=[
            OpenApiParameter(
                name="count",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Number of random ayahs to return. Defaults to 1.",
            ),
            OpenApiParameter(
                name="rasm_ol_mushaf",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Slug of the Rasm Ol Mushaf to pick ayahs from and return. If omitted, any ayah is eligible and the associated rasm ol mushaf is left unchanged. (e.g. 'hafs', 'warsh', etc.)",
            ),
            OpenApiParameter(
                name="text_format",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=["text", "word"],
                description=(
                    "Shape of the text field. 'text' (default) is a single string. "
                    "'word' is an array of {id, text, breakers?}."
                ),
            ),
        ],
        responses={200: AyahSerializerView(many=True)},
    )
    @action(detail=False, methods=["get"], url_path="random")
    def random(self, request, *args, **kwargs) -> Response:
        ayahs = Ayah.objects.all()
        mushaf_slug = request.query_params.get("rasm_ol_mushaf")
        if mushaf_slug:
            ayahs = ayahs.filter(
                surah__rom_surahs_surah__rasm_ol_mushaf__in=visible_mushafs(
                    request.user
                ).filter(slug=mushaf_slug)
            ).distinct()
        else:
            ayahs = restrict_to_visible_mushafs(
                ayahs, request.user, surah_lookup="surah"
            )
        ayahs = ayahs.order_by("id")
        ayah_ids = list(ayahs.values_list("id", flat=True))
        total = len(ayah_ids)
        if total == 0:
            return Response(
                {"detail": "No Ayah available."}, status=status.HTTP_404_NOT_FOUND
            )

        count_param = request.query_params.get("count")
        if count_param is None:
            count = 1
        else:
            try:
                count = int(count_param)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "count must be a positive integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if count < 1:
                return Response(
                    {"detail": "count must be a positive integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        count = min(count, total)
        selected_ids = random.sample(ayah_ids, count)
        ayahs_by_id = {
            ayah.id: ayah
            for ayah in annotate_caller_bookmarks(
                Ayah.objects.filter(id__in=selected_ids)
                .select_related("surah")
                .prefetch_related("words__word_texts", "words__breakers"),
                request.user,
            )
        }
        random_ayahs = [ayahs_by_id[ayah_id] for ayah_id in selected_ids]

        ayah_serializer = AyahSerializerView(
            random_ayahs, many=True, context=self.get_serializer_context()
        )
        return Response(ayah_serializer.data)

    def get_serializer_context(self):
        context = super().get_serializer_context()

        text_format = self.request.query_params.get("text_format", "text")
        include_surah = self.request.query_params.get("include_surah", "first_ayahs")
        rasm_ol_mushaf = self.request.query_params.get("rasm_ol_mushaf")

        if text_format not in ["text", "word"]:
            text_format = "text"
        context["text_format"] = text_format

        context["include_surah"] = include_surah
        if rasm_ol_mushaf:
            context["rasm_ol_mushaf"] = rasm_ol_mushaf
        context["transmission_id"] = transmission_id_from_request(
            self.request, mushaf_slug=rasm_ol_mushaf
        )
        return context

    def get_serializer_class(
        self,
    ) -> type[AyahAddSerializer] | type[AyahSerializer] | type[AyahSerializerView]:
        if self.action == "retrieve":
            return AyahSerializerView
        if self.action == "create":
            return AyahAddSerializer
        return AyahSerializer

    def perform_create(self, serializer) -> None:
        serializer.save(creator=self.request.user)
