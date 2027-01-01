# AGENTS.md

Funance tracks brokerage purchases over time and turns them into fund and portfolio performance. This repo is the Django backend. Django admin is still the operational UI for apply buttons and allocation edits. The React app is the sibling repo `SudoVim/funance-ui` at `~/projects/funance-ui`. Local CORS allows `localhost:3000`, `3001`, and `5173`, and any `http://localhost:<port>` or `http://127.0.0.1:<port>` origin. On that machine the UI is served at `http://127.0.0.1:5174`.

## Layout

| Path | Role |
| --- | --- |
| `funance/` | Settings, root URLs, Elasticsearch client, RQ scheduler command, reporting catalog (`funance/reporting.py`) |
| `api/` | Mounts `/api/v1/` |
| `accounts/` | Custom user model `Account` (`AUTH_USER_MODEL`) |
| `tickers/` | One row per symbol. PK is `symbol` (max 10). `current_price` is denormalized here |
| `funds/` | Funds, versions, allocations, confidence, version actions |
| `funds/portfolio/` | `Portfolio`, `PortfolioVersion`, and performance periods (`PortfolioWeek`, `PortfolioMonth`, `PortfolioQuarter` on abstract `PortfolioPerformancePeriod`). Not its own Django app. Re-exported from `funds/models.py` via `import *` |
| `holdings/` | Brokerage accounts, documents, positions, and the Fidelity parsers |
| `holdings/positions/` | In-memory position math (`Position`, `PositionAction`, sales, generations). Not Django models |
| `subs/SudoVim/funance-data` | Git submodule. Package `funance_data`: Elasticsearch stores for ticker info and daily OHLC |
| `subs/SudoVim/django-helpers` | Git submodule. Package `django_helpers`: admin base classes, prefetch helper, admin links |
| `docs/` | Sphinx reference for coding agents. Start at `docs/index.rst`. `make docs` writes HTML to `docs/_build/html` |
| `docs/patterns/` | Non-obvious patterns. The note is the behavior. Use it, and update it in the same change |
| `.notes/portfolio/` | Gitignored local history of portfolio and position discussions. Read it before trade or version-action advice. The method, with no account, is `docs/sale-review.rst` |

Historical prices are not in Postgres. `Ticker.daily` / `Ticker.info` read `funance_data` (`TickerDailyStore`, `TickerInfoStore`). `./index.py` creates those indices. It does not start Django. Django copies ES settings into `funance_data` config only after settings load.

## Domain

A `Portfolio` owns `Fund`s and `HoldingAccount`s. A holding account is a brokerage account: cash rows, symbol aliases, uploaded Fidelity statement/activity files, and positions.

Positions are parsed, then stored:

- Latest `statement` document seeds opening buys (`holdings/fidelity.py` `StatementParser`). The statement date is parsed from the filename (`-<MMDDYYYY>-`), not the file body. Those buys are dated on the statement day and stand for holdings already held then. Activity files only contain trades after the statement. An as-of cost-basis query dated before the statement still includes those opening buys.
- `activity` documents are applied after that, ordered by `order`, then `created_at` (`ActivityParser`). Aliases map discoverable symbols (CUSIPs and the like) onto ticker symbols. Splits, reverse splits, merger splits, and distributions rescale in-memory buys, sells, and sale lots so later trades stay in the new share units.
- `holdings/account.py` writes the in-memory `PositionSet` onto `HoldingAccountPosition`, `HoldingAccountAction`, `HoldingAccountSale`, and `HoldingAccountGeneration`.

