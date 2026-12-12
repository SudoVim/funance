"""
Reporting applications.

Each application has one function. That function's return value is the
source of truth for the application's facts. Stored prose and agent
answers call the function. A fact it does not return is added to the
function, with a test. A second assembly of the same facts is not a
report.
"""

from collections.abc import Callable
from importlib import import_module
from typing import Any

# Application id -> "module:function".
APPLICATIONS: dict[str, str] = {
    "portfolio_version": "funds.portfolio.version_summary:portfolio_version_report",
}


class UnknownReport(Exception):
    """No reporting application is registered under this name."""


def applications() -> dict[str, str]:
    """
    Registered reporting applications and the functions that own them.
    """
    return dict(APPLICATIONS)


def report_for(application: str) -> Callable[..., Any]:
    """
    Return the source-of-truth function for *application*.
    """
    path = APPLICATIONS.get(application)
    if path is None:
        known = ", ".join(sorted(APPLICATIONS))
        raise UnknownReport(
            f"No report for {application!r}. Registered applications: {known}."
        )
    module_name, separator, func_name = path.partition(":")
    if separator != ":" or not module_name or not func_name:
        raise UnknownReport(f"Report {application!r} has an unusable path {path!r}.")
    module = import_module(module_name)
    function = getattr(module, func_name, None)
    if not callable(function):
        raise UnknownReport(
            f"Report {application!r} does not point at a function ({path})."
        )
    return function
