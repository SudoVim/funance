# AGENTS.md

Funance tracks brokerage purchases over time and turns them into fund and portfolio performance. This repo is the Django backend. The working UI is Django admin. A separate frontend is not in this tree (CORS allows `localhost:3000`, `3001`, and `5173`).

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
| `roadmap/` | Claimable work items and ongoing efforts. See Roadmap and ongoing efforts |
| `docs/` | Sphinx reference for coding agents. Start at `docs/index.rst`. `make docs` writes HTML to `docs/_build/html` |
| `docs/patterns/` | Non-obvious patterns. The note is the behavior. Use it, and update it in the same change |
| `.notes/portfolio/` | Gitignored local history of portfolio and position discussions. Read it before trade or version-action advice. The method, with no account, is `docs/sale-review.rst` |

Historical prices are not in Postgres. `Ticker.daily` / `Ticker.info` read `funance_data` (`TickerDailyStore`, `TickerInfoStore`). `./index.py` creates those indices. It does not start Django. Django copies ES settings into `funance_data` config only after settings load.

## Domain

A `Portfolio` owns `Fund`s and `HoldingAccount`s. A holding account is a brokerage account: cash rows, symbol aliases, uploaded Fidelity statement/activity files, and positions.

Positions are parsed, then stored:

- Latest `statement` document seeds opening buys (`holdings/fidelity.py` `StatementParser`). The statement date is parsed from the filename (`-<MMDDYYYY>-`), not the file body.
- `activity` documents are applied after that, ordered by `order`, then `created_at` (`ActivityParser`). Aliases map discoverable symbols (CUSIPs and the like) onto ticker symbols.
- `holdings/account.py` writes the in-memory `PositionSet` onto `HoldingAccountPosition`, `HoldingAccountAction`, `HoldingAccountSale`, and `HoldingAccountGeneration`.

Sync is append-only by date. Actions and sales on or before the latest stored date are skipped, so a re-parse does not rewrite history. Admin `reset_positions` deletes that account's actions, sales, and generations (it does not re-parse, and it leaves the position rows). `parse_positions` only enqueues `parse_and_sync_positions`. `shore_up_buy_actions` then walks buys FIFO against total sale quantity and sets `remaining_quantity`.

`HoldingAccountGeneration` is a cash event on a position (dividend, cap gain, fee, royalty, return of capital, or a Fidelity row tagged `interest`). That event type is real parsed cashflow.

Fund and portfolio **shares** are allocation units (fund version default 1000, portfolio default 10000), not brokerage share counts. Brokerage size is `HoldingAccountPosition.quantity`.

`Fund` and `Portfolio` each point at an `active_version`. Versions form a parent chain. Admin action `create_new_versions` snapshots the current portfolio version and versions each fund. `funds.funds.activate` marks one `FundVersion` active.

Confidence is live. Allocations carry weekly, monthly, and quarterly confidence. Those roll up to suggested portfolio-share changes (`confidence_shift_percentage`, `funds/confidence.py`). Do not confuse this with interest.

Version actions (`funds/version_actions.py`): a fund version can `ADD` or `REMOVE` portfolio shares. An allocation can `FLOAT`, `HOLD`, `SELL_REALLOCATE_SHARES`, `SELL_REMOVE_SHARES`, or `BUY`.

Performance sync (`funds/portfolio/performance.py`) writes week, month, and quarter rows (`PortfolioWeek`, `PortfolioMonth`, `PortfolioQuarter`) with profit, generation profit, and net cost basis from holding-account activity. It also writes `sale_interest`; see below. Admin and API `sync_performance` enqueue all three.

## Where behavior is triggered

Django admin (`/admin`, no trailing slash in the URLconf) is the operational UI. Admins subclass `django_helpers.admin.DHModelAdmin`. List columns like `position_value|dollars` are django-helpers formatters, not model fields. Change actions call module-level functions:

- Holding account: `reset_positions` (delete parsed rows), `parse_positions` (enqueue sync), `update_tickers`
- Ticker: `query_latest` (RQ jobs `query_info` / `query_daily`, then `update_price`)
- Fund version: allocate from positions, reset portfolio shares to value, apply share actions
- Portfolio: update tickers, sync performance (weeks/months/quarters), create new versions, reset shares to value

Background work is django-rq, not Celery. Queues are `default` and `low` (`funance/settings.py`). Jobs use `@job` and `.delay()`. Celery is a dependency and is unused. `funance/schedules.py` is imported by `run_scheduler` and is empty.

The REST API is thin. Knox token auth. Settings set the authentication class and a page size of 100, and do not set `DEFAULT_PERMISSION_CLASSES`. Views that need a user set `IsAuthenticated` themselves.

- `POST /api/v1/accounts/login`, `logout`, `logoutall`; `GET /api/v1/accounts/account`
- `/api/v1/funds/` and `/api/v1/holding_accounts/`: list, retrieve, create, update. Querysets are limited to `request.user`. Create sets `owner`. No delete mixin.

`FundSerializer` lists `shares`, which is not a field on `Fund` (it lives on `FundVersion`). Do not treat the serializers as a complete view of the models.

## Dev environment

Python `>=3.14,<3.15`. Dependencies are `pyproject.toml` plus `uv.lock` (`uv sync --locked`). `README.md` and `scripts/build.sh` still describe pipenv, `requirements.txt`, and Python 3.10. Follow this file for setup. Correcting those two files when you edit them is the `stale-setup-docs` effort in `roadmap/efforts.md`.

`make build` / `make run` use Docker Compose:

- `web`: Django `runserver` on port **8005**. Source is bind-mounted at `/code`.
- `db`: Postgres 14. Database `postgres`, user `postgres`, password `password`. Host is `db` unless `DB_HOST` is set.
- `redis`: Redis 6. Cache and both RQ queues. Cache timeout is `None`.
- `worker`: `python manage.py rqworker-pool default low --num-workers 2`
- `scheduler`: `python manage.py run_scheduler`
- `elastic`: Elasticsearch 8.13.0, single-node. Settings default to `http://elastic:9200`, user `elastic`, empty password, index prefix `funance-`.

The app image is multi-stage. `PYTHON_VERSION` (default `3.14`) selects both the uv builder tag and `python:${PYTHON_VERSION}-slim-trixie`. By default it runs `uv sync --locked --no-default-groups --group test` (runtime plus factory-boy/tblib for `make test`) and copies only `/opt/venv` into the runtime image. Lint tools stay on the host via `make format` / `make lint`. Pass `--build-arg UV_NO_DEV=0` to install every dependency group in the image.

`uv sync` and the image do not install the submodules. CI checks them out (`submodules: recursive`) and also does not put them on `PYTHONPATH`. `funance/settings.py` imports `funance_data` at startup, so Django commands fail until both packages import. Check out the submodules first. Each package lives at the submodule root, so `PYTHONPATH` needs `subs/SudoVim/funance-data` and `subs/SudoVim/django-helpers` (or install those trees into the env) before `migrate`, tests, or `index.py`.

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
- Typecheck with `basedpyright --warnings`. `mypy.ini` exists; CI does not run mypy. `pyrightconfig.json` excludes tests, factories, migrations, `subs/`, `funance_data`, and `django_helpers`, and turns off several reports (`Any`, unused parameters, import cycles). Use `typing_extensions.override`. `manage.py` applies `django_stubs_ext.monkeypatch()`.
- `notes/` is scratch, not documentation. Proposed work goes in `roadmap/items/`.
- `.notes/portfolio/` is the local history of portfolio and position discussions: what was bought, sold, or deferred, and why. `.notes` is in `.gitignore`. Read those notes before advising on trades or explaining why the active version's actions are set. The database is the current state. After a session changes that plan, add `YYYY-MM-DD-topic.md` there. Do not commit those notes or copy them into `docs/` (the docs site is published). The method for that review, with no account, is `docs/sale-review.rst`.
- Reporting facts for an application come from the function named in `funance/reporting.py`. That function is the source of truth. Call it, or `report_for(application)`. A fact it does not return is added to that function, with a test. Do not assemble a second report. Pattern id `reporting-application`.
- Non-obvious patterns live in `docs/patterns/`, and each note says that it is non-obvious. The note is the behavior. Use it. When a change alters that behavior, update the note in the same change. The review of that change is where it gets corrected. Keeping those notes current is the `document-nonobvious-patterns` effort in `roadmap/efforts.md`.
- `DEBUG` is on and `SECRET_KEY` is hardcoded. The local database password is `password`.

