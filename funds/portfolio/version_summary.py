import datetime
import json
from decimal import Decimal
from typing import Any, cast

import requests
from django.conf import settings
from django.db.models import QuerySet
from django_rq import job

from funds.models import FundVersion, FundVersionAllocation
from funds.portfolio.models import PortfolioVersion
from holdings.models import HoldingAccountAction, HoldingAccountGeneration


def _decimal_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value)


def _version_date_bounds(
    version: PortfolioVersion,
) -> tuple[datetime.date | None, datetime.date | None]:
    start = version.started_at.date() if version.started_at is not None else None
    end = version.ended_at.date() if version.ended_at is not None else None
    return start, end


def _actions_during_version(
    version: PortfolioVersion,
    *,
    window_end: datetime.date | None | object = ...,
) -> QuerySet[HoldingAccountAction]:
    start, end = _version_date_bounds(version)
    if window_end is not ...:
        end = cast(datetime.date | None, window_end)
    actions = HoldingAccountAction.objects.filter(
        position__holding_account__portfolio=version.portfolio,
    ).select_related("position")
    if start is not None:
        actions = actions.filter(purchased_on__gte=start)
    if end is not None:
        actions = actions.filter(purchased_on__lte=end)
    return actions.order_by("purchased_on", "action")


def _generations_during_version(
    version: PortfolioVersion,
    *,
    window_end: datetime.date | None | object = ...,
) -> QuerySet[HoldingAccountGeneration]:
    start, end = _version_date_bounds(version)
    if window_end is not ...:
        end = cast(datetime.date | None, window_end)
    generations = HoldingAccountGeneration.objects.filter(
        position__holding_account__portfolio=version.portfolio,
    ).select_related("position")
    if start is not None:
        generations = generations.filter(date__gte=start)
    if end is not None:
        generations = generations.filter(date__lte=end)
    return generations.order_by("date", "event")


def _funds_by_ticker(version: PortfolioVersion) -> dict[str, list[str]]:
    funds_by_ticker: dict[str, list[str]] = {}
    allocations = FundVersionAllocation.objects.filter(
        version__portfolio_version=version,
    ).select_related("version__fund", "ticker")
    for allocation in allocations:
        names = funds_by_ticker.setdefault(allocation.ticker.symbol, [])
        name = allocation.version.fund.name
        if name not in names:
            names.append(name)
    for names in funds_by_ticker.values():
        names.sort()
    return funds_by_ticker


def _action_rows(
    version: PortfolioVersion,
    funds_by_ticker: dict[str, list[str]],
    *,
    window_end: datetime.date | None | object = ...,
) -> tuple[list[dict[str, Any]], Decimal, Decimal]:
    rows: list[dict[str, Any]] = []
    buy_total = Decimal("0")
    sell_total = Decimal("0")
    for action in _actions_during_version(version, window_end=window_end):
        notional = action.quantity * action.price
        if action.action == HoldingAccountAction.Action.BUY:
            buy_total += notional
        elif action.action == HoldingAccountAction.Action.SELL:
            sell_total += notional
        symbol = action.position.ticker_symbol
        rows.append(
            {
                "ticker": symbol,
                "date": action.purchased_on.isoformat(),
                "action": action.action,
                "quantity": _decimal_str(action.quantity),
                "price": _decimal_str(action.price),
                "notional": _decimal_str(notional),
                "funds": funds_by_ticker.get(symbol, []),
            }
        )
    return rows, buy_total, sell_total


def _generation_rows(
    version: PortfolioVersion,
    funds_by_ticker: dict[str, list[str]],
    *,
    window_end: datetime.date | None | object = ...,
) -> tuple[list[dict[str, Any]], dict[str, Decimal]]:
    rows: list[dict[str, Any]] = []
    totals: dict[str, Decimal] = {}
    for generation in _generations_during_version(version, window_end=window_end):
        amount = generation.amount
        totals[generation.event] = totals.get(generation.event, Decimal("0")) + amount
        symbol = generation.position.ticker_symbol
        rows.append(
            {
                "ticker": symbol,
                "date": generation.date.isoformat(),
                "event": generation.event,
                "amount": _decimal_str(amount),
                "cost_basis": _decimal_str(generation.cost_basis),
                "funds": funds_by_ticker.get(symbol, []),
            }
        )
    return rows, totals


