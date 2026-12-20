HTTP API
========

``GET /healthz`` returns 200 when the process can serve requests. It
does not require authentication, and a Host that is not in
``ALLOWED_HOSTS`` still gets 200. Pattern id ``healthz-readiness``.

Routes mount at ``/api/v1/``. ``api/urls.py`` builds one DRF router from
``funds.api.register_routes`` and ``holdings.api.register_routes``, then
includes ``accounts.api``. Knox token auth. Settings set the
authentication class and a page size of 100, and do not set
``DEFAULT_PERMISSION_CLASSES``. Views that need a user set
``IsAuthenticated`` themselves.

Querysets that take an owner are limited to ``request.user``. Create
sets ``owner``. There is no delete mixin on these viewsets.

Accounts, in ``accounts/api.py``:

* ``POST /api/v1/accounts/login``
* ``POST /api/v1/accounts/logout``
* ``POST /api/v1/accounts/logoutall``
* ``GET /api/v1/accounts/account``

Funds, from ``funds/api.py``:

* ``funds`` — list, retrieve, create, update.
* ``fund_versions`` — list, retrieve, update. Detail ``POST`` actions:
  ``apply_portfolio_share_action``, ``apply_version_actions``,
  ``allocate_from_positions``, ``reset_portfolio_to_value``.
* ``fund_version_allocations`` — list, retrieve, update.
* ``portfolios`` — list and retrieve. Detail ``POST``:
  ``update_tickers``, ``sync_performance``, ``create_new_versions``.
  Detail ``GET``: ``available_interest``,
  ``funds/{fund_id}/activity``,
  ``funds/{fund_id}/tickers/{symbol}/activity``, and
  ``funds/{fund_id}/tickers/{symbol}/available_interest``.
* ``portfolio_versions``, ``portfolio_weeks``, ``portfolio_months``,
  ``portfolio_quarters`` — list and retrieve.

Holdings, from ``holdings/api.py``:

* ``holding_accounts`` — list, retrieve, create, update. Detail ``POST``:
  ``parse_positions`` (enqueues ``parse_and_sync_positions``) and
  ``update_tickers``.
* ``holding_account_documents`` — list, retrieve, create, update.
* ``holding_account_cash`` — list, retrieve, create, update.
* ``holding_account_positions`` — list and retrieve. ``open=true`` keeps
  rows with ``quantity`` greater than zero. ``cost_basis`` is the value
  ``sync_positions`` stored on the position. As-of remaining cost is
  ``holdings.account.cost_basis_as_of``, which FIFO-replays stored
  actions. Serializers and views read Postgres. They do not reopen
  uploaded statement or activity files on the request.

Serializers are not a complete view of the models.
``FundSerializer`` includes ``portfolio_shares``, ``position_value``,
``budget``, and ``budget_delta``. Those are properties on ``Fund`` that
read the active ``FundVersion``. They are not columns on ``Fund``.
Pattern id ``fund-serializer-version-properties``. Computed decimals
that can raise use ``safe_decimal`` (``SafeDecimalField``) in
``funds/serializers.py``. ``FundSerializer`` declares ``DecimalField``
for those four properties. Related ids in request bodies use
``RelatedIdField`` in ``api/fields.py``.
