# Ongoing efforts

Refactor and documentation work that stays in progress while features land. Feature items stay in `roadmap/items/`. Every implementation reads the Active list before editing, including work that did not start from a roadmap item.

An effort applies when a file you are already changing matches an `applies_to` path. Path matching is the overlap rule in `roadmap/README.md`. Do the `action` in those edits and honor `limit`. Name the effort id in the pull request description. Leave the entry in `## Active`. Skip the effort when carrying it out would become its own change.

The owner adds and removes entries. A worker does not append an effort from an unrelated change.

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
    setup in AGENTS.md.
  limit: >
    Keep the correction inside the sections you are already editing.
    A rewrite of the whole file is its own change.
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
```
