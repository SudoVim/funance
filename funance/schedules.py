"""
Register recurring RQ jobs when ``run_scheduler`` starts.

Import side effects are intentional: ``funance.management.commands.run_scheduler``
loads this module before the scheduler process polls Redis.
"""

from __future__ import annotations

from django_rq.queues import get_scheduler

from funds.fund_templates import sync_auto_fund_template_targets_job

AUTO_SYNC_FUND_TEMPLATE_TARGETS_JOB_ID = "funance.sync_auto_fund_template_targets"
# Weekly Sunday 12:00 UTC (~6:00 America/Chicago standard time).
AUTO_SYNC_FUND_TEMPLATE_TARGETS_CRON = "0 12 * * 0"


def register_schedules() -> None:
    scheduler = get_scheduler("default")
    if AUTO_SYNC_FUND_TEMPLATE_TARGETS_JOB_ID not in scheduler:  # pyright: ignore[reportOperatorIssue]
        scheduler.cron(  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
            AUTO_SYNC_FUND_TEMPLATE_TARGETS_CRON,
            func=sync_auto_fund_template_targets_job,
            queue_name="low",
            id=AUTO_SYNC_FUND_TEMPLATE_TARGETS_JOB_ID,
            description=(
                "Refresh template target_shares for FundTemplates with "
                "auto_sync_targets enabled"
            ),
        )


register_schedules()
