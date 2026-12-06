from typing import Any

from rest_framework import serializers

from api.fields import RelatedIdField

from .models import (
    HoldingAccount,
    HoldingAccountCash,
    HoldingAccountDocument,
    HoldingAccountPosition,
)


class HoldingAccountSerializer(serializers.HyperlinkedModelSerializer):
    serializer_related_field = RelatedIdField
    available_cash = serializers.DecimalField(
        max_digits=32,
        decimal_places=4,
        read_only=True,
    )

    class Meta:
        model = HoldingAccount
        fields = [
            "id",
            "name",
            "number",
            "currency",
            "portfolio",
            "available_cash",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "portfolio",
            "available_cash",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            "currency": {"source": "currency_label"},
            "number": {"required": False, "allow_blank": True},
        }


class OwnedHoldingAccountMixin(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        field = self.fields.get("holding_account")
        if field is None or request is None or not request.user.is_authenticated:
            return
        if not isinstance(field, serializers.PrimaryKeyRelatedField):
            return
        field.queryset = HoldingAccount.objects.filter(owner=request.user)


class HoldingAccountDocumentSerializer(OwnedHoldingAccountMixin):
    document = serializers.FileField(use_url=False)

    class Meta:
        model = HoldingAccountDocument
        fields = [
            "id",
            "holding_account",
            "document",
            "document_type",
            "order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class HoldingAccountCashSerializer(OwnedHoldingAccountMixin):
    class Meta:
        model = HoldingAccountCash
        fields = [
            "id",
            "holding_account",
            "name",
            "total",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class HoldingAccountPositionSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    current_price = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
        allow_null=True,
        source="ticker.current_price",
    )
    value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
        allow_null=True,
    )
    total_sale_profit = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    total_generation_profit = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    total_profit = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )

    class Meta:
        model = HoldingAccountPosition
        fields = [
            "id",
            "holding_account",
            "ticker_symbol",
            "ticker",
            "quantity",
            "cost_basis",
            "current_price",
            "value",
            "total_sale_profit",
            "total_generation_profit",
            "total_profit",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields
