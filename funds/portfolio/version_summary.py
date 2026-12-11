import datetime
import json
from decimal import Decimal
from typing import Any, cast

import requests
from django.conf import settings
from django.db.models import QuerySet
from django_rq import job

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
) -> QuerySet[HoldingAccountAction]:
    start, end = _version_date_bounds(version)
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
) -> QuerySet[HoldingAccountGeneration]:
    start, end = _version_date_bounds(version)
    generations = HoldingAccountGeneration.objects.filter(
        position__holding_account__portfolio=version.portfolio,
    ).select_related("position")
    if start is not None:
        generations = generations.filter(date__gte=start)
    if end is not None:
        generations = generations.filter(date__lte=end)
    return generations.order_by("date", "event")


def _action_rows(version: PortfolioVersion) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for action in _actions_during_version(version):
        rows.append(
            {
                "ticker": action.position.ticker_symbol,
                "date": action.purchased_on.isoformat(),
                "action": action.action,
                "quantity": _decimal_str(action.quantity),
                "price": _decimal_str(action.price),
            }
        )
    return rows


def _generation_rows(version: PortfolioVersion) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for generation in _generations_during_version(version):
        rows.append(
            {
                "ticker": generation.position.ticker_symbol,
                "date": generation.date.isoformat(),
                "event": generation.event,
                "amount": _decimal_str(generation.amount),
                "cost_basis": _decimal_str(generation.cost_basis),
            }
        )
    return rows


def version_summary_context(version: PortfolioVersion) -> dict[str, Any]:
    """
    Collect the closed version's numbers for summarization.
    """
    fund_rows: list[dict[str, Any]] = []
    for fund_version in version.fund_versions.select_related("fund").all():
        fund_rows.append(
            {
                "fund": fund_version.fund.name,
                "portfolio_shares": fund_version.portfolio_shares,
                "start_value": _decimal_str(fund_version.start_value),
                "end_value": _decimal_str(fund_version.end_value),
            }
        )
    return {
        "portfolio": version.portfolio.name,
        "started_at": version.started_at.isoformat() if version.started_at else None,
        "ended_at": version.ended_at.isoformat() if version.ended_at else None,
        "shares": version.shares,
        "start_cash": _decimal_str(version.start_cash),
        "start_value": _decimal_str(version.start_value),
        "end_cash": _decimal_str(version.end_cash),
        "end_value": _decimal_str(version.end_value),
        "change": _decimal_str(version.change),
        "change_percent": _decimal_str(version.change_percent),
        "funds": fund_rows,
        "position_actions": _action_rows(version),
        "position_generations": _generation_rows(version),
    }


def deterministic_version_summary(version: PortfolioVersion) -> str:
    """
    Prose fallback when no AI key is configured or the AI call fails.
    """
    parts = [
        f"Portfolio version for {version.portfolio.name}",
    ]
    if version.started_at is not None:
        parts.append(f"started {version.started_at.date()}")
    if version.ended_at is not None:
        parts.append(f"ended {version.ended_at.date()}")
    start_end = (
        f"start value {_decimal_str(version.start_value)}, "
        + f"end value {_decimal_str(version.end_value)}, "
        + f"start cash {_decimal_str(version.start_cash)}, "
        + f"end cash {_decimal_str(version.end_cash)}, "
        + f"change {_decimal_str(version.change)}."
    )
    parts.append(start_end)
    fund_bits: list[str] = []
    for fund_version in version.fund_versions.select_related("fund").all():
        fund_bits.append(
            f"{fund_version.fund.name}: "
            + f"{_decimal_str(fund_version.start_value)} -> "
            + f"{_decimal_str(fund_version.end_value)} "
            + f"({fund_version.portfolio_shares} shares)"
        )
    if fund_bits:
        parts.append("Funds: " + "; ".join(fund_bits) + ".")
    action_bits: list[str] = []
    for action in _action_rows(version):
        action_bits.append(
            f"{action['action']} {action['quantity']} {action['ticker']} "
            + f"@ {action['price']} on {action['date']}"
        )
    if action_bits:
        parts.append("Actions: " + "; ".join(action_bits) + ".")
    generation_bits: list[str] = []
    for generation in _generation_rows(version):
        generation_bits.append(
            f"{generation['event']} {generation['amount']} on "
            + f"{generation['ticker']} ({generation['date']})"
        )
    if generation_bits:
        parts.append("Generations: " + "; ".join(generation_bits) + ".")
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
    context = version_summary_context(version)
    prompt = (
        "Write a short prose summary of this closed portfolio version. "
        "Explain what changed over the version using only the JSON facts, "
        "including buys, sells, and dividends or other generation events "
        "when present. Do not invent numbers. Keep it to a few sentences.\n\n"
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
