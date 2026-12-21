from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.routers import BaseRouter
from typing_extensions import override

from tickers.candles import (
    DailyBarsUnavailable,
    cached_candle_chart,
    parse_limit,
    parse_period,
)
from tickers.models import Ticker
from tickers.serializers import TickerSerializer


class TickerViewSet(viewsets.GenericViewSet):
    """
    Read stored daily bars as weekly, monthly, or quarterly candles.
    """

    queryset = Ticker.objects.all()
    serializer_class = TickerSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "symbol"
    lookup_value_regex = r"[^/]+"

    @override
    def get_object(self) -> Ticker:
        queryset = self.filter_queryset(self.get_queryset())
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        symbol = self.kwargs.get(lookup_url_kwarg)
        if not symbol:
            raise NotFound()
        matches = list(queryset.filter(symbol__iexact=symbol)[:2])
        if not matches:
            raise NotFound()
        ticker = next((row for row in matches if row.symbol == symbol), matches[0])
        self.check_object_permissions(self.request, ticker)
        return ticker

    @action(detail=True, methods=["get"])
    def candles(self, request: Request, symbol: str | None = None) -> Response:
        ticker = self.get_object()
        period = parse_period(request.query_params.get("period"))
        limit = parse_limit(request.query_params.get("limit"))
        try:
            payload = cached_candle_chart(ticker, period=period, limit=limit)
        except DailyBarsUnavailable as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(payload)


def register_routes(router: BaseRouter) -> None:
    router.register(r"tickers", TickerViewSet, basename="ticker")
