from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.routers import BaseRouter

from tickers.candles import (
    DailyBarsUnavailable,
    candle_chart,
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
    lookup_value_regex = r"[^/.]+"

    @action(detail=True, methods=["get"])
    def candles(self, request: Request, symbol: str | None = None) -> Response:
        ticker = self.get_object()
        period = parse_period(request.query_params.get("period"))
        limit = parse_limit(request.query_params.get("limit"))
        try:
            payload = candle_chart(ticker, period=period, limit=limit)
        except DailyBarsUnavailable as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(payload)


def register_routes(router: BaseRouter) -> None:
    router.register(r"tickers", TickerViewSet, basename="ticker")
