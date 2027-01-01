import datetime
import decimal
from typing import Any, cast

from django.db import transaction
from rest_framework import serializers
from typing_extensions import override

from api.fields import RelatedIdField
from funds.holdings_snapshot_import import (
    normalize_snapshot_symbol,
    replace_snapshot_holdings,
)
from funds.models import (
    Fund,
    FundHoldingsSnapshot,
    FundHoldingsSnapshotHolding,
    FundTemplate,
    FundVersion,
    FundVersionAllocation,
    ShoppingListCheck,
)
from funds.portfolio.models import (
    Portfolio,
    PortfolioMonth,
    PortfolioQuarter,
    PortfolioVersion,
    PortfolioWeek,
)
from holdings.trade_window import (
    TRADE_WINDOW_DAYS,
    RecentTradeDates,
    default_trade_window_as_of,
)
from tickers.models import Ticker


class SafeDecimalField(serializers.DecimalField):
    @override
    def get_attribute(self, instance: Any) -> Any:
        try:
            return super().get_attribute(instance)
        except (
            AssertionError,
            IndexError,
            TypeError,
            ValueError,
            ZeroDivisionError,
            decimal.InvalidOperation,
        ):
            return None


class SafeIntegerField(serializers.IntegerField):
    @override
    def get_attribute(self, instance: Any) -> Any:
        try:
            return super().get_attribute(instance)
        except (AssertionError, TypeError, ZeroDivisionError, decimal.InvalidOperation):
            return None


def safe_decimal(decimal_places: int = 8) -> SafeDecimalField:
    return cast(
        SafeDecimalField,
        SafeDecimalField(
            max_digits=32,
            decimal_places=decimal_places,
            read_only=True,
            allow_null=True,
        ),
    )


def safe_integer() -> SafeIntegerField:
    return cast(
        SafeIntegerField,
        SafeIntegerField(read_only=True, allow_null=True),
    )


class PreviousConfidenceDecimalField(SafeDecimalField):
    """
    Rolled-up prior confidence from ``previous_confidence_index`` context.
    """

    def __init__(self, *, fund_level: bool) -> None:
        self._fund_level = fund_level
        super().__init__(
            max_digits=32,
            decimal_places=8,
            read_only=True,
            allow_null=True,
        )

    @override
    def get_attribute(self, instance: Any) -> Any:
        try:
            index = self.parent.context.get("previous_confidence_index")
            if index is None:
                return None
            if self._fund_level:
                return index.previous_fund_confidence(instance)
            return index.previous_position_confidence(instance)
        except (
            AssertionError,
            IndexError,
            TypeError,
            ValueError,
            ZeroDivisionError,
            decimal.InvalidOperation,
        ):
            return None


def previous_confidence_decimal(*, fund_level: bool) -> PreviousConfidenceDecimalField:
    return cast(
        PreviousConfidenceDecimalField,
        PreviousConfidenceDecimalField(fund_level=fund_level),
    )


class FundSerializer(serializers.HyperlinkedModelSerializer):
    serializer_related_field = RelatedIdField
    position_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    portfolio_shares = serializers.IntegerField(read_only=True)
    shares = serializers.IntegerField(read_only=True)
    remaining_shares = serializers.IntegerField(read_only=True)
    budget = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )

    class Meta:
        model = Fund
        fields = [
            "id",
            "name",
            "portfolio",
            "active_version",
            "position_value",
            "portfolio_shares",
            "shares",
            "remaining_shares",
            "budget",
            "budget_delta",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "portfolio",
            "active_version",
            "position_value",
            "portfolio_shares",
            "shares",
            "remaining_shares",
            "budget",
            "budget_delta",
            "created_at",
            "updated_at",
        ]


class FundVersionAllocationSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    current_price = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
        allow_null=True,
        source="ticker.current_price",
    )
    position_shares = serializers.IntegerField(read_only=True)
    position_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    position_percentage = safe_decimal()
    budget = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta_shares = safe_decimal(decimal_places=2)
    position_confidence_percentage = safe_decimal()
    suggested_shares = safe_integer()
    suggested_change = safe_decimal()
    weekly_confidence = serializers.IntegerField(min_value=0, max_value=100)
    monthly_confidence = serializers.IntegerField(min_value=0, max_value=100)
    quarterly_confidence = serializers.IntegerField(min_value=0, max_value=100)
    last_buy_on = serializers.SerializerMethodField()
    last_sell_on = serializers.SerializerMethodField()
    previous_position_confidence_percentage = previous_confidence_decimal(
        fund_level=False
    )

    class Meta:
        model = FundVersionAllocation
        fields = [
            "id",
            "version",
            "ticker",
            "current_price",
            "weekly_confidence",
            "monthly_confidence",
            "quarterly_confidence",
            "shares",
            "target_shares",
            "version_action",
            "modify_shares",
            "position_shares",
            "position_value",
            "position_percentage",
            "budget",
            "budget_delta",
            "budget_delta_shares",
            "position_confidence_percentage",
            "suggested_shares",
            "suggested_change",
            "last_buy_on",
            "last_sell_on",
            "previous_position_confidence_percentage",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "version",
            "ticker",
            "target_shares",
            "last_buy_on",
            "last_sell_on",
            "previous_position_confidence_percentage",
            "created_at",
            "updated_at",
        ]

    def _recent_trades(self, obj: FundVersionAllocation) -> RecentTradeDates | None:
        indexes = self.context.get("trade_window_indexes")
        if not indexes:
            return None
        portfolio = obj.version.fund.portfolio
        if portfolio is None:
            return None
        index = indexes.get(portfolio.pk)
        if index is None:
            return None
        return index.recent_trades_for_symbol(obj.ticker.symbol)

    def get_last_buy_on(self, obj: FundVersionAllocation) -> datetime.date | None:
        recent = self._recent_trades(obj)
        if recent is None:
            return None
        return recent.last_buy_on

    def get_last_sell_on(self, obj: FundVersionAllocation) -> datetime.date | None:
        recent = self._recent_trades(obj)
        if recent is None:
            return None
        return recent.last_sell_on


class FundVersionAllocationHistorySerializer(serializers.ModelSerializer):
    """
    Confidence history for one fund and ticker, without holding-account values.
    """

    serializer_related_field = RelatedIdField
    version_active = serializers.BooleanField(source="version.active", read_only=True)
    portfolio_version = serializers.SerializerMethodField()
    started_at = serializers.SerializerMethodField()
    ended_at = serializers.SerializerMethodField()

    class Meta:
        model = FundVersionAllocation
        fields = [
            "id",
            "version",
            "ticker",
            "weekly_confidence",
            "monthly_confidence",
            "quarterly_confidence",
            "version_active",
            "portfolio_version",
            "started_at",
            "ended_at",
        ]
        read_only_fields = fields

    def get_portfolio_version(self, obj: FundVersionAllocation) -> str | None:
        portfolio_version = obj.version.portfolio_version
        if portfolio_version is None:
            return None
        return str(portfolio_version.pk)

    def get_started_at(self, obj: FundVersionAllocation) -> datetime.datetime | None:
        portfolio_version = obj.version.portfolio_version
        if portfolio_version is None:
            return None
        started_at = portfolio_version.started_at
        if started_at is None:
            return None
        return started_at

    def get_ended_at(self, obj: FundVersionAllocation) -> datetime.datetime | None:
        portfolio_version = obj.version.portfolio_version
        if portfolio_version is None:
            return None
        ended_at = portfolio_version.ended_at
        if ended_at is None:
            return None
        return ended_at


class PreviewAllocationActionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    version_action = serializers.ChoiceField(
        choices=FundVersionAllocation.VersionAction.choices,
        required=False,
    )
    modify_shares = serializers.IntegerField(min_value=0, required=False)

    @override
    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "version_action" not in attrs and "modify_shares" not in attrs:
            raise serializers.ValidationError(
                "Each allocation needs version_action or modify_shares."
            )
        return attrs


class StrictBooleanField(serializers.BooleanField):
    @override
    def to_internal_value(self, data: Any) -> bool:
        if not isinstance(data, bool):
            self.fail("invalid", input=data)
        return data


