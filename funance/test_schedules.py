from typing import Any
from unittest.mock import patch

from django.test import SimpleTestCase

from funance import schedules


class _FakeScheduler:
    def __init__(self) -> None:
        self.job_ids: set[str] = set()
        self.cron_calls: list[dict[str, Any]] = []

    def __contains__(self, job_id: object) -> bool:
        return str(job_id) in self.job_ids

    def cron(self, cron_string: str, **kwargs: Any) -> None:
        self.cron_calls.append({"cron_string": cron_string, **kwargs})
        job_id = kwargs.get("id")
        if job_id is not None:
            self.job_ids.add(str(job_id))


class RegisterSchedulesTests(SimpleTestCase):
    @patch("funance.schedules.get_scheduler")
    def test_register_schedules_registers_cron_once(self, mock_get_scheduler) -> None:
        scheduler = _FakeScheduler()
        mock_get_scheduler.return_value = scheduler

        schedules.register_schedules()
        schedules.register_schedules()

        mock_get_scheduler.assert_called_with("default")
        self.assertEqual(1, len(scheduler.cron_calls))
        call = scheduler.cron_calls[0]
        self.assertEqual(
            schedules.AUTO_SYNC_FUND_TEMPLATE_TARGETS_CRON, call["cron_string"]
        )
        self.assertIs(call["func"], schedules.sync_auto_fund_template_targets_job)
        self.assertEqual("low", call["queue_name"])
        self.assertEqual(
            schedules.AUTO_SYNC_FUND_TEMPLATE_TARGETS_JOB_ID,
            call["id"],
        )
        self.assertEqual(
            "Refresh template target_shares for FundTemplates with "
            "auto_sync_targets enabled",
            call["description"],
        )
