Sale review
===========

This is the method for a question about what to sell, lighten, or harvest.
It names no account. Decisions for one portfolio stay in
``.notes/portfolio/``. The database is the current state. The definitions
below are the ones the review used. They are not a tax opinion, and the
app does not store them.

Open lots
---------

An open lot is a ``HoldingAccountAction`` with ``action`` ``buy``,
``has_remaining_quantity`` set, and ``remaining_quantity`` greater than 0.
``holdings/account.py`` ``shore_up_buy_actions`` walks that position's buys
by ``purchased_on`` and consumes sale quantity from the oldest buy first.
The result on one lot is ``remaining_quantity`` times
(``Ticker.current_price`` minus the action's ``price``). Use ``Decimal``.

That ``price`` is the purchase price stored after ``sync_positions``.
A split, reverse split, merger split, or distribution rewrites that
price and the lot quantity into the current share units. See
:doc:`holdings`.
``HoldingAccountGeneration`` return-of-capital events do not rewrite it.
The broker's tax basis can differ from this figure.

``HoldingAccountPosition.value`` uses the full quantity.
``FundVersionAllocation.position_shares`` is ``int`` of the summed
quantities, so a quantity below 1 contributes 0. The second loop in
``apply_version_actions`` then prices that 0. ``positions_by_ticker`` is
keyed by ``ticker.symbol``.

Realized rows
-------------

``HoldingAccountSale`` is a sale already booked: ``quantity``,
``purchase_date``, ``purchase_price``, ``sale_date``, ``sale_price``.
``HoldingAccountGeneration`` events ``long-term-cap-gain`` and
``short-term-cap-gain`` are distributed gains. They are separate from
sales, and separate from portfolio sale interest. See :doc:`portfolio`.

Holding period
--------------

The review called a lot long-term when the sale date was after the
anniversary of ``purchased_on``. The anniversary is that date with the
year advanced by one. February 29 becomes February 28 in the next year,
because ``date.replace`` raises ``ValueError`` for a missing day. A sale
on the anniversary stays short-term. The test is ``sale_date > anniversary``.

The same test applies to a ``HoldingAccountSale``, using
``purchase_date`` and ``sale_date``. The character follows the sale date
you assume, which is the session the order would actually go out.

Wash window
-----------

The review treated a purchase of the same symbol in the 30 days before
the assumed sale date, or the 30 days after it, as inside the window.
The app does not record wash sales. The review matched on ticker symbol.
A comparison across two tickers that hold the same asset is a manual
step.

Share actions
-------------

``FundVersion.modify_shares`` counts portfolio allocation units.
``FundVersionAllocation.modify_shares`` counts brokerage shares. Both
columns are ``PositiveIntegerField``. A fractional position cannot be
written on the allocation column.

``apply_portfolio_share_action`` changes ``portfolio_shares`` and does
not read allocation actions. ``HOLD`` and ``HOLD_AND_*`` call
``reset_portfolio_to_value`` first. ``HOLD`` then adds 0, so a number
left on the fund's ``modify_shares`` does not move the budget.
``FLOAT`` and an empty ``version_action`` return without a change.

On an allocation, ``FLOAT`` is skipped by both loops of
``apply_version_actions``. A planned buy stored as ``FLOAT`` plus
``modify_shares`` stays a note on the row until the action is ``BUY``.

Applying both
-------------

``apply_version_actions`` also changes ``portfolio_shares``, in its
first loop, for ``SELL_REMOVE_SHARES`` and ``BUY``. The brokerage-share
gap is the one that name would have if its fund shares matched its
position weight. Stored ``shares`` are not an input. For a sell, the
share delta is that gap minus ``modify_shares``. For a buy, it is that
gap plus ``modify_shares``. That delta times ``current_price``, divided
by ``start_budget / current_shares``, is added to ``portfolio_shares``
after quantizing to a whole share (``Decimal`` half-even). When the
fund budget already matches the positions, the gap is zero and the
change is the trade alone. ``SELL_REALLOCATE_SHARES`` is absent from
this loop.

The second loop then sets allocation ``shares`` from
(``position_shares`` plus a brokerage delta) times ``current_price``,
divided by the fund ``budget``, times ``FundVersion.shares``. The
brokerage delta is 0 for ``HOLD``, ``-modify_shares`` for either sell
action, and ``+modify_shares`` for ``BUY``.

A fund-level ``HOLD_AND_REMOVE`` that already expresses the same sale
will be counted again if this first loop still sees
``SELL_REMOVE_SHARES``. Pattern id
``sell-remove-changes-portfolio-shares``.

Any shares of the fund pool still unallocated after that loop go to
``FLOAT`` allocations in proportion to position value. Each FLOAT is
quantized alone; the last FLOAT receives the leftover so the assigned
shares still sum to the unallocated count. With no ``FLOAT`` position
value, the function returns.

A second apply
--------------

``reset_portfolio_to_value`` sets ``portfolio_shares`` from the
position value still stored. A sale that exists only as
``modify_shares`` is not in that value. Running
``apply_portfolio_share_action`` again, before the brokerage sale is
synced, rebuilds the fund from the unsold book and drops a cut that
had assumed the sale.

Scheduling
----------

The owner places trades on Mondays during market hours. Spread a large
order across more than one of those sessions. The holding-period test
and the wash window both use the session the order goes out, not the
day the version row was edited.
