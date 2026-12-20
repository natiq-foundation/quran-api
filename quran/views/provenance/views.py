from quran.serializers import ProvenanceSerializer
from quran.serializers import ProvenanceAddSerializer
from rest_framework import permissions, viewsets, status, filters, serializers
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.decorators import action
from core import permissions as core_permissions
from core.pagination import CustomLimitOffsetPagination
from quran.models import Provenance
from quran.serializers import ProvenanceSerializer, ProvenanceAddSerializer
from django.db.models import Q
from account.models import CustomUser


class ProvenanceViewSet(viewsets.ModelViewSet):
    queryset = Provenance.objects.filter(
        ~Q(child_provenance=None) & Q(parent_provenance=None)
    )
    serializer_class = ProvenanceSerializer
    permission_classes = [
        core_permissions.IsCreatorOrReadOnly,
        # core_permissions.IsCreatorOfParentOrReadOnly,
        permissions.DjangoModelPermissionsOrAnonReadOnly,
    ]
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        filters.OrderingFilter,
    ]
    search_fields = ["role"]
    ordering_fields = ["created_at"]
    pagination_class = CustomLimitOffsetPagination
    lookup_field = "id"

    def get_serializer_class(self) -> type[ProvenanceAddSerializer] | type[ProvenanceSerializer]:
        if self.action == "create":
            return ProvenanceAddSerializer
        return ProvenanceSerializer

    def _delete_descendant_chain(self, node):
        """Delete ``node`` and every provenance linked through child_provenance."""
        while node is not None:
            child = node.child_provenance
            if child is not None:
                node.child_provenance = None
                node.save(update_fields=["child_provenance"])
            node.delete()
            node = child

    def update(self, request, *args, **kwargs) -> Response:
        # get_object() enforces IsCreatorOrReadOnly. A direct objects.get()
        # skipped that check for anyone who only had change_provenance.
        provenance = self.get_object()

        request_data = request.data
        serializer = ProvenanceAddSerializer(
            provenance, data=request_data, partial=False
        )
        serializer.is_valid(raise_exception=True)
        # A missing key is invalid. Explicit null is accepted and clears the chain.
        if "recipient" not in request_data:
            raise serializers.ValidationError(
                {"recipient": "This field is required."}
            )
        recip = serializer.validated_data.get("recipient")

        # Resolve every nested account before mutating the existing chain.
        next_node = recip
        while next_node is not None:
            try:
                CustomUser.objects.get(id=next_node["account_id"])
            except CustomUser.DoesNotExist:
                raise serializers.ValidationError(
                    {"recipient": "Account not found."}
                )
            next_node = next_node.get("recipient")

        if provenance.child_provenance:
            old_child = provenance.child_provenance
            provenance.child_provenance = None
            provenance.save(update_fields=["child_provenance"])
            self._delete_descendant_chain(old_child)

        provenance.role = serializer.validated_data["role"]
        provenance.account = CustomUser.objects.get(
            id=serializer.validated_data["account_id"]
        )
        provenance.save()

        # Now we create a new provenance if user provided one
        if recip:
            next = recip
            while next != None:
                n_account = CustomUser.objects.get(id=next["account_id"])
                c_proven = Provenance.objects.create(
                    creator=request.user, account=n_account, role=next["role"]
                )
                provenance.child_provenance = c_proven
                provenance.save()
                provenance = c_proven
                next = next["recipient"]

        return Response({"status": "updated"})