def _fund_rows(version: PortfolioVersion) -> list[dict[str, Any]]:
    parents: dict[Any, FundVersion] = {}
    parent_version = version.parent
    if parent_version is not None:
        parents = {
            fund_version.fund.pk: fund_version
            for fund_version in parent_version.fund_versions.select_related("fund")
        }
    rows: list[dict[str, Any]] = []
    fund_versions = version.fund_versions.select_related("fund").order_by("fund__name")
    for fund_version in fund_versions:
        parent = parents.get(fund_version.fund.pk)
        share_delta = None
        if parent is not None:
            share_delta = fund_version.portfolio_shares - parent.portfolio_shares
        rows.append(
            {
                "fund": fund_version.fund.name,
                "portfolio_shares": fund_version.portfolio_shares,
                "start_value": _decimal_str(fund_version.start_value),
                "end_value": _decimal_str(fund_version.end_value),
                "version_action": fund_version.version_action,
                "modify_shares": fund_version.modify_shares,
                "parent_portfolio_shares": (
                    None if parent is None else parent.portfolio_shares
                ),
                "parent_version_action": (
                    None if parent is None else parent.version_action
                ),
                "parent_modify_shares": None
                if parent is None
                else parent.modify_shares,
                "share_delta": share_delta,
            }
        )
    return rows


def _include_allocation(
    version_has_parent: bool,
    allocation: FundVersionAllocation,
    parent: FundVersionAllocation | None,
) -> bool:
    if allocation.version_action != FundVersionAllocation.VersionAction.FLOAT:
        return True
    if not version_has_parent:
        return False
    if parent is None:
        return True
    return (
        parent.shares != allocation.shares
        or parent.version_action != allocation.version_action
        or parent.modify_shares != allocation.modify_shares
    )


def _allocation_rows(version: PortfolioVersion) -> list[dict[str, Any]]:
    parents: dict[tuple[Any, str], FundVersionAllocation] = {}
    parent_version = version.parent
    if parent_version is not None:
        parent_rows = FundVersionAllocation.objects.filter(
            version__portfolio_version=parent_version,
        ).select_related("version__fund", "ticker")
        parents = {(row.version.fund.pk, row.ticker.symbol): row for row in parent_rows}
    rows: list[dict[str, Any]] = []
    allocations = (
        FundVersionAllocation.objects.filter(version__portfolio_version=version)
        .select_related("version__fund", "ticker")
        .order_by("version__fund__name", "ticker__symbol")
    )
    for allocation in allocations:
        parent = parents.get((allocation.version.fund.pk, allocation.ticker.symbol))
        if not _include_allocation(parent_version is not None, allocation, parent):
            continue
        share_delta = None
        if parent is not None:
            share_delta = allocation.shares - parent.shares
        rows.append(
            {
                "fund": allocation.version.fund.name,
                "ticker": allocation.ticker.symbol,
                "version_action": allocation.version_action,
                "modify_shares": allocation.modify_shares,
                "shares": allocation.shares,
                "parent_shares": None if parent is None else parent.shares,
                "parent_version_action": (
                    None if parent is None else parent.version_action
                ),
                "parent_modify_shares": (
                    None if parent is None else parent.modify_shares
                ),
                "share_delta": share_delta,
            }
        )
    return rows


def version_window_date_bounds(
    version: PortfolioVersion,
) -> tuple[datetime.date | None, datetime.date | None]:
    """Inclusive calendar bounds from the portfolio version model."""
    return _version_date_bounds(version)


