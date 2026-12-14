"""
OpenAPI extensions for drf-spectacular.

Ordering query parameters come from DRF's OrderingFilter. Accepted values are
the view's ``ordering_fields``, optionally prefixed with ``-`` for descending
order. This module documents that enum on each operation.
"""

from drf_spectacular.extensions import OpenApiFilterExtension
from drf_spectacular.plumbing import build_parameter_type
from drf_spectacular.utils import OpenApiParameter


class OrderingFieldExtension(OpenApiFilterExtension):
    """Document ``?ordering=`` as the fields the view actually accepts."""

    target_class = "rest_framework.filters.OrderingFilter"
    match_subclasses = True

    def get_schema_operation_parameters(self, auto_schema, *args, **kwargs):
        view = auto_schema.view
        name = getattr(self.target, "ordering_param", None) or "ordering"
        ordering_fields = getattr(view, "ordering_fields", None)
        enum = None
        if ordering_fields and ordering_fields != "__all__":
            enum = []
            for field in ordering_fields:
                enum.append(str(field))
                enum.append(f"-{field}")
        description = (
            "Which field to use when ordering the results. "
            "Prefix the field name with '-' for descending order."
        )
        return [
            build_parameter_type(
                name=name,
                schema={"type": "string"},
                location=OpenApiParameter.QUERY,
                required=False,
                description=description,
                enum=enum,
            )
        ]
