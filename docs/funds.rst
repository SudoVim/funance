Funds and versions
==================

A ``Fund`` belongs to a ``Portfolio`` and points at an ``active_version``.
Versions form a parent chain. ``Fund``, ``FundVersion``, and
``FundVersionAllocation`` live in ``funds/models.py``. Portfolio models
are re-exported from that module with ``import *`` out of
``funds/portfolio/models.py``. ``funds/portfolio/`` is not its own Django
app.

Shares
------

These fields are allocation units. Brokerage size is
``HoldingAccountPosition.quantity``. Pattern id
``shares-are-allocation-units``.

* ``FundVersion.shares`` is the pool available to allocate. Default 1000.
* ``FundVersion.portfolio_shares`` is how many portfolio shares this fund
  version holds. Default 1000.
* ``FundVersionAllocation.shares`` is the portion of the fund assigned to
  one ticker. Default 0.
* ``Portfolio.shares`` and ``PortfolioVersion.shares`` default to 10000.
  See :doc:`portfolio`.

``FundSerializer`` exposes several of these through properties on
``Fund`` that read the active version. They are not columns on ``Fund``.
Pattern id ``fund-serializer-version-properties``. See :doc:`api`.

Confidence
----------

Confidence is live. Each allocation has ``weekly_confidence``,
``monthly_confidence``, and ``quarterly_confidence``. ``funds/confidence.py``
rolls those into suggested portfolio-share changes
(``confidence_shift_percentage``). Do not treat that figure as interest.
Interest from sales is written by performance sync. See :doc:`portfolio`.

On the fund version change page, each allocation shows a range reading
beside weekly, monthly, and quarterly confidence. The cell lists the
chance of closing above the finished range, the top of the range with
its dollar and percent distance from the current price, the chance of
closing below the range, the bottom of the range with the same
distance, and the chance of closing inside the range. The allocation
change page shows the same readings next to those confidence fields.
The reading does not write the confidence integers. See :doc:`tickers`.

Version actions
---------------

``funds/version_actions.py`` applies the chosen action.
``apply_portfolio_share_action`` changes ``portfolio_shares`` on the fund
version and does not apply allocation actions. ``FundVersion.VersionAction``
is ``FLOAT``, ``HOLD``, ``ADD``, ``HOLD_AND_ADD``, ``REMOVE``, or
``HOLD_AND_REMOVE``. ``HOLD`` and the ``HOLD_AND_*`` cases call
``reset_portfolio_to_value`` first. ``FLOAT`` and an empty
``version_action`` return without changing ``portfolio_shares``.

``apply_version_actions`` then applies each allocation.
``FundVersionAllocation.VersionAction`` is ``FLOAT``, ``HOLD``,
``SELL_REALLOCATE_SHARES``, ``SELL_REMOVE_SHARES``, or ``BUY``.
Its first loop also changes ``portfolio_shares`` for
``SELL_REMOVE_SHARES`` and ``BUY``. Pattern id
``sell-remove-changes-portfolio-shares``. See :doc:`sale-review`.

Call sites:

* Admin, on ``FundVersionAdmin``: ``allocate_from_positions``,
  ``reset_portfolio_to_value``, ``apply_portfolio_share_action``,
  ``apply_version_actions``.
* API, on ``FundVersionViewSet``: the same four names as ``POST`` detail
  actions. ``allocate_from_positions`` calls
  ``funds.funds.allocate_from_position``.

``funds.funds.activate`` marks one ``FundVersion`` active. New fund
versions are created from ``create_new_versions`` on the portfolio, which
calls ``create_new_version`` for each fund that already has an active
version. See :doc:`portfolio`.

Prefetch classes are ``FundPrefetch``, ``FundVersionPrefetch``, and
``FuncVersionAllocationPrefetch``. The last name is the misspelling
described in :doc:`conventions`.
