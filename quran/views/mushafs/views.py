import logging

from rest_framework import permissions, viewsets, status, filters
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser
from django.http import HttpResponse
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiTypes,
    extend_schema,
    extend_schema_view,
)
from core import permissions as core_permissions
from core.pagination import CustomLimitOffsetPagination
from core.utils import validate_uuid
from quran.models import RasmOlMushaf, Ayah, Transmission
from quran.serializers import MushafSerializer, TransmissionSerializer
from quran.visibility import mushaf_list_queryset

import json

logger = logging.getLogger(__name__)


@extend_schema_view(
    list=extend_schema(
        summary="List all Mushafs (Quranic manuscripts/editions)",
        tags=["general", "mushafs"],
    ),
    retrieve=extend_schema(
        summary="Retrieve a specific Mushaf by id", tags=["general", "mushafs"]
    ),
    create=extend_schema(summary="Create a new Mushaf record"),
    update=extend_schema(summary="Update an existing Mushaf record"),
    partial_update=extend_schema(summary="Partially update a Mushaf record"),
    destroy=extend_schema(summary="Delete a Mushaf record"),
)
class MushafViewSet(viewsets.ModelViewSet):
    queryset = RasmOlMushaf.objects.all().order_by("slug")
    serializer_class = MushafSerializer
    permission_classes = [
        core_permissions.IsCreatorOrReadOnly,
        permissions.DjangoModelPermissionsOrAnonReadOnly,
        core_permissions.LimitedFieldEditPermission,
    ]
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        filters.OrderingFilter,
    ]
    search_fields = ["slug", "name"]
    ordering_fields = ["created_at"]
    pagination_class = CustomLimitOffsetPagination
    lookup_field = "id"

    @property
    def limited_fields(self):
        # Mushaf.is_primary is writable by the mushaf creator. Transmission
        # is_primary is staff-only, matching Translation.is_primary.
        fields = {"status": ["published"]}
        if getattr(self, "action", None) in (
            "get_transmissions",
            "get_or_edit_or_delete_transmission",
        ):
            fields["is_primary"] = [True, False]
        return fields

    def get_queryset(self):
        return (
            mushaf_list_queryset(self.request.user)
            .prefetch_related("transmission")
            .order_by("slug")
        )

    def perform_create(self, serializer) -> None:
        serializer.save(creator=self.request.user)

    def update(self, request, *args, **kwargs) -> Response:
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        if instance.status == "published" and not request.user.is_staff:
            return Response(
                {"detail": "Published Mushaf cannot be edited."},
                status=status.HTTP_403_FORBIDDEN,
            )
        status_value = request.data.get("status")
        if status_value == "pending_review":
            ayah_count = Ayah.objects.filter(
                surah__rom_surahs_surah__rasm_ol_mushaf=instance
            ).distinct().count()
            if ayah_count == 0:
                return Response(
                    {"detail": "Mushaf is empty: it has no ayahs."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return super().update(request, *args, partial=partial, **kwargs)

    def partial_update(self, request, *args, **kwargs) -> Response:
        return self.update(request, *args, partial=True, **kwargs)

    @extend_schema(
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {
                    "file": {
                        "type": "string",
                        "format": "binary",
                        "description": "JSON file containing the Mushaf data",
                    }
                },
                "required": ["file"],
            }
        },
        summary="Import a Mushaf from a JSON file upload",
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="import",
        parser_classes=[MultiPartParser, FormParser],
        permission_classes=[permissions.IsAdminUser],
    )
    def import_mushaf(self, request) -> Response:
        MUSHAF_UPLOAD_MAX_SIZE = 30 * 1024 * 1024
        file = request.FILES.get("file")
        if not file:
            return Response(
                {"detail": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST
            )
        if file.size > MUSHAF_UPLOAD_MAX_SIZE:
            return Response(
                {
                    "error": f"File size exceeds the maximum allowed for mushaf import ({MUSHAF_UPLOAD_MAX_SIZE} bytes, got {file.size} bytes)."
                },
                status=400,
            )
        if not file.name.lower().endswith(".json"):
            return Response(
                {"detail": "Only JSON files are allowed."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            quran_data = json.load(file)
            user = request.user
            from quran.tasks import import_mushaf_task

            import_mushaf_task.delay(quran_data, user.id)
            return Response(
                {
                    "detail": "Mushaf import started. You will be notified when it is complete."
                },
                status=status.HTTP_202_ACCEPTED,
            )
        except Exception:
            logger.exception("Failed to start mushaf import")
            return Response(
                {"detail": "Invalid mushaf import file."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @action(
        detail=True,
        methods=["get"],
        url_path="export",
        permission_classes=[permissions.IsAdminUser],
    )
    def export_mushaf(self, request, *args, **kwargs) -> HttpResponse:
        mushaf: RasmOlMushaf = self.get_object()
        from quran.mushaf_io import export_mushaf_book

        payload = export_mushaf_book(mushaf)
        filename = f"{mushaf.slug}.json".replace('"', "")
        response = HttpResponse(
            json.dumps(payload, ensure_ascii=False),
            content_type="application/json",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @extend_schema(
        methods=["GET"],
        summary="List transmissions for this Mushaf",
        request=None,
        responses={200: TransmissionSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        summary="Create a transmission for this Mushaf",
        request=TransmissionSerializer,
        responses={200: TransmissionSerializer},
    )
    @action(
        detail=True,
        methods=["get", "post"],
        url_path="transmissions",
    )
    def get_transmissions(self, request, *args, **kwargs) -> Response:
        mushaf: RasmOlMushaf = self.get_object()

        if request.method.lower() == "get":
            transmissions = TransmissionSerializer(mushaf.transmission.all(), many=True)
            return Response(transmissions.data)

        new_transmission = request.data
        slug = new_transmission.get("slug")
        name = new_transmission.get("name")
        existing = None
        if slug and name:
            existing = Transmission.objects.filter(
                rasm_ol_mushaf=mushaf,
                slug=slug,
                name=name,
                creator=request.user,
            ).first()
        if existing is not None:
            return Response(TransmissionSerializer(existing).data)

        serializer = TransmissionSerializer(data=new_transmission)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data.get("name")
        slug = serializer.validated_data.get("slug")
        defaults = {}
        if "is_primary" in serializer.validated_data:
            defaults["is_primary"] = serializer.validated_data["is_primary"]
        if "provenances" in serializer.validated_data:
            defaults["provenances"] = serializer.validated_data["provenances"]

        trans, created = Transmission.objects.update_or_create(
            rasm_ol_mushaf=mushaf,
            name=name,
            slug=slug,
            creator=request.user,
            defaults=defaults,
        )

        return Response(TransmissionSerializer(trans).data)

    @extend_schema(
        methods=["GET"],
        summary="Retrieve a transmission for this Mushaf",
        request=None,
        parameters=[
            OpenApiParameter(
                name="transmission_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the transmission.",
            )
        ],
        responses={200: TransmissionSerializer},
    )
    @extend_schema(
        methods=["POST"],
        operation_id="mushafs_transmissions_create_2",
        summary="Create a transmission for this Mushaf",
        request=TransmissionSerializer,
        parameters=[
            OpenApiParameter(
                name="transmission_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the transmission.",
            )
        ],
        responses={200: TransmissionSerializer},
    )
    @extend_schema(
        methods=["DELETE"],
        summary="Delete a transmission for this Mushaf",
        request=None,
        parameters=[
            OpenApiParameter(
                name="transmission_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the transmission.",
            )
        ],
        responses={
            200: {
                "type": "object",
                "properties": {"status": {"type": "string", "example": "Deleted"}},
            }
        },
    )
    @action(
        detail=True,
        methods=["get", "post", "put", "patch", "delete"],
        url_path="transmissions/(?P<transmission_id>[^/.]+)",
        permission_classes=[
            core_permissions.IsCreatorOrReadOnly,
            core_permissions.MushafEditPermissions,
            core_permissions.LimitedFieldEditPermission,
        ],
    )
    def get_or_edit_or_delete_transmission(self, request, *args, **kwargs) -> Response:
        # get_object() enforces IsCreatorOrReadOnly on this mushaf. Writes also
        # need quran.change_rasmolmushaf, the same permission as editing it.
        mushaf: RasmOlMushaf = self.get_object()
        transmission_id = kwargs.get("transmission_id")
        validate_uuid(transmission_id)

        transmission = get_object_or_404(
            Transmission, id=transmission_id, rasm_ol_mushaf=mushaf
        )

        if request.method.lower() == "get":
            serializer = TransmissionSerializer(transmission)
            return Response(serializer.data)

        if request.method.lower() == "delete":
            transmission.delete()
            return Response({"status": "Deleted"})

        if request.method.lower() in ("put", "patch"):
            serializer = TransmissionSerializer(
                transmission,
                data=request.data,
                partial=request.method.lower() == "patch",
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data)

        new_transmission = request.data

        serializer = TransmissionSerializer(data=new_transmission)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data.get("name")
        slug = serializer.validated_data.get("slug")
        create_kwargs = {
            "rasm_ol_mushaf": mushaf,
            "name": name,
            "slug": slug,
            "creator": request.user,
        }
        if "is_primary" in serializer.validated_data:
            create_kwargs["is_primary"] = serializer.validated_data["is_primary"]
        if "provenances" in serializer.validated_data:
            create_kwargs["provenances"] = serializer.validated_data["provenances"]

        trans = Transmission.objects.create(**create_kwargs)

        return Response(TransmissionSerializer(trans).data)