`sync_positions` rewrites stored actions and sales from the latest parse so every row is in the current split- and distribution-adjusted share units. Append-only syncing would leave earlier buys in pre-split units beside later sells in post-split units, and FIFO replay of those mixed rows would not match live `position.cost_basis`. A reverse split or merger that renames a ticker moves the live position onto the new symbol; sync then deletes the old symbol's `HoldingAccountPosition` so its actions and sales are not left orphaned or double-counted. Sync also records the old-to-new mapping on `HoldingAccountSymbolRename`, alongside `account.aliases_dict`. Generations stay append-only by date. An empty parse does not delete stored positions. Admin `reset_positions` deletes that account's actions, sales, and generations (it does not re-parse, and it leaves the position rows). `parse_positions` only enqueues `parse_and_sync_positions`. `shore_up_buy_actions` then walks buys FIFO against total sale quantity and sets `remaining_quantity`. Historical cost basis is `holdings.account.cost_basis_as_of`, which FIFO-replays stored `HoldingAccountAction` rows. An allocated symbol that is no longer live is resolved through the rename mapping, including a chain `A -> B -> C`, stopping on a cycle, and counting a resolved position once if both the old and new ticker are requested. API serializers and views read that Postgres state. They do not reopen `HoldingAccountDocument` files on an HTTP request. A statement filename that does not match `statement-MMDDYYYY-...` does not 500 as-of cost or the portfolio version API. Pattern ids `split-adjusted-position-sync` and `symbol-rename-mapping`. The purpose of each synced model and helper, and the assumptions those helpers rely on, are listed in `docs/holdings.rst` under "Purpose and assumptions". Challenge those claims there. Existing rows written by the old append-only sync are not rewritten automatically on deploy, and rename rows are not invented for accounts that have not been parsed since. After deploying this change, run `parse_positions` once per holding account (admin action or API endpoint) so stored actions and sales are rewritten in split-adjusted units, any stale renamed-symbol positions are cleaned up, and reverse-split or merger renames are recorded. When a reverse split or merger deletes the old symbol's `HoldingAccountPosition`, its manual `ticker` FK link is deleted with it, and the new symbol's row starts with `ticker = NULL` until relinked in Django admin. Until relinked, `HoldingAccount.positions_by_ticker` and `allocate_from_position` skip it.

`HoldingAccountGeneration` is a cash event on a position (dividend, cap gain, fee, royalty, return of capital, or a Fidelity row tagged `interest`). That event type is real parsed cashflow.

Fund and portfolio **shares** are allocation units (fund version default 1000, portfolio default 10000), not brokerage share counts. Brokerage size is `HoldingAccountPosition.quantity`.

`Fund` and `Portfolio` each point at an `active_version`. Versions form a parent chain. Admin action `create_new_versions` snapshots the current portfolio version and versions each fund. `funds.funds.activate` marks one `FundVersion` active.

Confidence is live. Allocations carry weekly, monthly, and quarterly confidence. Those roll up to suggested portfolio-share changes (`confidence_shift_percentage`, `funds/confidence.py`). Do not confuse this with interest.

Version actions (`funds/version_actions.py`) use two vocabularies. A fund version is `FLOAT`, `HOLD`, `ADD`, `HOLD_AND_ADD`, `REMOVE`, or `HOLD_AND_REMOVE`. `FLOAT` writes nothing. `HOLD` and the `HOLD_AND_*` cases call `reset_portfolio_to_value` first; `HOLD` then adds 0, so leftover fund `modify_shares` does not add or remove shares after that reset. An allocation is `FLOAT`, `HOLD`, `SELL_REALLOCATE_SHARES`, `SELL_REMOVE_SHARES`, or `BUY`. Allocation names are not `HOLD_AND_ADD` or `HOLD_AND_REMOVE`. Apply does not place the brokerage order. `BUY` and `SELL_REMOVE_SHARES` also change the fund's `portfolio_shares`, including when the fund action is `HOLD`. `SELL_REALLOCATE_SHARES` does not. Fund `modify_shares` counts portfolio allocation units. Allocation `modify_shares` counts brokerage shares. See `docs/funds.rst` and pattern `sell-remove-changes-portfolio-shares`.

Performance sync (`funds/portfolio/performance.py`) writes week, month, and quarter rows (`PortfolioWeek`, `PortfolioMonth`, `PortfolioQuarter`) with profit, generation profit, and net cost basis from holding-account activity. It also writes `sale_interest`; see below. Admin and API `sync_performance` enqueue all three.

