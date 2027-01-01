import datetime
from collections.abc import Callable

from django.db.models import Exists, OuterRef, QuerySet
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.routers import BaseRouter
from rest_framework.serializers import BaseSerializer
from typing_extensions import override

from api.query import filter_bool, filter_uuid
from django_helpers.prefetch import prefetch
from funds.drift import parse_absolute_band_pct, parse_basis, portfolio_drift
from funds.fund_templates import (
    advance_fund_template_dca,
    sync_fund_template_targets,
    sync_fund_template_targets_for_version,
)
from funds.funds import allocate_from_position, reset_portfolio_to_value
from funds.holdings_snapshot_import import (
    HoldingsImportRow,
    parse_holdings_csv,
    replace_snapshot_holdings,
)
from funds.models import (
    Fund,
    FundHoldingsSnapshot,
    FundTemplate,
    FundVersion,
    FundVersionAllocation,
)
from funds.portfolio.available_interest import portfolio_interest, ticker_interest
from funds.portfolio.fund_activity import fund_activity as fund_activity_payload
from funds.portfolio.models import (
    Portfolio,
    PortfolioMonth,
    PortfolioQuarter,
    PortfolioVersion,
    PortfolioWeek,
)
from funds.portfolio.performance import sync_performance
from funds.portfolio.portfolio import (
    commit_version,
    create_new_versions,
    planning_writes_allowed,
    update_tickers,
)
from funds.portfolio.recent_activity import (
    FundMissingError,
    portfolio_recent_activity,
)
from funds.portfolio.version_activity import (
    fund_in_portfolio_version,
    portfolio_version_activity,
)
from funds.portfolio.version_figures import attach_cost_books
from funds.previous_confidence import previous_confidence_serializer_context
from funds.shopping_list import PREFETCH as SHOPPING_LIST_PREFETCH
from funds.shopping_list import parse_threshold, save_shopping_list_check
from funds.shopping_list import shopping_list as shopping_list_payload
from funds.version_actions import (
    AllocationActionOverride,
    apply_portfolio_share_action,
    apply_version_actions,
    preview_version_actions,
)
from holdings.trade_window import (
    parse_as_of,
    trade_window_serializer_context,
)

from .serializers import (
    FundHoldingsSnapshotImportSerializer,
    FundHoldingsSnapshotSerializer,
    FundSerializer,
    FundTemplateSerializer,
    FundVersionAllocationHistorySerializer,
    FundVersionAllocationSerializer,
    FundVersionSerializer,
    PortfolioMonthSerializer,
    PortfolioQuarterSerializer,
    PortfolioSerializer,
    PortfolioVersionSerializer,
    PortfolioWeekSerializer,
    PreviewVersionActionsRequestSerializer,
    PreviewVersionActionsResponseSerializer,
    ShoppingListCheckRequestSerializer,
)

PLANNING_LOCKED_DETAIL = (
    "Cannot change planning while the active portfolio version is committed."
)
CLOSED_FUND_VERSION_APPLY_DETAIL = "Cannot apply an action on a closed fund version."


def _planning_locked_response() -> Response:
    return Response(
        {"detail": PLANNING_LOCKED_DETAIL},
        status=status.HTTP_400_BAD_REQUEST,
    )


def _planning_locked_for_fund_version(fund_version: FundVersion) -> bool:
    portfolio = fund_version.fund.portfolio
    if portfolio is None:
        return False
    return not planning_writes_allowed(portfolio)


class FundViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    View and edit funds
    """

    serializer_class = FundSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[Fund]:
        queryset = (
            Fund.objects.filter(owner=self.request.user)
            .select_related(
                "active_version",
                "active_version__portfolio_version",
                "portfolio",
            )
            .prefetch_related(*Fund.Prefetch.PositionValue)
            .order_by("name")
        )
        return filter_uuid(queryset, self.request, "portfolio")

    @override
    def perform_create(self, serializer: BaseSerializer) -> None:
        serializer.save(owner=self.request.user)


class FundVersionViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    Read a fund version, edit its share action, and apply that action.
    """

    serializer_class = FundVersionSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[FundVersion]:
        template_for_fund = FundTemplate.objects.filter(
            derived_fund_id=OuterRef("fund_id")
        )
        queryset = (
            FundVersion.objects.filter(fund__owner=self.request.user)
            .annotate(_has_template=Exists(template_for_fund))
            .select_related(
                "fund",
                "fund__portfolio",
                "portfolio_version",
                "portfolio_version__portfolio",
                "portfolio_version__parent",
            )
            .prefetch_related(
                *(
                    FundVersion.Prefetch.PositionPercentage
                    | FundVersion.Prefetch.PositionValue
                    | FundVersion.Prefetch.PortfolioValue
                    | FundVersion.Prefetch.PortfolioPercentage
                    | prefetch(
                        "portfolio_version",
                        prefetch(
                            "portfolio",
                            Portfolio.Prefetch.AvailableCash,
                        )
                        | prefetch(
                            "fund_versions",
                            FundVersion.Prefetch.PositionValue
                            | FundVersion.Prefetch.PositionPercentage,
                        ),
                    )
                )
            )
            .order_by("-active", "-created_at")
        )
        queryset = filter_uuid(queryset, self.request, "fund")
        queryset = filter_uuid(queryset, self.request, "portfolio_version")
        return filter_bool(queryset, self.request, "active")

    def _fund_version_read_context(
        self,
        request: Request,
        fund_versions: list[FundVersion] | QuerySet[FundVersion],
    ) -> dict[str, object]:
        context = self.get_serializer_context()
        as_of = _parse_trade_window_as_of(request)
        context.update(
            trade_window_serializer_context(
                as_of,
                _portfolio_ids_from_fund_versions(fund_versions),
            )
        )
        context.update(
            previous_confidence_serializer_context(
                fund_versions=fund_versions,
                owner=self.request.user,
            )
        )
        return context

    @override
    def retrieve(self, request: Request, *args: object, **kwargs: object) -> Response:
        instance = self.get_object()
        context = self._fund_version_read_context(request, [instance])
        serializer = self.get_serializer(instance, context=context)
        return Response(serializer.data)

    @override
    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            context = self._fund_version_read_context(request, page)
            serializer = self.get_serializer(page, many=True, context=context)
            return self.get_paginated_response(serializer.data)

        fund_versions = list(queryset)
        context = self._fund_version_read_context(request, fund_versions)
        serializer = self.get_serializer(fund_versions, many=True, context=context)
        return Response(serializer.data)

    @override
    def update(self, request: Request, *args: object, **kwargs: object) -> Response:
        fund_version = self.get_object()
        if not fund_version.active:
            return Response(
                {"detail": "Cannot update a closed fund version."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _planning_locked_for_fund_version(fund_version):
            return _planning_locked_response()
        response = super().update(request, *args, **kwargs)
        if response.status_code == status.HTTP_200_OK:
            instance = self.get_object()
            context = self._fund_version_read_context(request, [instance])
            serializer = self.get_serializer(instance, context=context)
            return Response(serializer.data)
        return response

    def _apply(
        self, request: Request, action: Callable[[FundVersion], None]
    ) -> Response:
        fund_version = self.get_object()
        if not fund_version.active:
            return Response(
                {"detail": CLOSED_FUND_VERSION_APPLY_DETAIL},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _planning_locked_for_fund_version(fund_version):
            return _planning_locked_response()
        try:
            action(fund_version)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (AssertionError, ZeroDivisionError) as exc:
            detail = str(exc) or "Cannot apply this action."
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        fund_version = self.get_queryset().get(pk=fund_version.pk)
        context = self._fund_version_read_context(request, [fund_version])
        return Response(self.get_serializer(fund_version, context=context).data)

    @action(detail=True, methods=["post"])
    def apply_portfolio_share_action(
        self, request: Request, pk: str | None = None
    ) -> Response:
        return self._apply(request, apply_portfolio_share_action)

    @action(detail=True, methods=["post"])
    def apply_version_actions(
        self, request: Request, pk: str | None = None
    ) -> Response:
        return self._apply(request, apply_version_actions)

    @action(detail=True, methods=["post"])
    def preview_version_actions(
        self, request: Request, pk: str | None = None
    ) -> Response:
        fund_version = self.get_object()
        if not fund_version.active:
            return Response(
                {
                    "detail": (
                        "Cannot preview version actions on a closed fund version."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _planning_locked_for_fund_version(fund_version):
            return _planning_locked_response()
        serializer = PreviewVersionActionsRequestSerializer(data=request.data)
        _ = serializer.is_valid(raise_exception=True)
        overrides = [
            AllocationActionOverride(
                id=row["id"],
                version_action=row.get("version_action"),
                modify_shares=row.get("modify_shares"),
            )
            for row in serializer.validated_data.get("allocations", [])
        ]
        try:
            preview = preview_version_actions(fund_version, overrides)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except (AssertionError, ZeroDivisionError) as exc:
            detail = str(exc) or "Cannot preview this action."
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
        return Response(PreviewVersionActionsResponseSerializer(preview).data)

    @action(detail=True, methods=["post"])
    def allocate_from_positions(
        self, request: Request, pk: str | None = None
    ) -> Response:
        return self._apply(request, allocate_from_position)

    @action(detail=True, methods=["post"])
    def reset_portfolio_to_value(
        self, request: Request, pk: str | None = None
    ) -> Response:
        return self._apply(request, reset_portfolio_to_value)

    @action(detail=True, methods=["post"])
    def sync_template_targets(
        self, request: Request, pk: str | None = None
    ) -> Response:
        fund_version = self.get_object()
        if not fund_version.active:
            return Response(
                {"detail": CLOSED_FUND_VERSION_APPLY_DETAIL},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            _ = sync_fund_template_targets_for_version(fund_version)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        fund_version = self.get_queryset().get(pk=fund_version.pk)
        context = self._fund_version_read_context(request, [fund_version])
        return Response(self.get_serializer(fund_version, context=context).data)

    @action(detail=True, methods=["post"])
    def advance_template_dca(self, request: Request, pk: str | None = None) -> Response:
        return self._apply(request, advance_fund_template_dca)


class FundTemplateViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = FundTemplateSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[FundTemplate]:
        return FundTemplate.objects.filter(owner=self.request.user).select_related(
            "derived_fund",
            "source_fund",
            "holdings_snapshot",
        )

    @override
    def perform_create(self, serializer: BaseSerializer) -> None:
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=["post"])
    def sync_targets(self, request: Request, pk: str | None = None) -> Response:
        template = self.get_object()
        try:
            _ = sync_fund_template_targets(template)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        template.refresh_from_db()
        return Response(self.get_serializer(template).data)


class FundHoldingsSnapshotViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = FundHoldingsSnapshotSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    @override
    def get_queryset(self) -> QuerySet[FundHoldingsSnapshot]:
        return (
            FundHoldingsSnapshot.objects.filter(
                owner=self.request.user,
            )
            .prefetch_related("holdings__ticker")
            .order_by("-as_of_date", "name")
        )

    @override
    def perform_create(self, serializer: BaseSerializer) -> None:
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=["post"], url_path="import_holdings")
    def import_holdings(self, request: Request, pk: str | None = None) -> Response:
        snapshot = self.get_object()
        rows: list[HoldingsImportRow]
        uploaded = request.FILES.get("file")
        if uploaded is not None:
            raw_bytes = uploaded.read()
            if not isinstance(raw_bytes, (bytes, bytearray)):
                raw_bytes = bytes(str(raw_bytes), encoding="utf-8")
            try:
                text = bytes(raw_bytes).decode("utf-8-sig")
            except UnicodeDecodeError:
                return Response(
                    {"detail": "CSV file must be UTF-8."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                rows = parse_holdings_csv(text)
            except ValueError as exc:
                return Response(
                    {"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST
                )
        else:
            body = FundHoldingsSnapshotImportSerializer(data=request.data)
            if not body.is_valid():
                return Response(body.errors, status=status.HTTP_400_BAD_REQUEST)
            rows = body.validated_data["holdings"]
        try:
            _ = replace_snapshot_holdings(snapshot, rows)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(snapshot)
        return Response(serializer.data)


def _allocation_history_request(request: Request) -> bool:
    return bool(request.query_params.get("fund") or request.query_params.get("ticker"))


def _parse_trade_window_as_of(request: Request) -> datetime.date:
    try:
        return parse_as_of(request.query_params.get("as_of"))
    except ValueError as exc:
        raise ValidationError({"as_of": "Use YYYY-MM-DD."}) from exc


def _portfolio_ids_from_fund_versions(
    fund_versions: list[FundVersion] | QuerySet[FundVersion],
) -> set[object]:
    return {
        version.fund.portfolio.pk
        for version in fund_versions
        if version.fund.portfolio is not None
    }


def _portfolio_ids_from_allocations(
    allocations: list[FundVersionAllocation] | QuerySet[FundVersionAllocation],
) -> set[object]:
    return {
        allocation.version.fund.portfolio.pk
        for allocation in allocations
        if allocation.version.fund.portfolio is not None
    }


class FundVersionAllocationViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Edit confidence and share actions for one fund position, or remove
    that position from an active fund version.
    """

    serializer_class = FundVersionAllocationSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_serializer_class(self) -> type[BaseSerializer]:
        if self.action == "list" and _allocation_history_request(self.request):
            return FundVersionAllocationHistorySerializer
        return FundVersionAllocationSerializer

    @override
    def get_queryset(self) -> QuerySet[FundVersionAllocation]:
        queryset = FundVersionAllocation.objects.filter(
            version__fund__owner=self.request.user
        )
        if self.action == "list" and _allocation_history_request(self.request):
            queryset = queryset.select_related(
                "ticker",
                "version",
                "version__fund",
                "version__portfolio_version",
            ).order_by(
                "version__portfolio_version__started_at",
                "version__created_at",
                "created_at",
            )
        else:
            queryset = (
                queryset.select_related(
                    "ticker",
                    "version",
                    "version__fund__portfolio",
                    "version__portfolio_version",
                    "version__portfolio_version__parent",
                )
                .prefetch_related(*FundVersionAllocation.Prefetch.PositionValue)
                .order_by("-shares")
            )
        queryset = filter_uuid(queryset, self.request, "version")
        queryset = filter_uuid(queryset, self.request, "fund", lookup="version__fund")
        ticker = self.request.query_params.get("ticker")
        if ticker:
            queryset = queryset.filter(ticker__symbol__iexact=ticker)
        return queryset

    def _allocation_trade_window_context(
        self,
        request: Request,
        allocations: list[FundVersionAllocation] | QuerySet[FundVersionAllocation],
    ) -> dict[str, object]:
        context = self.get_serializer_context()
        as_of = _parse_trade_window_as_of(request)
        context.update(
            trade_window_serializer_context(
                as_of,
                _portfolio_ids_from_allocations(allocations),
            )
        )
        context.update(
            previous_confidence_serializer_context(
                allocations=allocations,
                owner=self.request.user,
            )
        )
        return context

    @override
    def retrieve(self, request: Request, *args: object, **kwargs: object) -> Response:
        if _allocation_history_request(request):
            return super().retrieve(request, *args, **kwargs)
        instance = self.get_object()
        context = self._allocation_trade_window_context(request, [instance])
        serializer = self.get_serializer(instance, context=context)
        return Response(serializer.data)

    @override
    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        if _allocation_history_request(request):
            return super().list(request, *args, **kwargs)

        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            context = self._allocation_trade_window_context(request, page)
            serializer = self.get_serializer(page, many=True, context=context)
            return self.get_paginated_response(serializer.data)

        context = self._allocation_trade_window_context(request, queryset)
        serializer = self.get_serializer(queryset, many=True, context=context)
        return Response(serializer.data)

    @override
    def update(self, request: Request, *args: object, **kwargs: object) -> Response:
        allocation = self.get_object()
        if not allocation.version.active:
            return Response(
                {"detail": ("Cannot update an allocation on a closed fund version.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _planning_locked_for_fund_version(allocation.version):
            return _planning_locked_response()
        response = super().update(request, *args, **kwargs)
        if response.status_code == status.HTTP_200_OK:
            allocation = self.get_object()
            context = self._allocation_trade_window_context(request, [allocation])
            serializer = self.get_serializer(allocation, context=context)
            return Response(serializer.data)
        return response

    @override
    def destroy(self, request: Request, *args: object, **kwargs: object) -> Response:
        allocation = self.get_object()
        if not allocation.version.active:
            return Response(
                {"detail": ("Cannot delete an allocation on a closed fund version.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _planning_locked_for_fund_version(allocation.version):
            return _planning_locked_response()
        return super().destroy(request, *args, **kwargs)


class PortfolioViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Read portfolios and run the weekly portfolio actions.
    """

    serializer_class = PortfolioSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[Portfolio]:
        queryset = Portfolio.objects.filter(owner=self.request.user)
        if self.action in ("shopping_list", "drift"):
            return (
                queryset.select_related("active_version")
                .prefetch_related(*SHOPPING_LIST_PREFETCH)
                .order_by("name")
            )
        return queryset.prefetch_related(
            *(
                Portfolio.Prefetch.AvailableCash
                | Portfolio.Prefetch.PositionValue
                | prefetch("holding_accounts")
                | prefetch("funds")
            )
        ).order_by("name")

    @action(detail=True, methods=["post"])
    def update_tickers(self, request: Request, pk: str | None = None) -> Response:
        portfolio = self.get_object()
        update_tickers(portfolio)
        return Response({"detail": "queued"}, status=status.HTTP_202_ACCEPTED)

    @action(detail=True, methods=["post"])
    def sync_performance(self, request: Request, pk: str | None = None) -> Response:
        portfolio = self.get_object()
        job = sync_performance.delay(portfolio)
        return Response(
            {"detail": "queued", "job_id": job.id},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=["post"])
    def create_new_versions(self, request: Request, pk: str | None = None) -> Response:
        portfolio = self.get_object()
        version = create_new_versions(portfolio)
        version = (
            PortfolioVersion.objects.filter(pk=version.pk)
            .prefetch_related(
                *(
                    prefetch("portfolio", Portfolio.Prefetch.AvailableCash)
                    | prefetch(
                        "fund_versions",
                        FundVersion.Prefetch.PositionValue
                        | FundVersion.Prefetch.PositionPercentage,
                    )
                    | prefetch("fund_versions", "fund")
                )
            )
            .get()
        )
        serializer = PortfolioVersionSerializer(
            version,
            context=self.get_serializer_context(),
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def drift(self, request: Request, pk: str | None = None) -> Response:
        """
        Per-ticker template, planning, and holding weights with pairwise drift.
        """
        try:
            basis = parse_basis(request.query_params.get("basis"))
        except ValueError as exc:
            raise ValidationError({"basis": str(exc)}) from None
        try:
            absolute_band_pct = parse_absolute_band_pct(
                request.query_params.get("absolute_band_pct")
            )
        except ValueError as exc:
            raise ValidationError({"absolute_band_pct": str(exc)}) from None
        try:
            as_of = parse_as_of(request.query_params.get("as_of"))
        except ValueError as exc:
            raise ValidationError({"as_of": "Use YYYY-MM-DD."}) from exc
        return Response(
            portfolio_drift(
                self.get_object(),
                basis=basis,
                absolute_band_pct=absolute_band_pct,
                as_of=as_of,
            )
        )

    @action(detail=True, methods=["get"])
    def shopping_list(self, request: Request, pk: str | None = None) -> Response:
        """
        Whole-share buys and sells that move holdings toward active
        allocation budgets.
        """
        try:
            threshold = parse_threshold(request.query_params.get("threshold"))
        except ValueError as exc:
            raise ValidationError({"threshold": str(exc)}) from None
        reference_as_of = _parse_trade_window_as_of(request)
        return Response(
            shopping_list_payload(
                self.get_object(),
                threshold,
                reference_as_of=reference_as_of,
            )
        )

    @action(detail=True, methods=["put"], url_path="shopping_list/checks")
    def shopping_list_checks(self, request: Request, pk: str | None = None) -> Response:
        """
        Save whether one shopping-list ticker and side is checked.
        """
        portfolio = self.get_object()
        serializer = ShoppingListCheckRequestSerializer(data=request.data)
        _ = serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        active_version = portfolio.active_version
        if active_version is None or data["portfolio_version"] != active_version.pk:
            raise ValidationError(
                {
                    "portfolio_version": (
                        "Must be the portfolio's current active version."
                    )
                }
            )
        if not planning_writes_allowed(portfolio):
            return _planning_locked_response()
        return Response(
            save_shopping_list_check(
                active_version,
                data["ticker"],
                data["side"],
                data["checked"],
            )
        )

    @action(detail=True, methods=["get"], url_path="available_interest")
    def available_interest(self, request: Request, pk: str | None = None) -> Response:
        """
        Value-weighted interest of lots that are still held, for the portfolio
        and for each fund's current tickers.
        """
        return Response(portfolio_interest(self.get_object()))

    @action(detail=True, methods=["get"], url_path="recent_activity")
    def recent_activity(self, request: Request, pk: str | None = None) -> Response:
        """
        Structured brokerage actions, FIFO sales, and generations for the
        backward trade window (30 days through as_of).
        """
        portfolio = self.get_object()
        as_of = _parse_trade_window_as_of(request)
        fund_id = request.query_params.get("fund")
        ticker = request.query_params.get("ticker")
        try:
            payload = portfolio_recent_activity(
                portfolio,
                as_of=as_of,
                fund_id=fund_id,
                ticker=ticker,
            )
        except FundMissingError as exc:
            raise NotFound() from exc
        return Response(payload)

    @action(
        detail=True,
        methods=["get"],
        url_path=r"funds/(?P<fund_id>[^/.]+)/activity",
    )
    def fund_activity(
        self,
        request: Request,
        pk: str | None = None,
        fund_id: str | None = None,
    ) -> Response:
        """
        Lifetime purchases, sales, and dividends for one fund's current tickers.
        """
        if fund_id is None:
            raise NotFound()
        activity = fund_activity_payload(self.get_object(), fund_id)
        if activity is None:
            raise NotFound()
        return Response(activity)

    @action(
        detail=True,
        methods=["get"],
        url_path=r"funds/(?P<fund_id>[^/.]+)/tickers/(?P<symbol>[^/]+)/activity",
    )
    def ticker_activity(
        self,
        request: Request,
        pk: str | None = None,
        fund_id: str | None = None,
        symbol: str | None = None,
    ) -> Response:
        """
        Lifetime purchases, sales, and dividends for one ticker in one fund.
        """
        if fund_id is None or symbol is None:
            raise NotFound()
        activity = fund_activity_payload(self.get_object(), fund_id, symbol)
        if activity is None:
            raise NotFound()
        return Response(activity)

    @action(
        detail=True,
        methods=["get"],
        url_path=r"funds/(?P<fund_id>[^/.]+)/tickers/(?P<symbol>[^/]+)/available_interest",
    )
    def ticker_available_interest(
        self,
        request: Request,
        pk: str | None = None,
        fund_id: str | None = None,
        symbol: str | None = None,
    ) -> Response:
        """
        Open-lot yield for one ticker in one fund.
        """
        if fund_id is None or symbol is None:
            raise NotFound()
        interest = ticker_interest(self.get_object(), fund_id, symbol)
        if interest is None:
            raise NotFound()
        return Response(interest)


class PortfolioVersionViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Portfolio versions, including the previous version's results.
    """

    serializer_class = PortfolioVersionSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[PortfolioVersion]:
        queryset = (
            PortfolioVersion.objects.filter(portfolio__owner=self.request.user)
            .select_related("portfolio", "parent")
            .prefetch_related(
                *(
                    prefetch("portfolio", Portfolio.Prefetch.AvailableCash)
                    | prefetch(
                        "fund_versions",
                        FundVersion.Prefetch.PositionValue
                        | FundVersion.Prefetch.PositionPercentage,
                    )
                    | prefetch("fund_versions", "fund")
                )
            )
        )
        queryset = filter_uuid(queryset, self.request, "portfolio")
        return filter_bool(queryset, self.request, "active")

    @override
    def list(self, request: Request, *args: object, **kwargs: object) -> Response:
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            attach_cost_books(page)
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        versions = list(queryset)
        attach_cost_books(versions)
        serializer = self.get_serializer(versions, many=True)
        return Response(serializer.data)

    @override
    def retrieve(self, request: Request, *args: object, **kwargs: object) -> Response:
        instance = self.get_object()
        attach_cost_books([instance])
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=["post"])
    def commit(self, request: Request, pk: str | None = None) -> Response:
        version = self.get_object()
        portfolio = version.portfolio
        active = portfolio.active_version
        if active is None or active.pk != version.pk:
            return Response(
                {"detail": "Only the portfolio's active version can be committed."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _ = commit_version(version)
        version.refresh_from_db()
        attach_cost_books([version])
        serializer = self.get_serializer(version)
        return Response(serializer.data)

    @action(detail=True, methods=["get"])
    def activity(self, request: Request, pk: str | None = None) -> Response:
        """
        Structured brokerage actions, FIFO sales, and generations for this
        version's date window.
        """
        version = self.get_object()
        fund_id = request.query_params.get("fund")
        ticker = request.query_params.get("ticker")
        if fund_id is not None and not fund_in_portfolio_version(version, fund_id):
            raise NotFound()
        return Response(
            portfolio_version_activity(
                version,
                fund_id=fund_id,
                ticker=ticker,
            )
        )


class PortfolioWeekViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Weekly portfolio performance.
    """

    serializer_class = PortfolioWeekSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[PortfolioWeek]:
        queryset = PortfolioWeek.objects.filter(
            portfolio__owner=self.request.user,
        ).select_related("portfolio")
        return filter_uuid(queryset, self.request, "portfolio")


class PortfolioMonthViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Monthly portfolio performance.
    """

    serializer_class = PortfolioMonthSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[PortfolioMonth]:
        queryset = PortfolioMonth.objects.filter(
            portfolio__owner=self.request.user,
        ).select_related("portfolio")
        return filter_uuid(queryset, self.request, "portfolio")


class PortfolioQuarterViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Quarterly portfolio performance.
    """

    serializer_class = PortfolioQuarterSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[PortfolioQuarter]:
        queryset = PortfolioQuarter.objects.filter(
            portfolio__owner=self.request.user,
        ).select_related("portfolio")
        return filter_uuid(queryset, self.request, "portfolio")


def register_routes(router: BaseRouter):
    router.register(r"funds", FundViewSet, basename="fund")
    router.register(r"fund_templates", FundTemplateViewSet, basename="fundtemplate")
    router.register(
        r"fund_holdings_snapshots",
        FundHoldingsSnapshotViewSet,
        basename="fundholdingssnapshot",
    )
    router.register(r"fund_versions", FundVersionViewSet, basename="fundversion")
    router.register(
        r"fund_version_allocations",
        FundVersionAllocationViewSet,
        basename="fundversionallocation",
    )
    router.register(r"portfolios", PortfolioViewSet, basename="portfolio")
    router.register(
        r"portfolio_versions",
        PortfolioVersionViewSet,
        basename="portfolioversion",
    )
    router.register(r"portfolio_weeks", PortfolioWeekViewSet, basename="portfolioweek")
    router.register(
        r"portfolio_months", PortfolioMonthViewSet, basename="portfoliomonth"
    )
    router.register(
        r"portfolio_quarters", PortfolioQuarterViewSet, basename="portfolioquarter"
    )