def version_position_action_rows(
    version: PortfolioVersion,
    funds_by_ticker: dict[str, list[str]],
    *,
    window_end: datetime.date | None | object = ...,
) -> tuple[list[dict[str, Any]], Decimal, Decimal]:
    """Buy and sell share actions during a version window."""
    return _action_rows(version, funds_by_ticker, window_end=window_end)


def version_position_generation_rows(
    version: PortfolioVersion,
    funds_by_ticker: dict[str, list[str]],
    *,
    window_end: datetime.date | None | object = ...,
) -> tuple[list[dict[str, Any]], dict[str, Decimal]]:
    """Cash generations during a version window."""
    return _generation_rows(version, funds_by_ticker, window_end=window_end)


def decimal_string(value: Decimal | None) -> str | None:
    return _decimal_str(value)


def portfolio_version_report(version: PortfolioVersion) -> dict[str, Any]:
    """
    Facts for the ``portfolio_version`` reporting application.

    Registered in ``funance.reporting``. This return value is the source
    of truth. A new fact is added here. ``version_summary`` stays empty
    until the version closes. ``share_delta`` is portfolio shares minus
    the parent fund's shares. It is not ``modify_shares``.
    """
    funds_by_ticker = _funds_by_ticker(version)
    actions, buy_total, sell_total = _action_rows(version, funds_by_ticker)
    generations, generation_totals = _generation_rows(version, funds_by_ticker)
    return {
        "portfolio": version.portfolio.name,
        "active": version.active,
        "started_at": version.started_at.isoformat() if version.started_at else None,
        "ended_at": version.ended_at.isoformat() if version.ended_at else None,
        "shares": version.shares,
        "start_cash": _decimal_str(version.start_cash),
        "start_value": _decimal_str(version.start_value),
        "end_cash": _decimal_str(version.end_cash),
        "end_value": _decimal_str(version.end_value),
        "change": _decimal_str(version.change),
        "change_percent": _decimal_str(version.change_percent),
        "sale_revenue": _decimal_str(version.sale_revenue),
        "dividend_revenue": _decimal_str(version.dividend_revenue),
        "start_cost_basis": _decimal_str(version.start_cost_basis),
        "current_cost_basis": _decimal_str(version.current_cost_basis),
        "cost_basis_change": _decimal_str(version.cost_basis_change),
        "value_change_ex_basis": _decimal_str(version.value_change_ex_basis),
        "funds": _fund_rows(version),
        "allocation_actions": _allocation_rows(version),
        "position_actions": actions,
        "buy_notional": _decimal_str(buy_total),
        "sell_notional": _decimal_str(sell_total),
        "position_generations": generations,
        "generation_totals": {
            event: _decimal_str(generation_totals[event])
            for event in sorted(generation_totals)
        },
    }


def version_summary_context(version: PortfolioVersion) -> dict[str, Any]:
    """
    Alias of :func:`portfolio_version_report`.
    """
    return portfolio_version_report(version)


