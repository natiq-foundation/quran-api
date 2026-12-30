from quran.serializers import RecitationSerializer
from rest_framework import permissions, viewsets, status, filters, serializers
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
    OpenApiParameter,
    OpenApiTypes,
    OpenApiExample,
)
from django.core.exceptions import ValidationError
from django.db.models import Q
from core import permissions as core_permissions
from core.pagination import CustomLimitOffsetPagination
from quran.models import (
    Recitation,
    Surah,
    RecitationSurah,
    RecitationSurahTimestamp,
    Word,
)
from quran.transmission_query import filter_queryset_by_transmission
from quran.serializers import (
    RecitationSerializer,
    RecitationListSerializer,
    RecitationSurahSerializer,
    TrackDetailSerializer,
)
from mutagen.mp3 import MP3
from datetime import timedelta


@extend_schema_view(
    list=extend_schema(
        summary="List all Recitations (audio recordings)",
        parameters=[
            OpenApiParameter(
                name="rasm_ol_mushaf",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=True,
                description="Short name of the Mushaf to filter Recitations by. Common value: 'hafs'. Any string is accepted. (e.g. 'hafs', 'warsh', etc.)",
                examples=[OpenApiExample("hafs", value="hafs", summary="Most common")],
            ),
            OpenApiParameter(
                name="reciter_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=False,
                description="id of the Reciter to filter Recitations by.",
            ),
        ],
        responses={200: RecitationListSerializer(many=True)},
    ),
    retrieve=extend_schema(
        summary="Retrieve a specific Recitation by id",
        parameters=[
            OpenApiParameter(
                name="surah_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=False,
                description="id of the Surah to filter timestamps by. When provided, only timestamps for this surah are returned.",
            )
        ],
    ),
    create=extend_schema(summary="Create a new Recitation record"),
    update=extend_schema(summary="Update an existing Recitation record"),
    partial_update=extend_schema(summary="Partially update a Recitation record"),
    destroy=extend_schema(summary="Delete a Recitation record"),
)
class RecitationViewSet(viewsets.ModelViewSet):
    queryset = Recitation.objects.all()
    serializer_class = RecitationSerializer

    def get_serializer_class(self) -> type[RecitationListSerializer] | type[RecitationSerializer]:
        if self.action == "list":
            from quran.serializers import RecitationListSerializer

            return RecitationListSerializer
        return RecitationSerializer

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
    search_fields = ["recitation_date", "recitation_location", "recitation_type"]
    ordering_fields = ["created_at", "recitation_date"]
    pagination_class = CustomLimitOffsetPagination
    limited_fields = {"status": ["published"]}
    lookup_field = "id"

    def get_queryset(self):
        recitation_fields = [
            "id",
            "transmission",
            "reciter_account",
            "recitation_date",
            "recitation_location",
            "recitation_type",
            "status",
            "creator",
        ]
        queryset = Recitation.objects.select_related(
            "transmission", "reciter_account"
        ).only(*recitation_fields)
        mushaf_slug = self.request.query_params.get("rasm_ol_mushaf")
        if self.action == "list" and not mushaf_slug:
            raise serializers.ValidationError(
                {"rasm_ol_mushaf": "This query parameter is required."}
            )
        if not self.request.user.is_authenticated:
            queryset = queryset.exclude(Q(status="draft") | Q(status="pending_review"))
        if mushaf_slug:
            # Using relations transmission -> rasm ol mushaf -> slug
            queryset = queryset.filter(transmission__rasm_ol_mushaf__slug=mushaf_slug)
        if self.action == "list":
            queryset = filter_queryset_by_transmission(
                queryset,
                self.request,
                mushaf_slug=mushaf_slug,
            )
        reciter_id = self.request.query_params.get("reciter_id", None)
        if reciter_id is not None:
            queryset = queryset.filter(reciter_account__id=reciter_id)
        if self.action == "retrieve":
            queryset = queryset.prefetch_related("recitation_surahs__timestamps")
        return queryset

    def create(self, request, *args, **kwargs) -> Response:
        return super().create(request, *args, **kwargs)

    def _foreign_timestamp_word_response(self, word_timestamps, surah):
        if not word_timestamps:
            return None
        word_ids = []
        for ts in word_timestamps:
            if isinstance(ts, dict) and ts.get("word_id"):
                word_ids.append(ts.get("word_id"))
        if not word_ids:
            return None
        try:
            found = {
                str(pk)
                for pk in Word.objects.filter(
                    id__in=word_ids, ayah__surah=surah
                ).values_list("id", flat=True)
            }
        except (ValueError, TypeError, ValidationError):
            return Response(
                {"word_timestamps": "Every word_id must belong to this surah."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for word_id in word_ids:
            if str(word_id) not in found:
                return Response(
                    {"word_timestamps": "Every word_id must belong to this surah."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return None

    def retrieve(self, request, *args, **kwargs) -> Response:
        return super().retrieve(request, *args, **kwargs)

    def update(self, request, *args, **kwargs) -> Response:
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        if instance.status == "published" and not request.user.is_staff:
            return Response(
                {"detail": "Published Recitation cannot be edited."},
                status=status.HTTP_403_FORBIDDEN,
            )
        status_value = request.data.get("status")
        if status_value == "pending_review":
            mushaf = instance.transmission.rasm_ol_mushaf
            surah_count = Surah.objects.filter(
                rom_surahs_surah__rasm_ol_mushaf=mushaf
            ).distinct().count()
            track_count = Surah.objects.filter(
                rom_surahs_surah__rasm_ol_mushaf=mushaf,
                recitation_surahs__recitation=instance,
            ).distinct().count()
            if surah_count == 0 or track_count < surah_count:
                return Response(
                    {
                        "detail": f"Recitation is incomplete: {track_count} of {surah_count} surahs have audio."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return super().update(request, *args, partial=partial, **kwargs)

    def partial_update(self, request, *args, **kwargs) -> Response:
        return self.update(request, *args, partial=True, **kwargs)

    @extend_schema(
        methods=["GET"],
        summary="List Tracks (per-surah audio files) for this Recitation",
        description="List all tracks (RecitationSurah) for this recitation, optionally filtered by surah_id.",
        request=None,
        parameters=[
            OpenApiParameter(
                name="surah_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.QUERY,
                required=False,
                description="id of the Surah to filter tracks by.",
            )
        ],
        responses={200: RecitationSurahSerializer(many=True)},
    )
    @extend_schema(
        methods=["POST"],
        summary="Create a Track (per-surah audio file) for this Recitation",
        description="Upload a surah audio file and optional word-level timestamps for this recitation.",
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "surah_id": {"type": "string", "format": "uuid"},
                    "word_timestamps": {
                        "type": "string",
                        "description": "JSON list of word timestamps, optional",
                    },
                },
                "required": ["file", "surah_id"],
            },
        },
        responses={201: TrackDetailSerializer},
    )
    @action(
        detail=True,
        methods=["get", "post"],
        url_path="track",
        parser_classes=[MultiPartParser, FormParser],
    )
    def track(self, request, *args, **kwargs) -> Response:
        from core.utils import upload_mp3_to_s3
        from django.db import transaction

        recitation: Recitation = self.get_object()
        self.check_object_permissions(request, recitation)

        # LIST TRACKS FOR THIS RECITATION (lightweight: id + surah_id + file_url)
        if request.method.lower() == "get":
            queryset = RecitationSurah.objects.filter(
                recitation=recitation
            ).select_related("surah", "file")
            surah_id = request.query_params.get("surah_id")
            if surah_id:
                queryset = queryset.filter(surah__id=surah_id)
            serializer = RecitationSurahSerializer(
                queryset, many=True, context=self.get_serializer_context()
            )
            return Response(serializer.data)

        # CREATE A NEW TRACK (UPLOAD)
        file_obj = request.FILES.get("file")
        surah_id = request.data.get("surah_id")
        word_ts_raw = request.data.get("word_timestamps")
        errors = {}
        if not file_obj:
            errors["file"] = "This field is required."
        if not surah_id:
            errors["surah_id"] = "This field is required."
        if errors:
            return Response(errors, status=status.HTTP_400_BAD_REQUEST)

        from core.utils import mp3_upload_size_error

        size_error = mp3_upload_size_error(file_obj)
        if size_error:
            return Response({"file": size_error}, status=status.HTTP_400_BAD_REQUEST)

        try:
            audio = MP3(file_obj)
            track_duration = timedelta(seconds=audio.info.length)
        except Exception:
            return Response(
                {"file": "Invalid audio file."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            file_obj.seek(0)
        except Exception:
            pass

        try:
            surah = Surah.objects.get(id=surah_id)
        except Surah.DoesNotExist:
            return Response(
                {"surah_id": "Surah not found."}, status=status.HTTP_404_NOT_FOUND
            )

        mushaf = recitation.transmission.rasm_ol_mushaf
        if not surah.rom_surahs_surah.filter(rasm_ol_mushaf=mushaf).exists():
            return Response(
                {
                    "detail": "Surah does not belong to the same Mushaf as the recitation."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        word_timestamps = None
        if word_ts_raw:
            try:
                import json as _json

                word_timestamps = _json.loads(word_ts_raw)
                if not isinstance(word_timestamps, list):
                    raise ValueError
            except ValueError:
                return Response(
                    {"word_timestamps": "Invalid JSON – expected list."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            foreign = self._foreign_timestamp_word_response(word_timestamps, surah)
            if foreign is not None:
                return foreign

        try:
            new_file = upload_mp3_to_s3(file_obj, request.user, folder="recitations")
        except ValueError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Upload failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        with transaction.atomic():
            recitation_surah, _ = RecitationSurah.objects.get_or_create(
                recitation=recitation,
                surah=surah,
                defaults={"file": new_file, "duration": track_duration},
            )
            if not recitation_surah.file_id:
                recitation_surah.file = new_file
                recitation_surah.save(update_fields=["file"])

            if word_timestamps:
                from datetime import datetime

                ts_objs = []
                for ts in word_timestamps:
                    try:
                        start_time = datetime.strptime(ts["start"], "%H:%M:%S.%f")
                        end_time = (
                            datetime.strptime(ts["end"], "%H:%M:%S.%f")
                            if ts.get("end")
                            else None
                        )
                        word = None
                        if ts.get("word_id"):
                            word = Word.objects.filter(
                                id=ts["word_id"], ayah__surah=surah
                            ).first()
                        ts_objs.append(
                            RecitationSurahTimestamp(
                                recitation_surah=recitation_surah,
                                start_time=start_time,
                                end_time=end_time,
                                word=word,
                            )
                        )
                    except Exception:
                        continue
                if ts_objs:
                    RecitationSurahTimestamp.objects.bulk_create(ts_objs)

            if not word_timestamps:
                from quran.tasks import forced_alignment

                # Construct the audio URL using s3_id
                audio_url = new_file.get_absolute_url()

                # Get all words in the surah, ordered by ayah number and id (creation order)
                words = list(
                    Word.objects.filter(ayah__surah=surah).order_by(
                        "ayah__number", "id"
                    )
                )
                texts = []
                for word in words:
                    word_text = word.word_texts.first()
                    if word_text and word_text.text:
                        texts.append(word_text.text)
                text = " ".join(texts)

                # Prepare additional data to pass through forced_alignment to forced_alignment_result
                additional = {
                    "recitation_id": str(recitation.id),
                    "surah_id": str(surah.id),
                    "file_s3_id": str(new_file.s3_uuid),
                    "word_ids": [str(w.id) for w in words],
                    "user_id": request.user.id,
                }

                transaction.on_commit(
                    lambda: forced_alignment.delay(audio_url, text, additional)
                )

        serializer = TrackDetailSerializer(
            recitation_surah, context=self.get_serializer_context()
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(
        methods=["GET"],
        summary="Retrieve a single Track for this Recitation",
        request=None,
        parameters=[
            OpenApiParameter(
                name="track_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the track.",
            )
        ],
        responses={200: TrackDetailSerializer},
    )
    @extend_schema(
        methods=["PATCH"],
        summary="Update a Track for this Recitation",
        description="Replace the audio file and/or word timestamps.",
        request={
            "multipart/form-data": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "word_timestamps": {
                        "type": "string",
                        "description": "JSON list of word timestamps, optional",
                    },
                },
            },
        },
        parameters=[
            OpenApiParameter(
                name="track_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the track.",
            )
        ],
        responses={200: TrackDetailSerializer},
    )
    @extend_schema(
        methods=["DELETE"],
        summary="Delete a Track for this Recitation",
        request=None,
        parameters=[
            OpenApiParameter(
                name="track_id",
                type=OpenApiTypes.UUID,
                location=OpenApiParameter.PATH,
                required=True,
                description="id of the track.",
            )
        ],
        responses={204: None},
    )
    @action(
        detail=True,
        methods=["get", "patch", "delete"],
        url_path="track/(?P<track_id>[^/.]+)",
        parser_classes=[MultiPartParser, FormParser],
    )
    def track_detail(self, request, *args, **kwargs) -> Response:
        from core.utils import upload_mp3_to_s3
        from django.db import transaction

        recitation: Recitation = self.get_object()
        self.check_object_permissions(request, recitation)
        track_id = kwargs.get("track_id")

        try:
            recitation_surah = RecitationSurah.objects.get(
                id=track_id, recitation=recitation
            )
        except RecitationSurah.DoesNotExist:
            return Response(
                {"detail": "Track not found."}, status=status.HTTP_404_NOT_FOUND
            )

        method = request.method.lower()

        if method == "get":
            serializer = TrackDetailSerializer(
                recitation_surah, context=self.get_serializer_context()
            )
            return Response(serializer.data)

        if method == "delete":
            recitation_surah.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        # PATCH: update file and/or word timestamps
        file_obj = request.FILES.get("file")
        word_ts_raw = request.data.get("word_timestamps")

        word_timestamps = None
        if word_ts_raw is not None:
            if word_ts_raw == "":
                word_timestamps = []
            else:
                try:
                    import json as _json

                    word_timestamps = _json.loads(word_ts_raw)
                    if not isinstance(word_timestamps, list):
                        raise ValueError
                except ValueError:
                    return Response(
                        {"word_timestamps": "Invalid JSON – expected list."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            foreign = self._foreign_timestamp_word_response(
                word_timestamps, recitation_surah.surah
            )
            if foreign is not None:
                return foreign

        if file_obj:
            from core.utils import mp3_upload_size_error

            size_error = mp3_upload_size_error(file_obj)
            if size_error:
                return Response({"file": size_error}, status=status.HTTP_400_BAD_REQUEST)
            try:
                MP3(file_obj)
            except Exception:
                return Response(
                    {"file": "Invalid audio file."}, status=status.HTTP_400_BAD_REQUEST
                )
            try:
                file_obj.seek(0)
            except Exception:
                pass

        with transaction.atomic():
            if file_obj:
                try:
                    new_file = upload_mp3_to_s3(
                        file_obj, request.user, folder="recitations"
                    )
                except ValueError as e:
                    return Response(
                        {"error": str(e)}, status=status.HTTP_400_BAD_REQUEST
                    )
                except Exception as e:
                    return Response(
                        {"error": f"Upload failed: {str(e)}"},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    )
                recitation_surah.file = new_file
                recitation_surah.save(update_fields=["file"])

            if word_timestamps is not None:
                from datetime import datetime

                # Replace existing timestamps
                recitation_surah.timestamps.all().delete()
                ts_objs = []
                for ts in word_timestamps:
                    try:
                        start_time = datetime.strptime(ts["start"], "%H:%M:%S.%f")
                        end_time = (
                            datetime.strptime(ts["end"], "%H:%M:%S.%f")
                            if ts.get("end")
                            else None
                        )
                        word = None
                        if ts.get("word_id"):
                            word = Word.objects.filter(
                                id=ts["word_id"], ayah__surah=recitation_surah.surah
                            ).first()
                        ts_objs.append(
                            RecitationSurahTimestamp(
                                recitation_surah=recitation_surah,
                                start_time=start_time,
                                end_time=end_time,
                                word=word,
                            )
                        )
                    except Exception:
                        continue
                if ts_objs:
                    RecitationSurahTimestamp.objects.bulk_create(ts_objs)

        serializer = TrackDetailSerializer(
            recitation_surah, context=self.get_serializer_context()
        )
        return Response(serializer.data)
