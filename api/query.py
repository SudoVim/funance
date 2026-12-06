import uuid
from typing import TypeVar

from django.db.models import Model, QuerySet
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request

M = TypeVar("M", bound=Model)


def filter_uuid(
    queryset: QuerySet[M],
    request: Request,
    param: str,
    lookup: str | None = None,
) -> QuerySet[M]:
    raw = request.query_params.get(param)
    if raw is None or raw == "":
        return queryset
    try:
        value = uuid.UUID(str(raw))
    except ValueError:
        raise ValidationError({param: "Enter a valid UUID."}) from None
    return queryset.filter(**{lookup or param: value})


def filter_bool(
    queryset: QuerySet[M],
    request: Request,
    param: str,
    lookup: str | None = None,
) -> QuerySet[M]:
    raw = request.query_params.get(param)
    if raw is None or raw == "":
        return queryset
    if raw not in ("true", "false"):
        raise ValidationError({param: "Must be true or false."})
    return queryset.filter(**{lookup or param: raw == "true"})