def deterministic_version_summary(version: PortfolioVersion) -> str:
    """
    Prose fallback when no AI key is configured or the AI call fails.
    """
    report = portfolio_version_report(version)
    parts = [
        f"Portfolio version for {report['portfolio']}",
    ]
    started_at = report["started_at"]
    ended_at = report["ended_at"]
    if isinstance(started_at, str):
        parts.append(f"started {started_at[:10]}")
    if isinstance(ended_at, str):
        parts.append(f"ended {ended_at[:10]}")
    parts.append(
        f"start value {report['start_value']}, "
        + f"end value {report['end_value']}, "
        + f"start cash {report['start_cash']}, "
        + f"end cash {report['end_cash']}, "
        + f"change {report['change']}."
    )
    fund_bits: list[str] = []
    for fund in report["funds"]:
        fund_bits.append(
            f"{fund['fund']}: {fund['start_value']} -> {fund['end_value']} "
            + f"({fund['portfolio_shares']} shares, {fund['version_action']}, "
            + f"delta {fund['share_delta']})"
        )
    if fund_bits:
        parts.append("Funds: " + "; ".join(fund_bits) + ".")
    action_bits: list[str] = []
    for action in report["position_actions"]:
        action_bits.append(
            f"{action['action']} {action['quantity']} {action['ticker']} "
            + f"@ {action['price']} ({action['notional']}) on {action['date']}"
        )
    if action_bits:
        parts.append("Actions: " + "; ".join(action_bits) + ".")
    generation_bits: list[str] = []
    for generation in report["position_generations"]:
        generation_bits.append(
            f"{generation['event']} {generation['amount']} on "
            + f"{generation['ticker']} ({generation['date']})"
        )
    if generation_bits:
        parts.append("Generations: " + "; ".join(generation_bits) + ".")
    allocation_bits: list[str] = []
    for allocation in report["allocation_actions"]:
        allocation_bits.append(
            f"{allocation['fund']} {allocation['ticker']} "
            + f"{allocation['version_action']} {allocation['modify_shares']}"
        )
    if allocation_bits:
        parts.append("Allocation actions: " + "; ".join(allocation_bits) + ".")
    return " ".join(parts)


def _mapping(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    mapped: dict[str, object] = {}
    for key, item in cast(dict[object, object], value).items():
        if isinstance(key, str):
            mapped[key] = item
    return mapped


def _sequence(value: object) -> list[object] | None:
    if not isinstance(value, list):
        return None
    return list(cast(list[object], value))


def _output_text(payload: object) -> str | None:
    body = _mapping(payload)
    if body is None:
        return None
    output = _sequence(body.get("output"))
    if output is None:
        return None
    texts: list[str] = []
    for item in output:
        message = _mapping(item)
        if message is None or message.get("type") != "message":
            continue
        content = _sequence(message.get("content"))
        if content is None:
            continue
        for block in content:
            piece = _mapping(block)
            if piece is None or piece.get("type") != "output_text":
                continue
            text = piece.get("text")
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
    if not texts:
        return None
    return "\n".join(texts)


def _ai_version_summary(version: PortfolioVersion) -> str | None:
    api_key = getattr(settings, "XAI_API_KEY", "") or ""
    if not api_key:
        return None

    api_url = getattr(
        settings,
        "XAI_API_URL",
        "https://api.x.ai/v1/responses",
    )
    model = getattr(settings, "XAI_MODEL", "grok-4.7")
    effort = getattr(settings, "XAI_REASONING_EFFORT", "low") or "low"
    context = portfolio_version_report(version)
    prompt = (
        "Write a short prose summary of this portfolio version. "
        "Explain what changed using only the JSON facts. Include buys, "
        "sells, and dividends or other generation events when present. "
        "Include fund share deltas and allocation actions when present. "
        "share_delta is the change in portfolio shares from the parent "
        "fund, not modify_shares. Do not invent numbers. Keep it to a "
        "few sentences.\n\n"
        f"{json.dumps(context, indent=2)}"
    )
    try:
        response = requests.post(
            api_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "store": False,
                "reasoning": {"effort": effort},
                "input": [
                    {
                        "role": "system",
                        "content": (
                            "You summarize portfolio version performance for "
                            "an investor. Be concise and factual."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=120,
        )
        response.raise_for_status()
        return _output_text(response.json())
    except (requests.RequestException, TypeError, ValueError):
        return None


def summarize_portfolio_version(version: PortfolioVersion | None) -> str:
    """
    AI summary of *version* when ``XAI_API_KEY`` is set; otherwise deterministic.
    """
    if version is None:
        return "There was no previous portfolio version to describe."
    return _ai_version_summary(version) or deterministic_version_summary(version)


@job("default")
def write_version_summary(version: PortfolioVersion) -> None:
    """
    Background job: write :attr:`PortfolioVersion.version_summary` for *version*.
    """
    version.version_summary = summarize_portfolio_version(version)
    version.save(update_fields=["version_summary"])
