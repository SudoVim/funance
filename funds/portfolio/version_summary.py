import json
from decimal import Decimal
from typing import Any

import requests
from django.conf import settings

from funds.portfolio.models import PortfolioVersion


def _decimal_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value)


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
    return " ".join(parts)


def _ai_version_summary(version: PortfolioVersion) -> str | None:
    api_key = getattr(settings, "XAI_API_KEY", "") or ""
    if not api_key:
        return None

    api_url = getattr(
        settings,
        "XAI_API_URL",
        "https://api.x.ai/v1/chat/completions",
    )
    model = getattr(settings, "XAI_MODEL", "grok-3-mini")
    context = version_summary_context(version)
    prompt = (
        "Write a short prose summary of this closed portfolio version. "
        "Explain what changed over the version using only the JSON facts. "
        "Do not invent numbers. Keep it to a few sentences.\n\n"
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
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You summarize portfolio version performance for "
                            "an investor. Be concise and factual."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
        if isinstance(content, str) and content.strip():
            return content.strip()
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError):
        return None
    return None


def summarize_portfolio_version(version: PortfolioVersion | None) -> str:
    """
    AI summary of *version* when ``XAI_API_KEY`` is set; otherwise deterministic.
    """
    if version is None:
        return "There was no previous portfolio version to describe."
    return _ai_version_summary(version) or deterministic_version_summary(version)