Portfolio version figures (`funds/portfolio/version_figures.py`) return `sale_revenue`, `dividend_revenue`, `start_cost_basis`, `current_cost_basis`, `cost_basis_change`, and `value_change_ex_basis`. Sale and dividend revenue are account-wide for the version window. Cost basis is remaining purchase cost of that version's allocated tickers, matched by `ticker_symbol` so a position with a null `ticker` FK still counts. An older version that still allocates a pre-rename ticker follows `HoldingAccountSymbolRename` to the live position, and allocating both the old and new ticker counts that position once. Start cost is the day before `started_at`. A closed version's current cost is through `ended_at`. An open version uses the stored book. Both ends FIFO-replay synced Postgres `HoldingAccountAction` rows, the same dollars as `holdings.account.cost_basis_as_of`. They do not open `HoldingAccountDocument` files. `GET /api/v1/portfolio_versions` loads one cost book per portfolio for the page. `create_new_versions` puts the same timestamp on the previous `ended_at` and the next `started_at`, so a sale on that calendar day is in both windows, while the next version's start cost still excludes that day's trades. Pattern ids `version-cost-basis-as-of` and `symbol-rename-mapping`. Purpose and assumptions are in `docs/funds.rst`. Challenge those claims there.

## Where behavior is triggered

Django admin (`/admin`, no trailing slash in the URLconf) is the operational UI for apply buttons and allocation edits. The React client is `~/projects/funance-ui`. Admins subclass `django_helpers.admin.DHModelAdmin`. List columns like `position_value|dollars` are django-helpers formatters, not model fields. Change actions call module-level functions:

- Holding account: `reset_positions` (delete parsed rows), `parse_positions` (enqueue sync), `update_tickers`
- Ticker: `query_latest` (RQ jobs `query_info` / `query_daily`, then `update_price`)
- Fund version: allocate from positions, reset portfolio shares to value, apply share actions
- Portfolio: update tickers, sync performance (weeks/months/quarters), create new versions, reset shares to value

Background work is django-rq, not Celery. Queues are `default` and `low` (`funance/settings.py`). Jobs use `@job` and `.delay()`. Celery is a dependency and is unused. `funance/schedules.py` defines `register_schedules`; `run_scheduler` calls it at startup (for example weekly `sync_auto_fund_template_targets_job` for templates with `auto_sync_targets`). Pattern id `fund-template-auto-sync`.

`GET /healthz` returns 200 when the process can serve requests. It does not require authentication, and it does not depend on `ALLOWED_HOSTS` matching the probe Host. `/admin` stays the admin entry point. Pattern id `healthz-readiness`.

The REST API is thin. Knox token auth. Settings set the authentication class and a page size of 100, and do not set `DEFAULT_PERMISSION_CLASSES`. Views that need a user set `IsAuthenticated` themselves.

- `POST /api/v1/accounts/login`, `logout`, `logoutall`; `GET /api/v1/accounts/account`
- `/api/v1/funds/` and `/api/v1/holding_accounts/`: list, retrieve, create, update. Querysets are limited to `request.user`. Create sets `owner`. No delete mixin.

`FundSerializer` lists `shares`, which is not a field on `Fund` (it lives on `FundVersion`). Do not treat the serializers as a complete view of the models.

## Dev environment

Python `>=3.14,<3.15`. Dependencies are `pyproject.toml` plus `uv.lock` (`uv sync --locked`). `README.md` and `scripts/build.sh` still describe pipenv, `requirements.txt`, and Python 3.10. Follow this file for setup. When you edit either of those two files, update the sections you change so they match this setup.

`make build` / `make run` use Docker Compose:

