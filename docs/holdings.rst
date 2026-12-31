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
   through ``StatementParser``. Each opening buy is dated on the
   statement day from the filename. That row stands for shares already
   held as of the statement. Activity files only contain trades after
   that day. An as-of cost-basis query dated before the statement still
   counts those opening buys. Dropping the statement for a date before
   the statement day would treat the account as empty even though the
   shares were already held.
2. ``activity`` documents run after that, ordered by ``order``, then
   ``created_at``, through ``ActivityParser``. Aliases map discoverable
   symbols such as CUSIPs onto ticker symbols.

``Position.add_split`` and ``Position.add_distribution`` rescale buys,
available lots, and sale lots into the new share units. A reverse split
or merger that changes the ticker moves the in-memory position from the
old symbol to the new one (``PositionSet.add_split``). That parse also
records the old-to-new mapping on the ``PositionSet``.

``sync_positions`` writes that set. For each symbol it gets or creates a
``HoldingAccountPosition``, then calls ``sync_position_actions``,
``sync_position_sales``, ``shore_up_buy_actions``, and
``sync_position_generations``. It then stores ``quantity`` and
``cost_basis``. Actions and sales are rewritten from the parsed
position, so stored rows stay in the current split- and
distribution-adjusted units. ``sync_symbol_renames`` writes each
observed old-to-new mapping onto ``HoldingAccountSymbolRename``,
alongside ``HoldingAccount.aliases_dict``. After a rename, the old
symbol is absent from the parse and that ``HoldingAccountPosition`` is
deleted, which drops its actions, sales, and generations. History for
the renamed holding lives on the new symbol. The rename row stays, so
an older allocation to the previous ticker can still find that live
position. An empty parse does not delete stored positions.

Append-only action sync would skip rows dated on or before the latest
stored date. A later split would then leave earlier buys in pre-split
quantities beside later sells in post-split quantities.
``shore_up_buy_actions`` and any FIFO replay of those stored rows would
mix the two units and would not match live ``position.cost_basis``.
Rewriting on sync keeps one unit. See ``split-adjusted-position-sync``.

Existing rows written by the old append-only sync are not rewritten
automatically on deploy. After deploying this change, run
``parse_positions`` once per holding account, from the admin action or
``POST /api/v1/holding_accounts/{id}/parse_positions/``, so stored
actions and sales are rewritten in split-adjusted units, any stale
renamed-symbol positions are cleaned up, and reverse-split or merger
renames are recorded in ``HoldingAccountSymbolRename``.

When a reverse split or merger deletes the old symbol's
``HoldingAccountPosition``, its manual ``ticker`` foreign-key link is
deleted with it. The new symbol's row starts with ``ticker = NULL``
until it is relinked in Django admin. Until that relink,
``HoldingAccount.positions_by_ticker`` and
``funds.funds.allocate_from_position`` skip the position.

``shore_up_buy_actions`` walks buys FIFO against total sale quantity and
sets ``remaining_quantity``.

``cost_basis_as_of`` FIFO-replays stored ``HoldingAccountAction`` rows
through a date. It reads the statement date from the document filename
in Postgres and does not open the uploaded file. If that filename does
not match ``statement-MMDDYYYY-...``, the helper treats the statement
date as missing and still returns remaining cost. An allocated symbol
that is no longer a live ``ticker_symbol`` is resolved through
``HoldingAccountSymbolRename``, including a chain such as ``A`` to
``B`` to ``C``. A cycle stops. Resolved position primary keys are
deduplicated, so asking for both the old and new ticker counts that
holding once. HTTP serializers and views use this stored state. They
do not reparse ``HoldingAccountDocument`` files from disk on a request.

Purpose and assumptions
-----------------------

These are the claims the synced models and helpers rely on. Challenge
them here if the brokerage files or the product meaning change.

``HoldingAccountPosition`` is the current book for one symbol in one
account. ``quantity`` and ``cost_basis`` are the live parsed totals
after the latest ``sync_positions``. The row is keyed by
``ticker_symbol``. After a reverse split or merger rename, that key is
the new symbol.

``HoldingAccountAction`` is one buy or sell. After sync, ``quantity``
and ``price`` are in the latest split- and distribution-adjusted share
units, including trades that originally printed in older units.
``quantity * price`` is the dollar amount of that trade and does not
change when units are rescaled. ``remaining_quantity`` is the unsold
remainder of a buy after FIFO against stored sale quantity.

``HoldingAccountSale`` is one FIFO lot match: which buy lot a sale
consumed, in those same current share units. Sale profit uses those
adjusted quantities and prices.

``HoldingAccountGeneration`` is a cash event on the position. Its
``cost_basis`` is the remaining purchase cost at the event date, as
parsed then. Later splits do not rewrite stored generations.

The HTTP API exposes account-level ledger rows on
``GET /api/v1/holding_account_positions/{id}/actions/``,
``.../sales/``, ``.../generations/``, and ``.../available_lots/``.
Those endpoints return synced Postgres rows for one position. They do
not reopen uploaded documents. List
``GET /api/v1/holding_account_positions`` can filter by
``ticker`` and ``portfolio`` to find position ids without scanning
every holding account.

``sync_positions`` exists so Postgres can answer later questions
without opening uploaded files. It assumes the parsed ``PositionSet``
is the full current book for that account. A non-empty parse that no
longer contains a symbol means that symbol is gone, including after a
rename. An empty parse is treated as "nothing was parsed", and stored
positions are left alone.

``cost_basis_as_of`` exists so an HTTP request can read remaining
purchase cost as of a date from Postgres. It FIFO-replays stored
actions. It assumes those actions are already in one share unit. It
returns dollars, not the share count the broker showed on that past
date. Stored historical quantities are current-unit quantities.

``holdings/trade_window.py`` exposes recent buys and sells for the
fund version UI. It SQL-filters the same synced rows to an inclusive
backward window ``[as_of - 30 days, as_of]`` (up to 31 calendar dates),
pre-aggregates per position, and resolves allocation tickers through
``HoldingAccountSymbolRename``. Default ``as_of`` is
``timezone.localdate()`` (Django ``TIME_ZONE``). The window is not the
symmetric ±30 days around a sale session in :doc:`sale-review`; pass
``as_of`` from the client when the UI anchors on a planned trade date.
Closed fund versions still read **live** brokerage dates for the
portfolio, not trades limited to that version's calendar.

What counts:

.. list-table::
   :header-rows: 1

   * - Event
     - Sets ``last_buy_on`` / ``last_sell_on``
   * - ``HoldingAccountAction`` ``buy`` (including Fidelity dividend reinvest)
     - buy
   * - ``HoldingAccountSale`` or ``action=sell`` (same calendar day deduped)
     - sell
   * - ``HoldingAccountGeneration`` dividend, interest, cap gain, ROC
     - no
   * - Fidelity credit/debit transfer activity rows
     - no
   * - Splits, reverse splits, mergers (reshape stored rows)
     - no
   * - Fund ``version_action`` / ``modify_shares`` plans
     - no

The fields are informational only.

Statement and activity assumptions:

* The latest statement by ``created_at`` is the opening snapshot.
* The statement date is the filename segment after the first hyphen,
  as ``MMDDYYYY``. The file body is not the date source.
* Each statement holding becomes one buy dated on that statement day.
* That opening buy stands for shares already held on the statement
  day, and also on earlier days. Activity files only contain trades
  after the statement. An as-of date before the statement still
  includes those opening buys. Dropping the statement for such a date
  would report zero cost even though the shares were already held.
* Any stored action dated exactly on the statement day is treated as
  one of those opening buys when the as-of date is before the
  statement.
* Activity documents are applied after the statement, ordered by
  ``order``, then ``created_at``.
* Same-day replay applies buys before sells.

Split, rename, and replay assumptions:

* A split, reverse split, merger split, or distribution changes share
  units and leaves dollar cost unchanged.
* After that corporate action, later trades in the activity file are
  already in the new units. Earlier in-memory lots are rescaled to
  match.
* A reverse split or merger rename moves the whole position to the new
  symbol. The old symbol is not kept as a second copy of the same
  lots. Deleting the old ``HoldingAccountPosition`` also deletes its
  manual ``ticker`` link. The new symbol's row starts with
  ``ticker = NULL`` until it is relinked in Django admin. Until then,
  ``positions_by_ticker`` and ``allocate_from_position`` skip it.
* ``HoldingAccountSymbolRename`` stores that old-to-new mapping when
  sync observes it. Purpose: older portfolio versions still allocate
  the ticker that was current when the version was snapshotted.
  Assumptions: a live position for the allocated symbol wins; otherwise
  the chain is followed to the current ticker; a cycle stops; OLD and
  NEW on the same lookup count the live position once. The mapping is
  recorded on ``parse_positions`` / ``sync_positions``. It is not
  inferred later from deleted rows. Pattern id
  ``symbol-rename-mapping``.
* Deploying this rewrite does not convert rows already stored by the
  old append-only sync, and it does not invent rename rows for
  accounts that have not been parsed since. Run ``parse_positions``
  once per holding account after deploy.
* A statement filename that does not contain ``-<MMDDYYYY>-`` does not
  fail an as-of cost or portfolio-version request. Parse still needs a
  real statement date.
* FIFO is the lot matching rule for remaining cost and for
  ``shore_up_buy_actions``.
* ``cost_basis_as_of`` can trust Postgres only after
  ``parse_and_sync_positions`` has written the latest documents.
* Serializers and views read that stored state. They do not reopen
  ``HoldingAccountDocument`` files from disk on the request. Document
  files can be missing from a web process that still has the database,
  and reparsing on each request would repeat statement and activity
  work that sync already did.

``HoldingAccountGeneration`` is a cash event on a position.
``HoldingAccountGeneration.Event`` is ``dividend``,
``long-term-cap-gain``, ``short-term-cap-gain``, ``interest``,
``royalty-payment``, ``return-of-capital``, ``foreign-tax``, or ``fee``.
A Fidelity row tagged interest is this event. It is parsed cashflow.
Portfolio sale interest is a different number. See :doc:`portfolio`.

Files are read by ``holdings/documents.py`` ``DocumentParser``. Uploads
land in ``data/holding_account_documents/``.

Where the Fidelity file comes from
----------------------------------

The owner opens Fidelity and downloads the activity CSV by hand. On that
same visit they read the cash and pending balances shown on the account
and enter those amounts as ``HoldingAccountCash`` rows (a name and a
total). Nothing in this repo logs into Fidelity or calls a brokerage
API, and the activity file does not carry those balances.

``ActivityParser`` reads the uploaded CSV. The weekly file is the
Activity & Orders export, named like ``stock-transactions-2026.csv``.
A statement file is a separate ``statement`` document and only seeds
opening buys. Its date comes from the filename. See
``statement-date-from-filename`` below.

Checked 2026-12-12. Fidelity still expects the account owner to download
that CSV:

* Fidelity staff, on 2026-03-20 and 2026-04-15, said there is no public
  API and pointed at Activity & Orders, Download, CSV.
  https://www.reddit.com/r/fidelityinvestments/comments/1rz0afd/fidelity_api/
  and
  https://www.reddit.com/r/fidelityinvestments/comments/1smkmd8/fidelity_could_really_use_a_retailaccess_api/
* OFX and Direct Connect are discontinued for automatic downloads and
  for a manual OFX or QFX file. Moneydance support, 2026-01-06 and
  2026-01-12.
  https://infinitekind.tenderapp.com/discussions/problems/114967-fidelity-downloads
  and
  https://infinitekind.tenderapp.com/discussions/online-banking/1252233-online-moneydance-access-to-fidelity-investments
