Funance reference
=================

This tree is a map of where behavior lives, written so a coding agent can
open the module that owns a change. ``AGENTS.md`` is the repo guide. It
covers setup, commands, and owner rules. ``docs/patterns/`` is the catalog
of behavior that is easy to misuse. This tree does not replace either one.

Read the page for the area you are about to edit, then open the file it
names. When a page names a pattern id, the contract for that behavior is
``docs/patterns/<id>.md``. Use that note. If the file is missing, write
it in the change that depends on it.

Build HTML with ``make docs``. Output is ``docs/_build/html`` and is
gitignored. Agents should read the ``.rst`` sources.

.. toctree::
   :maxdepth: 1
   :caption: Reference

   conventions
   holdings
   funds
   portfolio
   sale-review
   tickers
   api

.. toctree::
   :maxdepth: 1
   :caption: Planning

   planning/dec-27-2026-ui-improvements-gap-analysis
   planning/fund-templates-report
   planning/professional-portfolio-tooling

What to open
------------

* **Fidelity statement or activity files.** ``holdings/fidelity.py`` and
  :doc:`holdings`. The owner opens Fidelity, downloads the activity CSV,
  and copies cash and pending balances from that same page. Which rows
  the parser records is on :doc:`holdings`.
* **Saving a parse into Postgres.** ``holdings/account.py``. Sync
  rewrites actions and sales so split-adjusted units stay consistent.
  As-of cost basis is ``cost_basis_as_of`` over those stored rows.
  Pattern id ``split-adjusted-position-sync``. A reverse split or
  merger rename is recorded so an older allocated ticker still finds
  the live position. Pattern id ``symbol-rename-mapping``. The purpose
  of the synced models and the assumptions they rely on are in
  :doc:`holdings`.
* **In-memory buy, sale, and cashflow math.** ``holdings/positions/``.
* **Fund versions, confidence, or share actions.** ``funds/funds.py``,
  ``funds/confidence.py``, ``funds/version_actions.py``, and :doc:`funds`.
  Fund actions and allocation actions are different lists.
* **The brokerage shopping list.** ``funds/shopping_list.py``,
  ``GET /api/v1/portfolios/{id}/shopping_list/``, and
  ``PUT /api/v1/portfolios/{id}/shopping_list/checks/``. Purpose
  and assumptions are on :doc:`funds` and :doc:`api`.
* **A new portfolio version.** ``funds/portfolio/portfolio.py``
  ``create_new_versions``. Sale, dividend, and cost-basis figures
  for that version are ``funds/portfolio/version_figures.py``.
  Pattern id ``version-cost-basis-as-of``. An older allocation to a
  renamed ticker is pattern id ``symbol-rename-mapping``.
* **Week, month, or quarter performance.** ``funds/portfolio/performance.py``
  and :doc:`portfolio`.
* **A reporting application.** ``funance/reporting.py``. The named
  function is the source of truth. A new fact is added there. See
  :doc:`conventions`.
* **Ticker prices.** ``tickers/tickers.py`` and :doc:`tickers`. Historical
  bars live in Elasticsearch through ``funance_data``, not in Postgres.
  An incremental daily refresh rewrites history with ``force=True`` when
  the overlap close shows a split. Pattern id
  ``split-adjusted-daily-bars``. Compose keeps that cluster on HTTP.
  Pattern id ``elasticsearch-http``.
* **The deployable image or its environment settings.** ``Dockerfile``,
  ``funance/settings.py``, and ``funance/deploy_env.py``. Pattern id
  ``deploy-env``.
* **An HTTP route.** ``funds/api.py``, ``holdings/api.py``, and
  ``tickers/api.py`` ``register_routes``, or ``accounts/api.py``. See
  :doc:`api`.
  ``/healthz`` is the readiness path. Pattern id ``healthz-readiness``.
* **An admin button.** The ``change_actions`` tuple on the matching
  ``*Admin`` class. The button calls a module-level function. See
  :doc:`conventions`.
* **How to judge a sale, a harvest, or a version-action change.**
  :doc:`sale-review`. That page is the method. It names no account.
* **Why a portfolio was traded, or what to buy or sell next.**
  ``.notes/portfolio/``. That directory is gitignored. It is local
  history, not the current positions. See :doc:`portfolio`.
