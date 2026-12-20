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

``parse_positions`` accepts an optional ``as_of`` date. The statement is
kept only when its filename date is on or before that day, and activity
rows after that day are skipped. Version cost-basis figures use that
replay. Pattern id ``version-cost-basis-as-of``.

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
* Sync is per position and append-only. Actions, sales, and generations
  dated on or before the latest stored row of that kind are skipped. A
  new export adds later dates. A correction to an older row stays out
  until ``reset_positions`` and a fresh parse. See
  ``append-only-position-sync`` below.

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
