Funance reference
=================

This tree is a map of where behavior lives, written so a coding agent can
open the module that owns a change. ``AGENTS.md`` is the repo guide. It
covers setup, commands, and owner rules. ``docs/patterns/`` is the catalog
of behavior that is easy to misuse. This tree does not replace either one.

Read the page for the area you are about to edit, then open the file it
names. When a page names a pattern id, the contract for that behavior is
``docs/patterns/<id>.md``. Use the note only when ``status`` is
``verified``. If the file is missing, or ``status`` is ``proposed``, ask a
human to verify it before a change depends on it.

Build HTML with ``make docs``. Output is ``docs/_build/html`` and is
gitignored. Agents should read the ``.rst`` sources.

.. toctree::
   :maxdepth: 1
   :caption: Reference

   conventions
   holdings
   funds
   portfolio
   tickers
   api

What to open
------------

* **Fidelity statement or activity files.** ``holdings/fidelity.py`` and
  :doc:`holdings`. The owner opens Fidelity, downloads the activity CSV,
  and copies cash and pending balances from that same page. Which rows
  the parser records is on :doc:`holdings`.
* **Saving a parse into Postgres.** ``holdings/account.py``.
* **In-memory buy, sale, and cashflow math.** ``holdings/positions/``.
* **Fund versions, confidence, or share actions.** ``funds/funds.py``,
  ``funds/confidence.py``, ``funds/version_actions.py``, and :doc:`funds`.
* **A new portfolio version.** ``funds/portfolio/portfolio.py``
  ``create_new_versions``.
* **Week, month, or quarter performance.** ``funds/portfolio/performance.py``
  and :doc:`portfolio`.
* **Closed-version prose.** ``funds/portfolio/version_summary.py``.
* **Activity on an open portfolio version.** ``version_summary`` is
  empty until the version closes. Read holding-account actions and
  generations in its date window, and compare fund versions to the
  parent. See :doc:`portfolio`.
* **Ticker prices.** ``tickers/tickers.py`` and :doc:`tickers`. Historical
  bars live in Elasticsearch through ``funance_data``, not in Postgres.
* **An HTTP route.** ``funds/api.py`` and ``holdings/api.py``
  ``register_routes``, or ``accounts/api.py``. See :doc:`api`.
* **An admin button.** The ``change_actions`` tuple on the matching
  ``*Admin`` class. The button calls a module-level function. See
  :doc:`conventions`.
