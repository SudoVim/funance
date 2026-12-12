Holdings
========

A ``HoldingAccount`` is one brokerage account. It belongs to a
``Portfolio``. It has cash rows, symbol aliases, uploaded Fidelity files,
and positions.

Two layers
----------

``holdings/positions/`` is in-memory math. It is not a Django app. The
types are ``Position``, ``PositionAction``, ``PositionSale``,
``PositionGeneration``, ``ActionList``, ``SaleList``, ``GenerationList``,
``PositionSet``, and ``AvailablePurchases``. ``UniqueList`` drops
duplicate entries. A ``PositionAction`` key is ``(date, action, quantity,
price)``.

Postgres stores the result on ``HoldingAccountPosition``,
``HoldingAccountAction``, ``HoldingAccountSale``, and
``HoldingAccountGeneration``. Brokerage size is
``HoldingAccountPosition.quantity``. A position's ``ticker`` foreign key
can be null. ``value`` is null without a price.

Parse, then sync
----------------

``holdings/account.py`` ``parse_positions`` builds a ``PositionSet``:

1. The latest ``statement`` document, if one exists, seeds opening buys
   through ``StatementParser``.
2. ``activity`` documents run after that, ordered by ``order``, then
   ``created_at``, through ``ActivityParser``. Aliases map discoverable
   symbols such as CUSIPs onto ticker symbols.

``sync_positions`` writes that set. For each symbol it gets or creates a
``HoldingAccountPosition``, then calls ``sync_position_actions``,
``sync_position_sales``, ``shore_up_buy_actions``, and
``sync_position_generations``. It then stores ``quantity`` and
``cost_basis``.

``shore_up_buy_actions`` walks buys FIFO against total sale quantity and
sets ``remaining_quantity``.

``HoldingAccountGeneration`` is a cash event on a position.
``HoldingAccountGeneration.Event`` is ``dividend``,
``long-term-cap-gain``, ``short-term-cap-gain``, ``interest``,
``royalty-payment``, ``return-of-capital``, ``foreign-tax``, or ``fee``.
A Fidelity row tagged interest is this event. It is parsed cashflow.
Portfolio sale interest is a different number. See :doc:`portfolio`.

Files are read by ``holdings/documents.py`` ``DocumentParser``. Uploads
land in ``data/holding_account_documents/``.

Admin and API entry points
--------------------------

``HoldingAccountAdmin.change_actions`` is ``reset_positions``,
``parse_positions``, and ``update_tickers``.

``reset_positions`` deletes that account's actions, sales, and
generations. It leaves the position rows. It does not parse documents.
The docstring on the admin method still says that it parses. Read the
body.

``parse_positions`` on the admin, and ``POST``
``/api/v1/holding_accounts/{id}/parse_positions/``, only enqueue
``parse_and_sync_positions`` on the ``low`` queue. The function of the
same name in ``holdings/account.py`` is the parser. The admin method is
the enqueue.

``update_tickers`` enqueues ``query_info`` and ``query_daily`` for tickers
held in the account. See :doc:`tickers`.

Non-obvious notes
-----------------

* ``statement-date-from-filename``. ``StatementParser.parse_positions``
  reads the statement date from the filename segment after the first
  hyphen, as ``%m%d%Y``, not from the file body.
* ``append-only-position-sync``. Sync skips actions, sales, and
  generations on or before the latest stored date. A re-parse does not
  rewrite that history. ``reset_positions`` is how stored actions, sales,
  and generations are cleared.
* ``action-list-rejects-earlier-dates``. ``ActionList.append`` rejects an
  action dated before the previous one. ``Position.add_buy`` then returns
  ``None``. ``Position.add_sale`` returns ``None`` and an empty
  ``SaleList``.
