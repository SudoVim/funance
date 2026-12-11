# Patterns

Non-obvious patterns live here, one markdown file per pattern. Each file says the pattern is non-obvious. Coding agents and review agents ask a human to verify a pattern before using it.

`AGENTS.md` is the repo guide. This folder is the catalog of patterns that are easy to misuse. `_template.md` is the blank form. Scanners skip it. The other files here are the patterns. None are verified yet.

Agents maintain the notes. When a pull request changes behavior a pattern describes, that same pull request updates the note. A human verifies the result. There is no separate docs pass.

## Files

Pattern files are UTF-8, line-feed, and start with YAML frontmatter. Line 1 is `---`. The frontmatter ends at the next line that is exactly `---`. Parse it with a YAML parser. Skip a file whose name starts with `_`, a file with `template: true`, a file you cannot parse, and a file whose `schema` is not `1`. Then require the file name (without `.md`) to equal `id`.

`non_obvious` is `true`. `status` is `proposed` or `verified`. `verified_by` and `verified_at` are strings; unverified is `""`. `verified_at` is a UTC date, `YYYY-MM-DD`. `areas` is a list of repo-relative paths, using the overlap rule in `roadmap/README.md`.

## Add a pattern

1. Copy `docs/patterns/_template.md` to `docs/patterns/<id>.md`.
2. Delete `template: true`. Set `id` to the file name without `.md`.
3. Leave `status: proposed`, `verified_by` empty, and `verified_at` empty.
4. Describe the pattern and why it is easy to miss. List the paths it touches.
5. In the pull request description, name the pattern id and ask a human to verify it.

An agent that wants to rely on a non-obvious pattern does this first when the note is missing. One note per pull request, scoped to the behavior that pull request already changes.

## Verification

A human verifies a pattern by setting `status: verified`, `verified_by` to their name, and `verified_at` to the UTC date. Agents do not set those fields.

Coding agents and review agents treat `proposed` as unusable. They may read it. They ask a human to verify it before the change depends on it. A review agent asks that question on the pull request when the diff relies on a missing note or on a note that is still `proposed`.

## Maintenance

The `document-nonobvious-patterns` effort in `roadmap/efforts.md` is the reminder. After a pattern is verified, an edit to the code it describes updates the note in the same pull request. If that edit changes the pattern, set `status` back to `proposed`, clear `verified_by` and `verified_at`, and ask a human to verify it again.
