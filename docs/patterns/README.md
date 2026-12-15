# Patterns

Non-obvious patterns live here, one markdown file per pattern. Each file says the pattern is non-obvious. The note is the behavior. Use it.

`AGENTS.md` is the repo guide. This folder is the catalog of patterns that are easy to misuse. `_template.md` is the blank form. Scanners skip it. The other files here are the patterns.

Agents maintain the notes. When a pull request changes behavior a pattern describes, that same pull request updates the note. The owner reviews that change and asks for edits there. There is no separate verification step, and no status to wait on.

## Files

Pattern files are UTF-8, line-feed, and start with YAML frontmatter. Line 1 is `---`. The frontmatter ends at the next line that is exactly `---`. Parse it with a YAML parser. Skip a file whose name starts with `_`, a file with `template: true`, a file you cannot parse, and a file whose `schema` is not `1`. Then require the file name (without `.md`) to equal `id`.

`non_obvious` is `true`. `areas` is a list of repo-relative paths. Two paths overlap when they are equal, or when one is a directory prefix of the other. Strip a leading `./` and a trailing `/` before comparing.

## Add a pattern

1. Copy `docs/patterns/_template.md` to `docs/patterns/<id>.md`.
2. Delete `template: true`. Set `id` to the file name without `.md`.
3. Describe the pattern and why it is easy to miss. List the paths it touches.
4. Apply the behavior in the same change. Name the pattern id in the pull request.

An agent that wants to rely on a non-obvious pattern writes the note in that change when the note is missing. One note per pull request, scoped to the behavior that pull request already changes.

## Maintenance

An edit to the code a pattern describes updates the note in the same pull request.