- `web`: compose runs Django `runserver` on port **8005**. The image command is gunicorn on that port. Source is bind-mounted at `/code`.
- `db`: Postgres 14. Database `postgres`, user `postgres`, password `password`. Host is `db` unless `DB_HOST` is set.
- `redis`: Redis 6. Cache and both RQ queues use `REDIS_URL` (default `redis://redis:6379`). Cache timeout is `None`.
- `worker`: `python manage.py rqworker-pool default low --num-workers 2`
- `scheduler`: `python manage.py run_scheduler`
- `elastic`: Elasticsearch 8.13.0, single-node. Compose sets `xpack.security.enabled=false` so a fresh pull of that image answers HTTP on 9200 and accepts the empty password. Settings default to `http://elastic:9200`, user `elastic`, empty password, index prefix `funance-`. Pattern id `elasticsearch-http`.

The app image is multi-stage. `PYTHON_VERSION` (default `3.14`) selects both the uv builder tag and `python:${PYTHON_VERSION}-slim-trixie`. By default it runs `uv sync --locked --no-default-groups --group test` (runtime plus factory-boy/tblib for `make test`) and copies only `/opt/venv` into the runtime image. Lint tools stay on the host via `make format` / `make lint`. Pass `--build-arg UV_NO_DEV=0` to install every dependency group in the image. The runtime command is gunicorn on port 8005 with `DEBUG` off. It writes an access line per request. An unhandled exception, including the traceback, goes to stderr and is not mailed. `collectstatic` runs at build time so WhiteNoise can serve admin static. Compose overrides `web` to `runserver` and sets `DEBUG` on, which keeps Django's console logging.

`uv sync` does not install the submodules. The image copies `funance_data` and `django_helpers` out of those checkouts, so a container started without a bind mount can import them. CI checks the submodules out (`submodules: recursive`) and does not put them on `PYTHONPATH`. `funance/settings.py` imports `funance_data` at startup, so Django commands fail until both packages import. Check out the submodules first. Each package lives at the submodule root. The repo-root symlinks `funance_data` and `django_helpers` point at those trees, which is how host and CI imports resolve. `PYTHONPATH` can also list `subs/SudoVim/funance-data` and `subs/SudoVim/django-helpers`.

Money is `Decimal`. Most money columns are `max_digits=32`, `decimal_places=8`. Cash totals use 4 decimal places. Parsers quantize prices to 8 places. Do not use `float`.

`HoldingAccount.currency` stores `US` (label `USD`). `Ticker.symbol` is max 10 characters; `HoldingAccountPosition.ticker_symbol` and aliases allow 16. A position's `ticker` FK can be null; `value` is null without a price.

Uploaded statements land under `data/holding_account_documents/` (`data/*` is gitignored).

## Commands

Makefile targets (Docker for app/test; host `uv` for format, lint, and docs):

```bash
make build          # docker compose build
make run            # compose up (web, db, redis, worker, scheduler, elastic)
make migrate        # manage.py migrate
make migrations     # manage.py makemigrations
make bash           # shell in the web container; run ./index.py and createsuperuser here
make shell          # Django shell, not bash
make format         # host: ruff check --select I --fix, then ruff format
make lint           # host: ruff check, then basedpyright --warnings
make test           # manage.py test (in compose)
make test-fast      # manage.py test --parallel (in compose)
make fastci         # format, lint, test-fast
make docs           # host: sphinx-build -W HTML into docs/_build/html
```

Host-side, matching CI (Postgres must be reachable; set `DB_HOST` if it is not `db`):

```bash
uv sync --locked
uv run ruff check --select I
uv run ruff format --check
uv run ruff check
uv run basedpyright --warnings
uv run python manage.py makemigrations --check
uv run python manage.py test --noinput
uv run sphinx-build -W -b html docs docs/_build/html
```

## CI

`.github/workflows/django.yml` runs on every push. Ubuntu 22.04, Python 3.14, Postgres 14, `DB_HOST=127.0.0.1`, submodules checked out. No Redis or Elasticsearch services. Steps are the host-side commands above, in that order. Do not hand-edit migrations; `makemigrations --check` must pass. `make migrations` is how to generate them. Ruff excludes `migrations/`.

