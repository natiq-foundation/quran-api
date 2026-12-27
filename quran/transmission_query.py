"""Resolve the transmission used by list and text endpoints.

Callers may pass ``transmission`` as a UUID or a slug. When the parameter is
omitted, the mushaf's primary transmission is used. Existing rows created
before a primary was stored fall back to the oldest transmission of that
mushaf so list endpoints keep returning content.
"""

import uuid

from quran.models import Transmission


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return False
    return True


def transmissions_for_mushaf(*, mushaf_slug=None, mushaf_id=None):
    queryset = Transmission.objects.all()
    if mushaf_id is not None:
        queryset = queryset.filter(rasm_ol_mushaf_id=mushaf_id)
    elif mushaf_slug:
        queryset = queryset.filter(rasm_ol_mushaf__slug=mushaf_slug)
    return queryset


def resolve_transmission(*, mushaf_slug=None, mushaf_id=None, value=None):
    """Return the transmission selected by ``value``, or the default one.

    ``value`` may be a transmission UUID or slug. When ``value`` is empty,
    the primary transmission is preferred, then the oldest transmission.
    """
    queryset = transmissions_for_mushaf(mushaf_slug=mushaf_slug, mushaf_id=mushaf_id)
    if value:
        if _is_uuid(value):
            return queryset.filter(pk=value).first()
        return queryset.filter(slug=value).first()
    primary = queryset.filter(is_primary=True).order_by("created_at", "id").first()
    if primary is not None:
        return primary
    return queryset.order_by("created_at", "id").first()


def filter_queryset_by_transmission(
    queryset, request, *, mushaf_slug=None, lookup="transmission"
):
    """Limit ``queryset`` to one transmission.

    A provided ``transmission`` query parameter selects that UUID or slug.
    Otherwise the primary transmission of ``mushaf_slug`` is used, with a
    fallback to the oldest transmission when none is marked primary.
    """
    value = request.query_params.get("transmission")
    transmission = resolve_transmission(mushaf_slug=mushaf_slug, value=value or None)
    if value and transmission is None:
        return queryset.none()
    if transmission is None:
        return queryset
    return queryset.filter(**{lookup: transmission})


def transmission_id_from_request(request, *, mushaf_slug=None):
    value = None
    if request is not None:
        value = request.query_params.get("transmission")
        if mushaf_slug is None:
            mushaf_slug = request.query_params.get("rasm_ol_mushaf")
    transmission = resolve_transmission(mushaf_slug=mushaf_slug, value=value or None)
    if transmission is None:
        return None
    return transmission.id
