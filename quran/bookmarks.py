"""Helpers for ayah bookmarks.

Bookmark rows belong to one user. Ayah visibility follows the same mushaf
rules as the ayah endpoints, so a bookmark never exposes an ayah the caller
cannot already read.
"""

from django.db.models import Exists, OuterRef

from quran.models import Ayah, Bookmark
from quran.visibility import restrict_to_visible_mushafs


def visible_ayahs_for(user):
    """Ayahs ``user`` may read under the existing mushaf visibility rules."""
    return restrict_to_visible_mushafs(
        Ayah.objects.all(), user, surah_lookup="surah"
    )


def annotate_caller_bookmarks(queryset, user):
    """Annotate ayahs with whether ``user`` has bookmarked them.

    Anonymous callers and schema generation skip the annotation so shared
    ayah responses stay free of per-user state. One ``Exists`` subquery
    covers the whole queryset.
    """
    if not getattr(user, "is_authenticated", False):
        return queryset
    return queryset.annotate(
        is_bookmarked=Exists(
            Bookmark.objects.filter(user_id=user.id, ayah_id=OuterRef("pk"))
        )
    )
