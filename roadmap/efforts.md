# Ongoing efforts

Refactor and documentation work that stays in progress while features land. Feature items stay in `roadmap/items/`. Every implementation reads the Active list before editing, including work that did not start from a roadmap item.

An effort applies when a file you are already changing matches an `applies_to` path. Path matching is the overlap rule in `roadmap/README.md`. Do the `action` in those edits and honor `limit`. Name the effort id in the pull request description. Leave the entry in `## Active`. Skip the effort when carrying it out would become its own change.

The owner adds and removes entries. A worker does not append an effort from an unrelated change.

A new effort includes a `gap` inventory, built by looking at the repo. It does not have to be exhaustive. `gap.places` lists the concrete files or modules that still need the work. Each place has an `id`, `paths`, `done` (`true` or `false`), and a `note`. `gap.done` is how many places are done. `gap.total` is how many places are listed. A worker who applies the effort sets `done: true` on the places they changed, appends a place they newly find, and updates both counts.

Parse the fenced `yaml` block that follows the line whose entire text is `## Active`. Ignore the block that follows the line whose entire text is `## Template`.

## Active

```yaml
- id: stale-setup-docs
  kind: documentation
  applies_to:
    - README.md
    - scripts/build.sh
  action: >
    README.md and scripts/build.sh still describe pipenv, requirements.txt,
    and Python 3.10. When you edit either file, update the sections you
    change so they match the uv, pyproject.toml, uv.lock, and Python 3.14
    setup in AGENTS.md. Makefile, Dockerfile, docker-compose.yml, and
    .github/workflows/django.yml already match that setup.
  limit: >
    Keep the correction inside the sections you are already editing.
    A rewrite of the whole file is its own change.
  gap:
    done: 0
    total: 3
    places:
      - id: readme-setup
        paths:
          - README.md
        done: false
        note: >
          Setup says to run migrate, createsuperuser, and index.py from
          `make shell`. That target is the Django shell. The container
          shell is `make bash`.
      - id: readme-dependencies
        paths:
          - README.md
        done: false
        note: >
          Dependencies describes requirements.txt and requirements-lock.txt.
          Those files are not in the repo. Dependencies are pyproject.toml
          and uv.lock.
      - id: build-script
        paths:
          - scripts/build.sh
        done: false
        note: >
          Pulls python:3.10, calls docker-compose, and runs
          pipenv install --dev --python 3.10.
- id: document-nonobvious-patterns
  kind: documentation
  applies_to:
    - accounts
    - api
    - funance
    - funds
    - holdings
    - tickers
    - docs/patterns
    - AGENTS.md
  action: >
    Document every non-obvious pattern in docs/patterns and mark it
    non-obvious. Coding agents and review agents ask a human to verify
    that note before using the pattern. A pattern is usable only when
    its status is verified. If the note is missing or still proposed,
    add or update it in this pull request and ask a human to verify it
    before treating the pattern as established. When a change alters
    code a pattern describes, update that note in the same pull request.
    docs/patterns has no pattern files yet. The gap below is behavior
    AGENTS.md already calls out, confirmed in the cited modules.
  limit: >
    One pattern note, covering behavior this pull request already
    touches. Skip the effort when the change uses no non-obvious
    pattern. Do not set status to verified yourself. Use docs/patterns;
    a replacement documentation system is its own change.
  gap:
    done: 2
    total: 8
    places:
      - id: reporting-application
        paths:
          - funance/reporting.py
          - funds/portfolio/version_summary.py
          - docs/patterns/reporting-application.md
        done: true
        note: >
          funance/reporting.py is the catalog. Each application has one
          function, and a new fact is added there. portfolio_version is
          the first application. The note is proposed.
      - id: statement-date-from-filename
        paths:
          - holdings/fidelity.py
        done: false
        note: >
          StatementParser.parse_positions reads the statement date from
          the filename segment after the first hyphen, as %m%d%Y, not
          from the file body. docs/patterns has no note for this.
      - id: append-only-position-sync
        paths:
          - holdings/account.py
        done: false
        note: >
          Sync skips actions, sales, and generations on or before the
          latest stored date. docs/patterns has no note for this.
      - id: shares-are-allocation-units
        paths:
          - funds/models.py
          - funds/portfolio/models.py
        done: false
        note: >
          FundVersion.shares defaults to 1000 and PortfolioVersion.shares
          to 10000. Those are allocation units. Brokerage size is
          HoldingAccountPosition.quantity. docs/patterns has no note.
      - id: misspelled-allocation-prefetch
        paths:
          - funds/prefetch.py
          - funds/models.py
        done: false
        note: >
          FundVersionAllocation.Prefetch is the class
          FuncVersionAllocationPrefetch. The name is misspelled.
          docs/patterns has no note, and the class should stay as it is
          until a human verifies a note that says so.
      - id: action-list-rejects-earlier-dates
        paths:
          - holdings/positions/action_list.py
          - holdings/positions/position.py
        done: false
        note: >
          ActionList.append rejects an action dated before the previous
          one. Position.add_buy then returns None, and add_sale returns
          None and an empty SaleList. docs/patterns has no note.
      - id: fund-serializer-version-properties
        paths:
          - funds/serializers.py
          - funds/models.py
        done: false
        note: >
          FundSerializer.portfolio_shares is a property on Fund that
          reads FundVersion, not a column on Fund. The same is true of
          position_value, budget, and budget_delta. docs/patterns has
          no note.
      - id: sell-remove-changes-portfolio-shares
        paths:
          - funds/version_actions.py
          - docs/patterns/sell-remove-changes-portfolio-shares.md
          - docs/sale-review.rst
        done: true
        note: >
          apply_version_actions changes portfolio_shares for
          SELL_REMOVE_SHARES and BUY, so a sale already expressed as
          HOLD_AND_REMOVE is counted again. The note is proposed.
- id: rename-module-level-self
  kind: refactor
  applies_to:
    - funds/funds.py
    - funds/portfolio/portfolio.py
    - holdings/account.py
  action: >
    Rename the first parameter of module-level domain functions from
    `self` to a name that matches the model (`portfolio`, `fund`,
    `holding_account`, `fund_version`, and so on). Keep the functions
    module-level; do not turn them into model methods in passing.
  limit: >
    Only rename parameters in functions you are already editing. Do not
    rename an entire module unless this pull request already touches
    most of those call sites. Update AGENTS.md only when the edited
    sentence would otherwise stay wrong.
  gap:
    done: 0
    total: 3
    places:
      - id: funds-funds
        paths:
          - funds/funds.py
        done: false
        note: >
          Module-level helpers and RQ jobs still take `self`.
      - id: portfolio-portfolio
        paths:
          - funds/portfolio/portfolio.py
        done: false
        note: >
          `create_new_versions` uses `portfolio`; other helpers in this
          file still take `self`.
      - id: holdings-account
        paths:
          - holdings/account.py
        done: false
        note: >
          Module-level helpers and RQ jobs still take `self`.
- id: write-tests
  kind: testing
  applies_to:
    - accounts
    - api
    - funance
    - funds
    - holdings
    - tickers
  action: >
    When you change behavior, add or update tests that cover that
    behavior. Prefer `test_*.py` next to the code, using the existing
    Django `TestCase`, APIRequestFactory, and factory patterns. Keep
    existing tests; extend them when the contract changes.
  limit: >
    Only tests for behavior this pull request already changes. A broad
    backfill of uncovered modules is its own change unless you are
    already editing that place and can cover it without ballooning the
    PR. Do not add flaky live-network tests; mock external APIs.
  gap:
    done: 2
    total: 7
    places:
      - id: portfolio-version-summary
        paths:
          - funds/portfolio/version_summary.py
          - funds/portfolio/portfolio.py
        done: true
        note: >
          Covered by funds/portfolio/test_version_summary.py, including
          portfolio_version_report, and funds/test_api.py create/list
          version_summary assertions.
      - id: reporting-catalog
        paths:
          - funance/reporting.py
        done: true
        note: >
          report_for and the unknown-application error are covered by
          funance/test_reporting.py.
      - id: portfolio-performance
        paths:
          - funds/portfolio/performance.py
        done: false
        note: >
          Weekly performance sync has API queue coverage only; the
          Performance math module itself is untested.
      - id: funds-domain
        paths:
          - funds/funds.py
          - funds/confidence.py
          - funds/version_actions.py
        done: false
        note: >
          Fund versioning, confidence rollups, and version actions lack
          direct unit tests.
      - id: holdings-fidelity
        paths:
          - holdings/fidelity.py
        done: false
        note: >
          Statement and activity parsers have no dedicated tests.
      - id: holdings-account-sync
        paths:
          - holdings/account.py
        done: false
        note: >
          parse/sync and shore_up_buy_actions are thinly covered via
          API/account tests.
      - id: tickers-query
        paths:
          - tickers
        done: false
        note: >
          Ticker query jobs and price updates have little automated
          coverage outside the submodule stores.
```

## Template

Copy one block into the `## Active` list. `kind` is `documentation` or `refactor`.

```yaml
- id: short-slug
  kind: documentation
  applies_to:
    - path/or/file
  action: >
    What to change in the lines you are already editing.
  limit: >
    When to skip so the pull request stays the size of the original task.
  gap:
    done: 0
    total: 1
    places:
      - id: short-place
        paths:
          - path/or/file
        done: false
        note: >
          What is still wrong at those paths.
```