## Roadmap and ongoing efforts

The owner proposes work as one file per item in `roadmap/items/`, copied from `roadmap/items/_template.md`. Status, fields, claiming, overlap, and stacked pull requests are specified in `roadmap/README.md`.

Ongoing refactor and documentation efforts are the YAML list under `## Active` in `roadmap/efforts.md`. Every implementation reads that list before editing. When an effort's `applies_to` paths match a file this change already edits, apply that effort's `action` there and honor its `limit`. Leave the effort in the list. Skip it when carrying it out would become a separate change.

A new effort includes a `gap` in that list. `gap.places` names the concrete files or modules that still need the work, each with `done: true` or `done: false`. `gap.done` and `gap.total` count those places. Build the list by looking at the repo. It does not have to be exhaustive. When you apply the effort, mark the places you changed, append a place you newly find, and update the counts.

A worker launched for the roadmap does the following, then stops. A scheduler may pass one item id; otherwise the worker selects one.

1. Read `roadmap/README.md`, `roadmap/efforts.md`, and every `roadmap/items/*.md` except `_template.md`. Fetch `origin` and read open pull requests that touch `roadmap/items/`, so a claim that is not on `master` yet still counts.
2. Take the assigned id when it is in the launch set from `roadmap/README.md`. With no assignment, take the first id in that set. If the set is empty, stop. Leave `proposed` items untouched.
3. On a new branch from `master`, commit the claim and push it before any further commits. A new item sets `status: in_progress`, `claimed_by`, and `claimed_at`. An idle item keeps `in_progress` and the existing `stack`, and replaces `claimed_by` and `claimed_at`. Open the pull request. If another open pull request holds the same id under a different `claimed_by`, the lower pull request number keeps the claim and the other closes. Close yours as well when `master` has a non-empty `claimed_by` other than yours and, on an adoption, other than the idle claimant you replaced.
4. Apply matching efforts from `roadmap/efforts.md` inside this item's edits. Name each effort you applied in the pull request description. Update that effort's `gap` for the places you changed.
5. Implement the item as its own stack of small pull requests. The first pull request's base is `master`. Each later branch starts at the previous pull request's head, and that branch is its base. After each pull request is open, append `pr`, `branch`, and `base` to the item's `stack` on the tip branch. Order between items is waiting, as `roadmap/README.md` describes, so one item's branch stays independent of another item's branch.
6. On the pull request that finishes the item, once that pull request is based on `master`, set `status: done`. If the stack merged without that edit, open a one-commit pull request that only marks the item done. Keep `claimed_by` and `stack`.

Owner rules below still apply to every pull request in the stack. `done` counts only on `master`.

## Open GitHub issues

Open GitHub issues are a reminder for Michael. Claimable work stays in `roadmap/README.md`. This reminder does not claim an item, add one to the launch set, or create a roadmap item.

At the start or the end of a session, check the open issues (for example with `gh issue list` or the GitHub API) and remind Michael of them. Briefly list each issue's number and title. Leave pull requests out of that list. Start work on an issue only when he asks.

## Owner rules

- Add or update tests for behavior you change. Existing tests stay. The `write-tests` effort in `roadmap/efforts.md` is the ongoing reminder.
- Split work into small, individually reviewable PRs.
- Keep PR descriptions to a few lines: what changed, and anything the reviewer needs to know.
