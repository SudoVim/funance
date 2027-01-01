---
schema: 1
id: fund-template-auto-sync
title: Scheduled fund template target sync
non_obvious: true
areas:
  - funds/fund_templates.py
  - funance/schedules.py
  - docs/api.rst
---

## Pattern

``FundTemplate.auto_sync_targets`` opts a template into the recurring RQ job
``sync_auto_fund_template_targets_job`` (``low`` queue). The job calls the same
``sync_fund_template_targets`` as manual admin/API sync and updates
``last_targets_synced_at``.

Manual sync is still allowed for every template:

* ``POST /api/v1/fund_templates/{id}/sync_targets/``
* ``POST /api/v1/fund_versions/{id}/sync_template_targets/``

The scheduler registers once when ``run_scheduler`` calls
``register_schedules`` in ``funance/schedules.py``. Cron id
``funance.sync_auto_fund_template_targets``: weekly Sunday 12:00 UTC
(``0 12 * * 0``). A template whose sync raises any exception (invalid source
data, database errors, and the like) is logged and skipped; other templates
in the same run still sync.

## Seen in

``sync_auto_fund_template_targets`` and ``sync_auto_fund_template_targets_job``
in ``funds/fund_templates.py``; ``register_schedules`` in ``funance/schedules.py``.
