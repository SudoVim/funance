from typing import Any, TypeVar

from django.db.models import QuerySet
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.routers import BaseRouter
from rest_framework.serializers import BaseSerializer, Serializer
from typing_extensions import override

from api.query import filter_uuid
from holdings.account import parse_and_sync_positions
from tickers.models import Ticker
from tickers.tickers import query_daily, query_info

from .models import (
    HoldingAccount,
    HoldingAccountAction,
    HoldingAccountCash,
    HoldingAccountDocument,
    HoldingAccountPosition,
)
from .serializers import (
    HoldingAccountActionSerializer,
    HoldingAccountAvailableLotSerializer,
    HoldingAccountCashSerializer,
    HoldingAccountDocumentSerializer,
    HoldingAccountGenerationSerializer,
    HoldingAccountPositionSerializer,
    HoldingAccountSaleSerializer,
    HoldingAccountSerializer,
)

S = TypeVar("S", bound=Serializer)


class HoldingAccountViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    View and edit holding accounts
    """

    serializer_class = HoldingAccountSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[HoldingAccount]:
        return (
            HoldingAccount.objects.filter(
                owner=self.request.user,
            )
            .prefetch_related(*HoldingAccount.Prefetch.AvailableCash)
            .order_by("name")
            .all()
        )

    @override
    def perform_create(self, serializer: BaseSerializer) -> None:
        serializer.save(owner=self.request.user)

    @action(detail=True, methods=["post"])
    def parse_positions(self, request: Request, pk: str | None = None) -> Response:
        """
        Enqueue a parse of this account's statement and activity documents.
        """
        account = self.get_object()
        job = parse_and_sync_positions.delay(account)
        return Response(
            {"detail": "queued", "job_id": job.id},
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=["post"])
    def update_tickers(self, request: Request, pk: str | None = None) -> Response:
        """
        Enqueue price and info refresh for tickers held in this account.
        """
        account = self.get_object()
        tickers = Ticker.objects.filter(
            holding_account_positions__holding_account=account,
        )
        queued = 0
        for ticker in tickers.iterator():
            query_info.delay(ticker)
            query_daily.delay(ticker)
            queued += 1
        return Response(
            {"detail": "queued", "tickers": queued},
            status=status.HTTP_202_ACCEPTED,
        )


class HoldingAccountDocumentViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    Upload, replace, and list brokerage documents, including Fidelity activity CSVs.
    """

    serializer_class = HoldingAccountDocumentSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @override
    def get_queryset(self) -> QuerySet[HoldingAccountDocument]:
        queryset = HoldingAccountDocument.objects.filter(
            holding_account__owner=self.request.user,
        ).order_by("order", "created_at")
        return filter_uuid(queryset, self.request, "holding_account")


class HoldingAccountCashViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    View and edit named cash balances on a holding account.
    """

    serializer_class = HoldingAccountCashSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[HoldingAccountCash]:
        queryset = HoldingAccountCash.objects.filter(
            holding_account__owner=self.request.user,
        ).order_by("name")
        return filter_uuid(queryset, self.request, "holding_account")


class HoldingAccountPositionViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Parsed brokerage positions.
    """

    serializer_class = HoldingAccountPositionSerializer
    permission_classes = [IsAuthenticated]

    @override
    def get_queryset(self) -> QuerySet[HoldingAccountPosition]:
        queryset = (
            HoldingAccountPosition.objects.filter(
                holding_account__owner=self.request.user,
            )
            .select_related("ticker", "holding_account")
            .prefetch_related("sales", "generations", "actions")
        )
        queryset = filter_uuid(queryset, self.request, "holding_account")
        queryset = filter_uuid(
            queryset,
            self.request,
            "portfolio",
            lookup="holding_account__portfolio",
        )
        ticker = self.request.query_params.get("ticker")
        if ticker:
            queryset = queryset.filter(ticker_symbol__iexact=ticker)
        if self.request.query_params.get("open") == "true":
            queryset = queryset.filter(quantity__gt=0)
        return queryset

    def _paginate_serialized(
        self,
        queryset: QuerySet[Any],
        serializer_class: type[S],
    ) -> Response:
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = serializer_class(
                page,
                many=True,
                context=self.get_serializer_context(),
            )
            return self.get_paginated_response(serializer.data)
        serializer = serializer_class(
            queryset,
            many=True,
            context=self.get_serializer_context(),
        )
        return Response(serializer.data)

    @action(detail=True, methods=["get"])
    def actions(self, request: Request, pk: str | None = None) -> Response:
        """
        Buy and sell rows for this parsed position.
        """
        position = self.get_object()
        queryset = position.actions.all()
        return self._paginate_serialized(queryset, HoldingAccountActionSerializer)

    @action(detail=True, methods=["get"])
    def sales(self, request: Request, pk: str | None = None) -> Response:
        """
        FIFO sale lots for this parsed position.
        """
        position = self.get_object()
        queryset = position.sales.all()
        return self._paginate_serialized(queryset, HoldingAccountSaleSerializer)

    @action(detail=True, methods=["get"])
    def generations(self, request: Request, pk: str | None = None) -> Response:
        """
        Dividend, cap gain, fee, and other cash events for this position.
        """
        position = self.get_object()
        queryset = position.generations.all()
        return self._paginate_serialized(queryset, HoldingAccountGenerationSerializer)

    @action(detail=True, methods=["get"])
    def available_lots(self, request: Request, pk: str | None = None) -> Response:
        """
        Open buy lots still available for FIFO sales (synced remaining_quantity).
        """
        position = self.get_object()
        queryset = position.actions.filter(
            action=HoldingAccountAction.Action.BUY,
            remaining_quantity__gt=0,
        )
        return self._paginate_serialized(queryset, HoldingAccountAvailableLotSerializer)


def register_routes(router: BaseRouter):
    router.register(
        "holding_accounts", HoldingAccountViewSet, basename="holdingaccount"
    )
    router.register(
        "holding_account_documents",
        HoldingAccountDocumentViewSet,
        basename="holdingaccountdocument",
    )
    router.register(
        "holding_account_cash",
        HoldingAccountCashViewSet,
        basename="holdingaccountcash",
    )
    router.register(
        "holding_account_positions",
        HoldingAccountPositionViewSet,
        basename="holdingaccountposition",
    )
