from rest_framework import serializers
from typing_extensions import override


class RelatedIdField(serializers.PrimaryKeyRelatedField):
    """
    Represent related ids as strings, matching model UUID fields.
    """

    @override
    def to_representation(self, value: object) -> str:
        return str(super().to_representation(value))
