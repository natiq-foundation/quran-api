from rest_framework import permissions

_TRUE_STRINGS = {"true", "1"}
_FALSE_STRINGS = {"false", "0"}


def normalize_boolean(value):
    """Return True/False for common boolean spellings, else None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
    return None


def _restricted_values_are_boolean(restricted_values) -> bool:
    return any(isinstance(item, bool) or normalize_boolean(item) is not None for item in restricted_values)


def value_matches_restricted(value, restricted_values) -> bool:
    if value in restricted_values:
        return True
    if not _restricted_values_are_boolean(restricted_values):
        return False
    normalized = normalize_boolean(value)
    if normalized is None:
        return False
    restricted_normalized = {
        item if isinstance(item, bool) else normalize_boolean(item)
        for item in restricted_values
    }
    return normalized in restricted_normalized


class LimitedFieldEditPermission(permissions.BasePermission):
    """
    Prevents non-admin users from setting certain fields to restricted values.

    The view class should define a `limited_fields` attribute, e.g.:
    limited_fields = {
        "status": ["published"]
    }
    If a non-admin user attempts to set a restricted value, permission is denied.
    Boolean restricted values also match string and integer spellings such as
    "true", "false", "1", and "0".
    """

    message = ""

    def has_permission(self, request, view) -> bool:
        if request.method in permissions.SAFE_METHODS:
            return True
        if request.user.is_staff:
            return True
        for field, restricted_values in getattr(view, "limited_fields", {}).items():
            value = request.data.get(field)
            if value_matches_restricted(value, restricted_values):
                self.message = (
                    f"You are not permitted to set '{field}' field to '{value}'"
                )
                return False
        return True


class IsCreatorOfParentOrReadOnly(permissions.BasePermission):
    """
    Allows editing only by the creator of an object, and allows creation only if the user owns the parent object.

    The view should provide:
      - a `get_parent_for_permission(request)` method for create (POST) requests
      - a `parent_field` attribute or `get_parent(obj, request)` method for object-level checks
    """

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        if request.user.is_superuser or getattr(request.user, "is_staff", False):
            return True
        if request.method == "POST":
            get_parent = getattr(view, "get_parent_for_permission", None)
            parent = get_parent(request) if callable(get_parent) else None
            if parent is None:
                # Surah create lets the serializer reject a missing or unknown
                # mushaf_id with 400. Other parent checks still deny here.
                return bool(getattr(view, "allow_missing_parent", False))
            if hasattr(parent, "creator"):
                if parent.creator != request.user:
                    return False
                status = getattr(parent, "status", None)
                if status in ("draft", "pending_review") and parent.creator != request.user:
                    return False
                return True
            return False
        return True


class IsCreatorOrReadOnly(permissions.BasePermission):
    """
    Allows editing only by the creator of an object.
    The view should provide a `parent_field` attribute or `get_parent(obj, request)` method for object-level checks.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        if request.user.is_superuser:
            return True
        return hasattr(obj, "creator") and obj.creator == request.user


class MushafEditPermissions(permissions.DjangoModelPermissionsOrAnonReadOnly):
    """
    Anonymous reads stay open. Every write requires the model's change permission.

    Transmission create and delete are edits of the parent mushaf, so they use
    the same Django permission as updating that mushaf rather than add or delete.
    """

    perms_map = {
        "GET": [],
        "OPTIONS": [],
        "HEAD": [],
        "POST": ["%(app_label)s.change_%(model_name)s"],
        "PUT": ["%(app_label)s.change_%(model_name)s"],
        "PATCH": ["%(app_label)s.change_%(model_name)s"],
        "DELETE": ["%(app_label)s.change_%(model_name)s"],
    }
