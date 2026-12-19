from typing import Any, cast

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.utils.html import format_html_join
from typing_extensions import override

import funds.portfolio.admin  # pyright: ignore[reportUnusedImport]
from django_helpers.admin import DHModelAdmin, DHModelTabularInline
from django_helpers.links import get_admin_list_url
from django_helpers.prefetch import prefetch
from funds.funds import (
    allocate_from_position,
    create_new_version,
    reset_portfolio_to_value,
)
from funds.models import Fund, FundVersion, FundVersionAllocation
from funds.portfolio.models import Portfolio
from funds.version_actions import (
    apply_portfolio_share_action,
    apply_version_actions,
)
from holdings.models import (
    HoldingAccountAction,
    HoldingAccountGeneration,
    HoldingAccountSale,
)
from tickers.admin_break_note import confidence_break_html
from tickers.luongo import Period


def _allocation_break(admin: Any, obj: FundVersionAllocation, period: Period) -> str:
    if not getattr(obj, "ticker_id", None):
        return "—"
    cache = getattr(admin, "_break_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        admin._break_cache = cache
    return str(
        confidence_break_html(
            obj.ticker,
            period,
            cache=cast(dict[str, Any], cache),
        )
    )


@admin.register(Fund)
class FundAdmin(DHModelAdmin[Fund]):
    list_display = (
        "name",
        "owner",
    )
    change_actions = ("create_root_version",)
    readonly_fields = (
        "active_version",
        "links",
        "action_buttons",
    )

    def links(self, obj: Fund):
        return format_html_join(
            " | ",
            "{}",
            [
                [
                    self.generate_link(
                        get_admin_list_url(
                            FundVersion,
                            {"fund__id__exact": obj.pk},
                        ),
                        "Versions",
                    )
                ],
            ],
        )

    def create_root_version(self, request: HttpRequest, pk: Any) -> HttpResponse:
        obj = self.get_object(request, pk)
        if not obj:
            self.message_user(
                request,
                "Object not found.",
                level="ERROR",
            )
            return self.redirect_referrer(request)
        return self.redirect_add_model(
            FundVersion,
            query_params={
                "fund": obj.pk,
            },
        )


class FundVersionAllocationInline(DHModelTabularInline[FundVersionAllocation]):
    model = FundVersionAllocation
    autocomplete_fields = ("ticker",)
    extra = 0
    fields = (
        "ticker",
        "weekly_confidence",
        "weekly_break",
        "monthly_confidence",
        "monthly_break",
        "quarterly_confidence",
        "quarterly_break",
        "position_confidence_percentage|percent",
        "position_value|dollars",
        "position_percentage|percent",
        "shares",
        "budget|dollars",
        "budget_delta|dollars",
        "budget_delta_shares",
        "version_action",
        "modify_shares",
    )
    readonly_fields = (
        "position_value|dollars",
        "position_percentage|percent",
        "position_confidence_percentage|percent",
        "budget|dollars",
        "budget_delta|dollars",
        "budget_delta_shares",
        "weekly_break",
        "monthly_break",
        "quarterly_break",
    )
    show_change_link = True
    _break_cache: dict[str, Any] | None = None

    @admin.display(description="Week range")
    def weekly_break(self, obj: FundVersionAllocation) -> str:
        return _allocation_break(self, obj, "weekly")

    @admin.display(description="Month range")
    def monthly_break(self, obj: FundVersionAllocation) -> str:
        return _allocation_break(self, obj, "monthly")

    @admin.display(description="Quarter range")
    def quarterly_break(self, obj: FundVersionAllocation) -> str:
        return _allocation_break(self, obj, "quarterly")

    @override
    def get_queryset(self, request: HttpRequest) -> QuerySet[FundVersionAllocation]:
        self._break_cache = {}
        return (
            super()
            .get_queryset(request)
            .prefetch_related(
                *(
                    FundVersionAllocation.Prefetch.PositionPercentage
                    | FundVersionAllocation.Prefetch.PositionValue
                )
            )
            .select_related("ticker")
            .order_by("-shares")
        )


class FundVersionChildrenInline(DHModelTabularInline[FundVersion]):
    model = FundVersion
    extra = 0
    verbose_name_plural = "children"


@admin.register(FundVersion)
class FundVersionAdmin(DHModelAdmin[FundVersion]):
    inlines = (FundVersionAllocationInline, FundVersionChildrenInline)
    fields = (
        "fund",
        "parent",
        "portfolio_version",
        "active",
        "budget|dollars",
        "budget_delta|dollars",
        "budget_delta_percent|percent",
        "share_value|dollars",
        "position_value|dollars",
        "confidence_percentage|percent",
        "remaining_shares",
        "portfolio_modifier",
        "portfolio_shares",
        "version_action",
        "modify_shares",
        "suggested_portfolio_shares|number",
        "suggested_portfolio_change|number",
        "suggested_portfolio_change_percent|percent",
        "suggested_portfolio_change_value|dollars",
        "shares",
        "confidence_shift_percentage",
        "action_buttons",
    )
    change_actions = (
        "allocate_from_positions",
        "reset_portfolio_to_value",
        "apply_portfolio_share_action",
        "apply_version_actions",
    )
    readonly_fields = (
        "parent",
        # "portfolio_version",
        "active",
        "budget|dollars",
        "budget_delta|dollars",
        "budget_delta_percent|percent",
        "share_value|dollars",
        "position_value|dollars",
        "confidence_percentage|percent",
        "remaining_shares",
        "suggested_portfolio_shares|number",
        "suggested_portfolio_change|number",
        "suggested_portfolio_change_percent|percent",
        "suggested_portfolio_change_value|dollars",
        "action_buttons",
    )

    list_display = (
        "created_at",
        "fund",
        "active",
        "shares",
        "start_value|dollars",
        "end_value|dollars",
        "change|dollars",
        "change_percent|percent",
    )

    @override
    def get_queryset(self, request: HttpRequest) -> QuerySet[FundVersion]:
        return (
            super()
            .get_queryset(request)
            .order_by("-active", "-created_at")
            .prefetch_related(
                *(
                    FundVersion.Prefetch.PositionPercentage
                    | FundVersion.Prefetch.PositionValue
                    | FundVersion.Prefetch.PortfolioValue
                    | FundVersion.Prefetch.PortfolioPercentage
                    | prefetch(
                        "portfolio_version",
                        prefetch("portfolio", Portfolio.Prefetch.AvailableCash)
                        | prefetch(
                            "fund_versions",
                            FundVersion.Prefetch.PositionValue
                            | FundVersion.Prefetch.PositionPercentage,
                        ),
                    )
                )
            )
        )

    @override
    def get_readonly_fields(
        self, request: HttpRequest, obj: FundVersion | None = None
    ) -> tuple[str, ...]:
        readonly_fields = super().get_readonly_fields(request, obj)
        if obj is None:
            return tuple(readonly_fields)
        return tuple(readonly_fields) + ("fund",)

    def remaining_shares(self, obj: FundVersion) -> int:
        allocated_shares = sum(a.shares for a in obj.allocations.all())
        return obj.shares - allocated_shares

    def allocate_from_positions(self, request: HttpRequest, pk: Any) -> HttpResponse:
        obj = self.get_object(request, pk)
        if not obj:
            self.message_user(
                request,
                "Object not found.",
                level="ERROR",
            )
            return self.redirect_referrer(request)
        allocate_from_position(obj)
        return self.redirect_referrer(request)

    def create_new_version(self, request: HttpRequest, pk: Any) -> HttpResponse:
        obj = self.get_object(request, pk)
        if not obj:
            self.message_user(
                request,
                "Object not found.",
                level="ERROR",
            )
            return self.redirect_referrer(request)
        return self.redirect_change_model(
            create_new_version(obj),
        )

    def reset_portfolio_to_value(self, request: HttpRequest, pk: Any) -> HttpResponse:
        obj = self.get_object(request, pk)
        if not obj:
            self.message_user(
                request,
                "Object not found.",
                level="ERROR",
            )
            return self.redirect_referrer(request)
        reset_portfolio_to_value(obj)
        return self.redirect_referrer(request)

    def apply_portfolio_share_action(
        self, request: HttpRequest, pk: Any
    ) -> HttpResponse:
        obj = self.get_object(request, pk)
        if not obj:
            self.message_user(
                request,
                "Object not found.",
                level="ERROR",
            )
            return self.redirect_referrer(request)
        apply_portfolio_share_action(obj)
        return self.redirect_referrer(request)

    def apply_version_actions(self, request: HttpRequest, pk: Any) -> HttpResponse:
        obj = self.get_object(request, pk)
        if not obj:
            self.message_user(
                request,
                "Object not found.",
                level="ERROR",
            )
            return self.redirect_referrer(request)
        apply_version_actions(obj)
        return self.redirect_referrer(request)

    @override
    def save_model(
        self, request: HttpRequest, obj: FundVersion, form: Any, change: Any
    ):
        super().save_model(request, obj, form, change)
        if "active" in form.changed_data and obj.active:
            _ = obj.fund.versions.exclude(pk=obj.pk).update(
                active=False,
            )
            obj.fund.active_version = obj  # pyright: ignore[reportAttributeAccessIssue]
            obj.fund.save()


@admin.register(FundVersionAllocation)
class FundVersionAllocationAdmin(DHModelAdmin[FundVersionAllocation]):
    fields = (
        "version",
        "ticker",
        "weekly_confidence",
        "weekly_break",
        "monthly_confidence",
        "monthly_break",
        "quarterly_confidence",
        "quarterly_break",
        "shares",
        "start_value",
        "end_value",
        "version_action",
        "modify_shares",
        "position_value|dollars",
        "position_percentage|percent",
        "position_confidence_percentage|percent",
        "budget|dollars",
        "budget_delta|dollars",
        "budget_delta_shares",
        "start_value|dollars",
        "end_value|dollars",
        "latest_sale_date",
        "links",
    )
    readonly_fields = (
        "version",
        "ticker",
        "weekly_break",
        "monthly_break",
        "quarterly_break",
        "position_value|dollars",
        "position_percentage|percent",
        "position_confidence_percentage|percent",
        "budget|dollars",
        "budget_delta|dollars",
        "budget_delta_shares",
        "start_value|dollars",
        "end_value|dollars",
        "latest_sale_date",
        "links",
    )
    _break_cache: dict[str, Any] | None = None

    @admin.display(description="Week range")
    def weekly_break(self, obj: FundVersionAllocation) -> str:
        return _allocation_break(self, obj, "weekly")

    @admin.display(description="Month range")
    def monthly_break(self, obj: FundVersionAllocation) -> str:
        return _allocation_break(self, obj, "monthly")

    @admin.display(description="Quarter range")
    def quarterly_break(self, obj: FundVersionAllocation) -> str:
        return _allocation_break(self, obj, "quarterly")

    @override
    def get_queryset(self, request: HttpRequest) -> QuerySet[FundVersionAllocation]:
        self._break_cache = {}
        return super().get_queryset(request).select_related("ticker")

    def links(self, obj: FundVersionAllocation) -> str:
        return format_html_join(
            " | ",
            "{}",
            [
                [
                    self.generate_link(
                        get_admin_list_url(
                            HoldingAccountAction,
                            {"position__ticker__symbol": obj.ticker.pk},
                        ),
                        "Actions",
                    )
                ],
                [
                    self.generate_link(
                        get_admin_list_url(
                            HoldingAccountAction,
                            {
                                "position__ticker__symbol": obj.ticker.pk,
                                "has_remaining_quantity__exact": "1",
                                "o": "1",
                            },
                        ),
                        "Available",
                    )
                ],
                [
                    self.generate_link(
                        get_admin_list_url(
                            HoldingAccountSale,
                            {"position__ticker__symbol": obj.ticker.pk},
                        ),
                        "Sales",
                    )
                ],
                [
                    self.generate_link(
                        get_admin_list_url(
                            HoldingAccountGeneration,
                            {"position__ticker__symbol": obj.ticker.pk},
                        ),
                        "Generations",
                    )
                ],
            ],
        )
