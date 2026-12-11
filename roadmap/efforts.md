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
  limit: >
    One pattern note, covering behavior this pull request already
    touches. Skip the effort when the change uses no non-obvious
    pattern. Do not set status to verified yourself. Use docs/patterns;
    a replacement documentation system is its own change.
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