`.github/workflows/docs.yml` publishes the Sphinx HTML to Netlify. A pull request gets a preview at `pr-<number>--<site>.netlify.app`. That address stays up. Netlify keeps the latest deploy for the preview and deletes older deploys after 30 days. A push to `master` publishes the production site. The site id and auth token are GitHub secrets `NETLIFY_SITE_ID` and `NETLIFY_AUTH_TOKEN`.

Dependabot updates GitHub Actions and uv weekly.

## Conventions

- Domain functions in `funds/funds.py`, `funds/portfolio/portfolio.py`, and `holdings/account.py` are module-level and take the model instance as `self`, including the RQ jobs. Keep that shape when editing those modules.
- Prefetch before walking `position_value`, confidence, or portfolio totals. Models expose `Prefetch` classes built with `django_helpers.prefetch` and combined with `|`. `FundVersionAllocation.Prefetch` is the class `FuncVersionAllocationPrefetch` (the name is misspelled). Do not rename it in passing.
- In-memory lists (`UniqueList`) drop duplicates. A `PositionAction` key is `(date, action, quantity, price)`. `ActionList.append` also rejects an action dated before the previous one. `add_buy` then returns `None`; `add_sale` returns `(None, SaleList())`.
- Formatting and lint are Ruff. `make format` fixes import order (`I`) and formats. Black is installed and unused by the Makefile and CI. Ruff ignores `F401`, `F403`, and `E741` everywhere, and `F841` in `test_*.py`.
- Typecheck with `basedpyright --warnings`. `mypy.ini` exists; CI does not run mypy. `pyrightconfig.json` excludes tests, factories, migrations, `subs/`, `funance_data`, and `django_helpers`, and turns off several reports (`Any`, unused parameters, import cycles). Use `typing_extensions.override`. `manage.py` and `funance/wsgi.py` apply `django_stubs_ext.monkeypatch()` so gunicorn can import the django-helpers admin types.
- `notes/` is scratch, not documentation. Proposed work is a GitHub issue.
- `.notes/portfolio/` is the local history of portfolio and position discussions: what was bought, sold, or deferred, and why. `.notes` is in `.gitignore`. Read those notes before advising on trades or explaining why the active version's actions are set. The database is the current state. After a session changes that plan, add `YYYY-MM-DD-topic.md` there. Do not commit those notes or copy them into `docs/` (the docs site is published). The method for that review, with no account, is `docs/sale-review.rst`.
- Reporting facts for an application come from the function named in `funance/reporting.py`. That function is the source of truth. Call it, or `report_for(application)`. A fact it does not return is added to that function, with a test. Do not assemble a second report. Pattern id `reporting-application`.
- Non-obvious patterns live in `docs/patterns/`, and each note says that it is non-obvious. The note is the behavior. Use it. When a change alters that behavior, update the note in the same change. The review of that change is where it gets corrected.
- `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DB_PASSWORD`, and `REDIS_URL` come from the environment. Unset `DEBUG` stays on for host and CI. The image sets `DEBUG` off, and compose turns it back on for local `runserver`. With `DEBUG` on, unset `SECRET_KEY` and `DB_PASSWORD` use the local insecure key and `password`. With `DEBUG` off, a blank `SECRET_KEY` or `DB_PASSWORD` refuses to start. Do not commit real secrets. `.env` stays untracked. Pattern id `deploy-env`.

## GitHub issues

Proposed work is tracked as GitHub issues. There is no in-repo roadmap for agents to claim or launch from.

At the start or the end of a session, check the open issues (for example with `gh issue list` or the GitHub API) and remind Michael of them. Briefly list each issue's number and title. Leave pull requests out of that list.

Do not pick up, claim, or start work on an issue unless Michael asks. Issues are not an automatic launch set.

## Owner rules

- Add or update tests for behavior you change. Existing tests stay.
- Split work into small, individually reviewable PRs.
- Keep PR descriptions to a few lines: what changed, and anything the reviewer needs to know.
