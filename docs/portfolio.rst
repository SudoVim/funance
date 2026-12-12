Portfolio
=========

A ``Portfolio`` owns ``Fund`` rows and ``HoldingAccount`` rows. It points
at an ``active_version``. Models are ``Portfolio``, ``PortfolioVersion``,
and the performance periods in ``funds/portfolio/models.py``.

``PortfolioWeek``, ``PortfolioMonth``, and ``PortfolioQuarter`` subclass
``PortfolioPerformancePeriod``.

New versions
------------

``funds/portfolio/portfolio.py`` ``create_new_versions`` snapshots the
current portfolio version and versions each fund that has an active
version. It sets start value and start cash on the new version, closes
the previous version with end value and end cash, and enqueues
``write_version_summary`` for that previous version.

``write_version_summary`` in ``funds/portfolio/version_summary.py`` stores
prose on ``PortfolioVersion.version_summary``. With ``XAI_API_KEY`` set it
asks the configured model. Otherwise, and when that call fails, it uses
``deterministic_version_summary``.

Admin buttons on ``PortfolioAdmin`` are ``update_tickers``,
``sync_performance``, ``create_new_versions``, and
``reset_shares_to_value``. The API ``PortfolioViewSet`` exposes
``update_tickers``, ``sync_performance``, and ``create_new_versions`` as
``POST`` actions, plus read-only interest and activity routes. See
:doc:`api`.

Reading activity on a version
-----------------------------

``version_summary`` is filled when a version closes. The latest version
is usually still active, so that field is empty. Read the holding-account
rows and the fund-version diff yourself. With the compose stack already
up, the non-interactive shell is ``docker compose exec -T web python
manage.py shell``. ``make shell`` starts a new container.

#. Load the portfolio by ``name``. Ordering on ``PortfolioVersion`` is
   ``-created_at``, so the first row for that portfolio is the latest.
   An active row has ``ended_at`` null and an empty ``version_summary``.
#. Compare ``fund_versions`` to ``parent.fund_versions`` on ``fund_id``.
   ``create_new_version`` in ``funds/funds.py`` copies
   ``portfolio_shares``, ``version_action``, and ``modify_shares``, so a
   row that still matches the parent was carried forward. A different
   ``portfolio_shares`` is a change made on this version.
   ``apply_portfolio_share_action`` resets shares to value before it
   adds or removes ``modify_shares`` for ``HOLD``, ``HOLD_AND_ADD``, and
   ``HOLD_AND_REMOVE``. The share delta against the parent is not
   ``modify_shares``.
#. Read allocation actions from ``FundVersionAllocation``. The fund
   version FK is ``version`` (related name ``allocations``). Filter with
   ``version__portfolio_version``. ``FLOAT`` is the default. ``HOLD``,
   ``BUY``, ``SELL_REALLOCATE_SHARES``, and ``SELL_REMOVE_SHARES`` are
   the actions set on a position. An action that matches the parent
   allocation was copied with the version. A brokerage sale in this
   window is a separate row. See the next step.
#. Brokerage buys and sells, and cash events, are the activity inside
   the version's dates. ``_action_rows`` and ``_generation_rows`` in
   ``funds/portfolio/version_summary.py`` apply that window.
   ``started_at`` and ``ended_at`` are cut to calendar dates. An open
   version has no end, so the filter is ``purchased_on`` (or generation
   ``date``) on or after the start date, with no upper bound. Notional
   for an action is ``quantity`` times ``price``.
#. Map a traded symbol to its fund with ``FundVersionAllocation`` on
   this portfolio version: ``ticker`` and ``version.fund``.

``version_summary_context`` collects the same fund rows, actions, and
generations for the closed-version prose. On an open version those
helpers are the read path, and the prose field stays blank until the
next ``create_new_versions`` closes this one.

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
