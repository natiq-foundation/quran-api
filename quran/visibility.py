"""Who may read a mushaf, and content that belongs to one.

The mushaf list hides draft and pending-review manuscripts from anonymous
users. Content endpoints apply that publication rule through the surah's
mushaf link, and they also hide other people's unpublished mushafs from
ordinary users. Staff, superusers, and the mushaf's creator still see them.
"""

from django.db.models import Exists, OuterRef, Q

from quran.models import RasmOlMushaf, RomSurahs, Surah, Status

_UNPUBLISHED = (Status.DRAFT, Status.PENDING_REVIEW)


def _is_authenticated(user) -> bool:
    return bool(getattr(user, "is_authenticated", False))


def _sees_every_mushaf(user) -> bool:
    return _is_authenticated(user) and (user.is_staff or user.is_superuser)


def visible_mushafs(user):
    """Mushafs ``user`` may read.

    Staff and superusers see every mushaf. Anonymous users see published
    mushafs only. Ordinary users see published mushafs and any mushaf they
    created.
    """
    queryset = RasmOlMushaf.objects.all()
    if _sees_every_mushaf(user):
        return queryset
    visible = ~Q(status__in=_UNPUBLISHED)
    if _is_authenticated(user):
        visible |= Q(creator=user)
    return queryset.filter(visible)


def mushaf_list_queryset(user):
    """Queryset for ``MushafViewSet``.

    Anonymous users only see published mushafs. Authenticated users see
    every status.
    """
    if _is_authenticated(user):
        return RasmOlMushaf.objects.all()
    return visible_mushafs(user)


def restrict_to_visible_mushafs(queryset, user, *, surah_lookup, mushaf_slug=None):
    """Keep rows whose surah belongs to a mushaf ``user`` may read.

    ``surah_lookup`` is the path from the queryset model to ``Surah``
    (``"pk"`` on surahs, ``"surah"`` on ayahs, ``"ayah__surah"`` on words).
    ``mushaf_slug`` limits the link to that manuscript. A row with no visible
    mushaf is excluded, so retrieve returns 404. Staff and superusers are not
    filtered unless a slug is given.
    """
    if _sees_every_mushaf(user) and not mushaf_slug:
        return queryset
    mushafs = visible_mushafs(user)
    if mushaf_slug:
        mushafs = mushafs.filter(slug=mushaf_slug)
    visible_surahs = Surah.objects.filter(
        Exists(
            RomSurahs.objects.filter(
                surah_id=OuterRef("pk"),
                rasm_ol_mushaf__in=mushafs,
            )
        )
    )
    return queryset.filter(**{f"{surah_lookup}__in": visible_surahs})