* That same January 2026 thread says Fidelity had restricted Plaid, so
  a Plaid connection is not a dependable source. A 2026-12-04 page still
  claims one (https://candor.money/fidelity-mcp). Re-check before relying
  on it.
* Akoya is the approved sharing network (transactions API:
  https://docs.akoya.com/reference/transactions). Access is for a
  registered data recipient, not a personal key. Copilot's Fidelity
  notes, 2026-02-20, describe that feed as posted rows only, about one
  day late, refreshed once a day. Crypto and pension accounts are
  outside it, and investment accounts there do not yield the activity
  CSV this parser reads.
  https://help.copilot.money/en/articles/9828928-fidelity

A scripted browser login is outside this app. It would sit on Fidelity's
login and two-factor flow, and the CSV above is the file the parser
understands.

After the file is local
-----------------------

Upload it as an ``activity`` document, or replace the document already
stored. ``HoldingAccountDocumentViewSet`` includes update, and the
queryset stays limited to the signed-in user's accounts. Then ``POST``
``/api/v1/holding_accounts/{id}/parse_positions/`` (or the admin
``parse_positions`` action). Both only enqueue
``parse_and_sync_positions``.

Replace the existing activity document. A second document is parsed
again, after the others, ordered by ``order``, then ``created_at``.
When the CSV has an ``Account Number`` column and the parser was given
``account_number``, rows for other accounts are skipped.

``ActivityParser.parse_positions`` sorts rows by ``Run Date``, then by
action: buys, then sells, then long-term cap gains, then other rows,
with reinvestments last on that date.

Rows the parser records:

* ``YOU BOUGHT`` and ``REINVESTMENT`` become buys. ``You bought`` is a
  crypto buy and reads ``Price ($)``. Bond and CD buys (``BDS`` or
  ``CD`` in the action) divide quantity by 100.
* ``YOU SOLD`` and ``You sold`` become sales. Sale quantity on the row
  is negative and is stored positive. Crypto sales read ``Price ($)``.
* ``DIVIDEND RECEIVED`` and ``DIVIDEND ADJUSTMENT`` become dividend
  generations. ``LONG-TERM CAP GAIN`` and ``SHORT-TERM CAP GAIN`` become
  those generations. ``ROYALTY TR PYMT``, ``RETURN OF CAPITAL``,
  ``FOREIGN TAX PAID``, and ``FEE CHARGED`` become those events.
* ``INTEREST EARNED CASH`` becomes an ``interest`` generation on the
  symbol ``CASH``. ``MUNI TAXABLE INT`` and any other ``INTEREST`` row
  become ``interest`` on ``row_symbol``.
* ``DISTRIBUTION`` adds shares. A ``$0`` distribution of a symbol with
  no position is skipped. ``REDEMPTION PAYOUT`` is a sale, with the same
  bond and CD quantity adjustment as a buy. ``MERGER MER FROM`` and
  ``REVERSE SPLIT R/S FROM`` are splits. ``MERGER MER PAYOUT`` is a sale
  when ``Price`` is present, and is skipped when it is blank.
  ``IN LIEU OF FRX SHARE LEU PAYOUT`` sells the leftover pre-split
  quantity when that symbol is already held.

Rows the parser ignores: ``REINVESTMENT CASH`` (the pair of
``INTEREST EARNED``), electronic funds transfers, ``OTHER DEBIT`` and
``OTHER CREDIT`` transfers, brokerage transfers in either direction,
``REVERSE SPLIT R/S TO``, and ``EXPIRED``.

Any other action string raises ``AssertionError`` (``Unknown action``)
and fails the job.

``row_symbol`` uses the Symbol column when it is filled. A blank Symbol
takes the last parenthetical that is not the settlement label ``CASH``
or ``MARGIN``, otherwise the last action token, then
``HoldingAccountAlias``. ``YOU SOLD 714236106 (Cash)`` resolves through
the alias to ``PBT``.

What the file does not update:

* Cash and pending balances are copied from the Fidelity account page
  on the same visit as the CSV download. Each one is a
  ``HoldingAccountCash`` row. ``INTEREST EARNED CASH`` is a generation
  on symbol ``CASH``, not one of those rows.
* Prices come from ``update_tickers`` (``query_info`` and
  ``query_daily``), not from this CSV.
* Generations stay append-only by date. A generation dated on or before
  the latest stored generation is skipped. Actions and sales are
  rewritten from the latest parse so split-adjusted units stay
  consistent. See ``split-adjusted-position-sync`` below.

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
  ``statement_filename_date`` uses that same filename rule and does not
  open the file.
* ``split-adjusted-position-sync``. Sync rewrites actions and sales from
  the latest parse so stored rows stay in one share unit after splits,
  reverse splits, merger splits, and distributions. A rename deletes the
  old symbol's position. Generations stay append-only by date.
  ``reset_positions`` still clears stored actions, sales, and
  generations. Pattern id ``split-adjusted-position-sync``.
* ``symbol-rename-mapping``. Sync records reverse-split and merger
  renames so as-of cost and version figures can resolve an older
  allocated ticker to the live position. Pattern id
  ``symbol-rename-mapping``.
* ``action-list-rejects-earlier-dates``. ``ActionList.append`` rejects an
  action dated before the previous one. ``Position.add_buy`` then returns
  ``None``. ``Position.add_sale`` returns ``None`` and an empty
  ``SaleList``.