class ShoppingListCheckRequestSerializer(serializers.Serializer):
    portfolio_version = serializers.UUIDField()
    ticker = serializers.CharField()
    side = serializers.ChoiceField(choices=ShoppingListCheck.Side.choices)
    checked = StrictBooleanField()

    def validate_ticker(self, value: str) -> Ticker:
        symbol = value.strip()
        if not symbol:
            raise serializers.ValidationError("This field may not be blank.")
        ticker = Ticker.objects.filter(symbol__iexact=symbol).first()
        if ticker is None:
            raise serializers.ValidationError("Unknown ticker.")
        return ticker


class PreviewVersionActionsRequestSerializer(serializers.Serializer):
    allocations = PreviewAllocationActionSerializer(many=True, required=False)

    def validate_allocations(
        self, allocations: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        ids = [row["id"] for row in allocations]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Allocation ids must be unique.")
        return allocations


class PreviewAllocationBudgetSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    ticker = serializers.CharField(read_only=True)
    budget = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta_shares = serializers.DecimalField(
        max_digits=32,
        decimal_places=2,
        read_only=True,
    )


class PreviewVersionActionsResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    budget = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    allocations = PreviewAllocationBudgetSerializer(many=True, read_only=True)


class FundVersionSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    fund_name = serializers.CharField(source="fund.name", read_only=True)
    position_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    position_percentage = safe_decimal()
    budget = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    confidence_percentage = safe_decimal()
    previous_confidence_percentage = previous_confidence_decimal(fund_level=True)
    remaining_shares = serializers.SerializerMethodField()
    suggested_portfolio_shares = safe_integer()
    suggested_portfolio_change = safe_integer()
    suggested_portfolio_change_percent = safe_decimal()
    suggested_portfolio_change_value = safe_decimal()
    allocations = FundVersionAllocationSerializer(many=True, read_only=True)
    has_template = serializers.SerializerMethodField()
    trade_window_as_of = serializers.SerializerMethodField()
    trade_window_days = serializers.SerializerMethodField()

    class Meta:
        model = FundVersion
        fields = [
            "id",
            "fund",
            "fund_name",
            "parent",
            "portfolio_version",
            "active",
            "shares",
            "portfolio_shares",
            "portfolio_modifier",
            "confidence_shift_percentage",
            "template_shift_percentage",
            "version_action",
            "modify_shares",
            "start_value",
            "end_value",
            "position_value",
            "position_percentage",
            "budget",
            "budget_delta",
            "confidence_percentage",
            "previous_confidence_percentage",
            "remaining_shares",
            "has_template",
            "suggested_portfolio_shares",
            "suggested_portfolio_change",
            "suggested_portfolio_change_percent",
            "suggested_portfolio_change_value",
            "trade_window_as_of",
            "trade_window_days",
            "allocations",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "fund",
            "parent",
            "portfolio_version",
            "active",
            "start_value",
            "end_value",
            "trade_window_as_of",
            "trade_window_days",
            "previous_confidence_percentage",
            "created_at",
            "updated_at",
        ]

    def get_has_template(self, obj: FundVersion) -> bool:
        annotated = getattr(obj, "_has_template", None)
        if annotated is not None:
            return bool(annotated)
        return FundTemplate.objects.filter(derived_fund=obj.fund).exists()

    def get_trade_window_as_of(self, obj: FundVersion) -> datetime.date:
        _ = obj
        value = self.context.get("trade_window_as_of")
        if value is None:
            return default_trade_window_as_of()
        return value

    def get_trade_window_days(self, obj: FundVersion) -> int:
        _ = obj
        return int(self.context.get("trade_window_days", TRADE_WINDOW_DAYS))

    def get_remaining_shares(self, obj: FundVersion) -> int:
        return obj.remaining_shares


class PortfolioAllocationValueSerializer(serializers.ModelSerializer):
    """
    Value snapshot for one ticker on a fund version nested under
    ``portfolio_versions``.

    Purpose: dashboard and portfolio-version screens that load
    ``GET /api/v1/portfolio_versions`` need per-ticker **fund allocation
    units** (``FundVersionAllocation.shares``) alongside dollar snapshots,
    without a second ``fund_versions`` round trip.

    Assumptions: ``shares`` is read-only allocation units, not brokerage
    ``position_shares`` (see ``docs/funds.rst``). ``position_shares`` is the
    integer sum of held brokerage quantity for that ticker. Allocations are
    prefetched with tickers on ``PortfolioVersionViewSet`` querysets, and
    ``FundVersion.Prefetch.PositionValue`` prefetches holding positions, so
    serializing these fields does not add queries.
    """

    ticker_symbol = serializers.CharField(source="ticker.symbol", read_only=True)
    position_shares = serializers.IntegerField(read_only=True)
    position_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    cost_basis = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )

    class Meta:
        model = FundVersionAllocation
        fields = [
            "ticker_symbol",
            "shares",
            "position_shares",
            "start_value",
            "end_value",
            "position_value",
            "cost_basis",
        ]
        read_only_fields = fields


class PortfolioFundVersionSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    fund_name = serializers.CharField(source="fund.name", read_only=True)
    position_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    cost_basis = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    allocations = PortfolioAllocationValueSerializer(many=True, read_only=True)
    budget = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    budget_delta = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    suggested_portfolio_shares = safe_integer()
    suggested_portfolio_change = safe_integer()

    class Meta:
        model = FundVersion
        fields = [
            "id",
            "fund",
            "fund_name",
            "active",
            "portfolio_shares",
            "version_action",
            "modify_shares",
            "start_value",
            "end_value",
            "position_value",
            "cost_basis",
            "budget",
            "budget_delta",
            "suggested_portfolio_shares",
            "suggested_portfolio_change",
            "allocations",
        ]


class PortfolioVersionSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    change = safe_decimal()
    change_percent = safe_decimal()
    current_cash = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    current_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    sale_revenue = safe_decimal()
    dividend_revenue = safe_decimal()
    start_cost_basis = safe_decimal()
    current_cost_basis = safe_decimal()
    cost_basis_change = safe_decimal()
    value_change_ex_basis = safe_decimal()
    fund_versions = PortfolioFundVersionSerializer(many=True, read_only=True)

    class Meta:
        model = PortfolioVersion
        fields = [
            "id",
            "portfolio",
            "parent",
            "active",
            "started_at",
            "ended_at",
            "shares",
            "confidence_shift_percentage",
            "start_cash",
            "start_value",
            "end_cash",
            "end_value",
            "current_cash",
            "current_value",
            "change",
            "change_percent",
            "sale_revenue",
            "dividend_revenue",
            "start_cost_basis",
            "current_cost_basis",
            "cost_basis_change",
            "value_change_ex_basis",
            "version_summary",
            "committed_at",
            "fund_versions",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class PortfolioPerformancePeriodSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    total_profit = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
        allow_null=True,
    )

    class Meta:
        fields = [
            "id",
            "portfolio",
            "date",
            "sale_profit",
            "sale_interest",
            "generation_profit",
            "total_profit",
            "net_cost_basis",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class PortfolioWeekSerializer(PortfolioPerformancePeriodSerializer):
    class Meta(PortfolioPerformancePeriodSerializer.Meta):
        model = PortfolioWeek


class PortfolioMonthSerializer(PortfolioPerformancePeriodSerializer):
    class Meta(PortfolioPerformancePeriodSerializer.Meta):
        model = PortfolioMonth


class PortfolioQuarterSerializer(PortfolioPerformancePeriodSerializer):
    class Meta(PortfolioPerformancePeriodSerializer.Meta):
        model = PortfolioQuarter


class PortfolioSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    available_cash = serializers.DecimalField(
        max_digits=32,
        decimal_places=4,
        read_only=True,
    )
    position_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    cost_basis = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    total_value = serializers.DecimalField(
        max_digits=32,
        decimal_places=8,
        read_only=True,
    )
    cash_percent = safe_decimal()
    cash_shares = serializers.IntegerField(read_only=True)

    class Meta:
        model = Portfolio
        fields = [
            "id",
            "name",
            "shares",
            "confidence_shift_percentage",
            "active_version",
            "holding_accounts",
            "funds",
            "available_cash",
            "position_value",
            "cost_basis",
            "total_value",
            "cash_percent",
            "cash_shares",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class FundTemplateSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField

    class Meta:
        model = FundTemplate
        fields = [
            "id",
            "name",
            "derived_fund",
            "source_type",
            "source_fund",
            "holdings_snapshot",
            "weight_basis",
            "renormalize_mode",
            "target_invested_percent",
            "filter_rules",
            "template_shift_percentage",
            "last_targets_synced_at",
            "auto_sync_targets",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "last_targets_synced_at",
            "created_at",
            "updated_at",
        ]

    @override
    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        source_type = attrs.get(
            "source_type",
            getattr(self.instance, "source_type", None),
        )
        source_fund = attrs.get(
            "source_fund",
            getattr(self.instance, "source_fund", None),
        )
        holdings_snapshot = attrs.get(
            "holdings_snapshot",
            getattr(self.instance, "holdings_snapshot", None),
        )
        if source_type == FundTemplate.SourceType.INTERNAL_FUND and source_fund is None:
            raise serializers.ValidationError(
                {"source_fund": "Required for internal_fund templates."}
            )
        if (
            source_type == FundTemplate.SourceType.EXTERNAL_SNAPSHOT
            and holdings_snapshot is None
        ):
            raise serializers.ValidationError(
                {"holdings_snapshot": "Required for external_snapshot templates."}
            )

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            derived_fund = attrs.get(
                "derived_fund",
                getattr(self.instance, "derived_fund", None),
            )
            if derived_fund is not None and derived_fund.owner_id != user.pk:
                raise serializers.ValidationError(
                    {"derived_fund": "Fund must belong to the authenticated user."}
                )
            if source_fund is not None and source_fund.owner_id != user.pk:
                raise serializers.ValidationError(
                    {"source_fund": "Fund must belong to the authenticated user."}
                )
            if holdings_snapshot is not None and holdings_snapshot.owner_id != user.pk:
                raise serializers.ValidationError(
                    {
                        "holdings_snapshot": (
                            "Holdings snapshot must belong to the authenticated user."
                        )
                    }
                )
        return attrs


class FundHoldingsSnapshotHoldingSerializer(serializers.ModelSerializer):
    symbol = serializers.CharField(source="ticker.symbol", read_only=True)

    class Meta:
        model = FundHoldingsSnapshotHolding
        fields = [
            "id",
            "symbol",
            "weight",
        ]
        read_only_fields = fields


class FundHoldingsSnapshotHoldingWriteSerializer(serializers.Serializer):
    symbol = serializers.CharField()
    weight = serializers.DecimalField(max_digits=12, decimal_places=8)

    def validate_symbol(self, value: str) -> str:
        try:
            return normalize_snapshot_symbol(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_weight(self, value: decimal.Decimal) -> decimal.Decimal:
        if value <= 0:
            raise serializers.ValidationError("Weight must be greater than zero.")
        return value


class FundHoldingsSnapshotSerializer(serializers.ModelSerializer):
    serializer_related_field = RelatedIdField
    holdings = FundHoldingsSnapshotHoldingWriteSerializer(
        many=True,
        required=False,
        write_only=True,
    )
    holdings_rows = FundHoldingsSnapshotHoldingSerializer(
        many=True,
        read_only=True,
        source="holdings",
    )

    class Meta:
        model = FundHoldingsSnapshot
        fields = [
            "id",
            "name",
            "as_of_date",
            "holdings",
            "holdings_rows",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "holdings_rows",
            "created_at",
            "updated_at",
        ]

    @override
    @transaction.atomic
    def create(self, validated_data: dict[str, Any]) -> FundHoldingsSnapshot:
        holdings_data = validated_data.pop("holdings", None)
        snapshot = super().create(validated_data)
        if holdings_data:
            try:
                _ = replace_snapshot_holdings(snapshot, holdings_data)
            except ValueError as exc:
                raise serializers.ValidationError({"holdings": str(exc)}) from exc
        return snapshot


class FundHoldingsSnapshotImportSerializer(serializers.Serializer):
    holdings = FundHoldingsSnapshotHoldingWriteSerializer(many=True, required=False)

    @override
    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs.get("holdings"):
            raise serializers.ValidationError(
                {"holdings": "Provide a holdings array in JSON or upload a CSV file."}
            )
        return attrs
