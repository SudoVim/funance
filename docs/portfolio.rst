Portfolio
=========

A ``Portfolio`` owns ``Fund`` rows and ``HoldingAccount`` rows. It points
at an ``active_version``. Models are ``Portfolio``, ``PortfolioVersion``,
and the performance periods in ``funds/portfolio/models.py``.

``PortfolioWeek``, ``PortfolioMonth``, and ``PortfolioQuarter`` subclass
``PortfolioPerformancePeriod``.

Local history
-------------

Discussions about positions and trading decisions are markdown files in
``.notes/portfolio/``, named ``YYYY-MM-DD-topic.md``. ``.notes`` is in
``.gitignore``. Read them before advising on buys, sells, or why the
active version's actions are set. The database is the current state.
Add a file there when a session changes the plan. Do not copy those
notes into this tree. The HTML build is published.

The method those notes rely on, with no account in it, is
:doc:`sale-review`.

Commit lock
-----------

``PortfolioVersion.committed_at`` freezes planning on the portfolio's active
version. ``POST /api/v1/portfolio_versions/{id}/commit/`` sets it when that
row is ``portfolio.active_version``. ``planning_writes_allowed`` in
``funds/portfolio/portfolio.py`` gates allocation, fund-version, apply,
preview, and shopping-list writes. ``create_new_versions`` is always allowed;
the successor version starts uncommitted. See :doc:`api` and pattern id
``portfolio-version-commit``.

New versions
------------

``funds/portfolio/portfolio.py`` ``create_new_versions`` snapshots the
current portfolio version and versions each fund that has an active
version. It sets start value and start cash on the new version, closes
the previous version with end value and end cash, and enqueues
``write_version_summary`` for that previous version.

``write_version_summary`` in ``funds/portfolio/version_summary.py`` stores
prose on ``PortfolioVersion.version_summary``. The prose is written from
``portfolio_version_report``. With ``XAI_API_KEY`` set it asks the
configured model. Otherwise, and when that call fails, it uses
``deterministic_version_summary``.

Admin buttons on ``PortfolioAdmin`` are ``update_tickers``,
``sync_performance``, ``create_new_versions``, and
``reset_shares_to_value``. The API ``PortfolioViewSet`` exposes
``update_tickers``, ``sync_performance``, and ``create_new_versions`` as
``POST`` actions, plus read-only interest and activity routes. See
:doc:`api`.

Reporting on a version
----------------------

``portfolio_version`` in ``funance/reporting.py`` names
``portfolio_version_report``. That function is the source of truth for
what happened on a ``PortfolioVersion``. ``version_summary_context``
calls it. The stored prose and the deterministic fallback both read it.
A fact it does not return is added to the function, with a test.

``version_summary`` is the stored prose. It stays empty while the version
is active. ``GET /api/v1/portfolio_versions/`` returns that field. The
report still returns the facts for an open version.

An active version's current cash and value are live ``current_cash`` and
``current_value``. A closed version's frozen figures are ``end_cash`` and
``end_value``. Nested fund and allocation ``position_value`` stays live
after close. Display ``end_value`` for that closed history. Serializer
fields are in :doc:`api`.

The report includes cash and value, each fund's shares, version action,
and ``share_delta`` against the parent fund, allocation actions, and the
buys, sells, and cash events in the version's dates. Each trade has its
notional and the funds that allocate that symbol. ``share_delta`` is the
change in shares from the parent. It is not ``modify_shares``. It also
includes ``sale_revenue``, ``dividend_revenue``, ``start_cost_basis``,
``current_cost_basis``, ``cost_basis_change``, and
``value_change_ex_basis``. Those figures are computed in
``funds/portfolio/version_figures.py`` and returned by the portfolio
version serializer. Remaining cost FIFO-replays synced Postgres
actions. An older allocation to a ticker that was later renamed
follows ``HoldingAccountSymbolRename``. See :doc:`funds` and
:doc:`api`. Pattern id ``symbol-rename-mapping``.

Performance periods
-------------------

Admin and API ``sync_performance`` enqueue
``funds.portfolio.performance.sync_performance`` on the ``default`` queue.
That job calls ``sync_performance_weeks``, ``sync_performance_months``,
and ``sync_performance_quarters`` in process. Each ensures a row from the
first holding-account action through today. New rows, and rows inside a
recent window, enqueue a ``low`` job (``sync_performance_week``,
``sync_performance_month``, or ``sync_performance_quarter``) that calls
``write_performance_period``. The three period functions are also
``default`` jobs, and nothing in the tree enqueues them on their own.

Windows are 14 days for weeks, 62 for months, and 186 for quarters. Week
boundaries are Mondays (``align_week_start``). Month and quarter
boundaries are the first day of the period.

``write_performance_period`` stores ``sale_profit``, ``sale_interest``,
``generation_profit``, and ``net_cost_basis``. ``sale_interest`` comes
from ``SaleList.total_interest()`` over sales in the period. Generation
profit sums cash events such as dividends. Confidence shift is not either
of these. See :doc:`funds`.

``Portfolio.shares`` and ``PortfolioVersion.shares`` default to 10000 and
are allocation units. Pattern id ``shares-are-allocation-units``.
