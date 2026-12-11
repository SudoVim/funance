# Roadmap

The owner proposes a change by adding one markdown file under `roadmap/items/`. A worker claims one ready item and implements it as a stack of small pull requests. The item file is the record of status, order, overlap, the claimant, and that stack.

This file is the spec a person or a scheduler follows. `AGENTS.md` has the worker checklist. Ongoing refactor and documentation work is a separate list in `roadmap/efforts.md`.

`_template.md` is the blank form. Scanners skip it. The other files in `roadmap/items/` are the items.

## Files

| Path | Role |
| --- | --- |
| `roadmap/README.md` | This spec |
| `roadmap/items/_template.md` | Copy this to add an item. Scanners skip it |
| `roadmap/items/NNN-slug.md` | One item. `NNN-slug` is the id |
| `roadmap/efforts.md` | Ongoing efforts. The list under `## Active` is the one workers read |

Item files are UTF-8, line-feed, and start with YAML frontmatter. Line 1 is `---`. The frontmatter ends at the next line that is exactly `---`. Parse it with a YAML parser. Skip a file whose name starts with `_`, a file with `template: true`, a file you cannot parse, and a file whose `schema` is not `1`. Then require the file name (without `.md`) to equal `id`.

`status` is one of `proposed`, `ready`, `in_progress`, `done`. `priority` is an integer. `claimed_by` and `claimed_at` are strings; unclaimed is `""`. `areas`, `depends_on`, `after`, and `overlaps` are lists of strings. `stack` is a list of maps with integer `pr`, string `branch`, and string `base`, in stack order. The first entry is the pull request based on `master`.

`depends_on` and `after` hold item ids. A cycle, or an id that is not an item, stays blocked until the owner edits the file.

## Propose an item

1. Copy `roadmap/items/_template.md` to `roadmap/items/NNN-slug.md`. `NNN` is one higher than the highest existing id, zero-padded to at least three digits, starting at `001`.
2. Delete `template: true`. Set `id` to `NNN-slug` and fill the title, areas, summary, and done-when.
3. Leave `status: proposed` while the notes are still forming. Set `status: ready` when a worker may pick the item up.
4. Set `priority` (lower number runs first), `depends_on`, `after`, and `overlaps`. Empty lists are fine.
5. Open a small pull request, or commit the file on `master`.

Workers do not invent items and do not move `proposed` to `ready`.

## Status

| Status | Meaning |
| --- | --- |
| `proposed` | The owner is still shaping it. Workers skip it |
| `ready` | A worker may claim it once it is in the launch set |
| `in_progress` | Claimed. `claimed_by` names the GitHub login or agent id |
| `done` | The item's stack has merged to `master`. The file stays, so other items can depend on it |

Workers move `ready` to `in_progress`, and later to `done`. `done` counts only on `master`. An open pull request that already says `done` does not unblock anything.

`claimed_at` is a UTC date, `YYYY-MM-DD`.

## Order and overlap

`priority` orders ready work. Ties break by `id` ascending.

`depends_on` is a hard prerequisite: this item uses or follows that work. `after` is sequencing: this item should merge later so reviews stay in order. Both wait until each listed id is `done` on `master`.

`areas` lists repo-relative paths this item will edit, such as `holdings` or `README.md`. `overlaps` lists item ids that collide even when the paths differ.

Two paths overlap when they are equal, or when one is a directory prefix of the other. Strip a leading `./` and a trailing `/` before comparing. `funds` overlaps `funds/portfolio`. `README.md` overlaps that file. An empty `areas` list overlaps every item, so set areas before marking an item `ready`.

Two items collide when either id is in the other's `overlaps`, when any of their areas overlap, or when either `areas` list is empty.

Each item is its own stack. Its first branch comes from `master`, and only after every item it waits on is `done` there. Parallel work is the launch set: items that do not collide.

## Launch set

Build this set before claiming anything.

1. Load every real item file on `master`.
2. Overlay open pull requests that edit `roadmap/items/`. When a pull request version has the same `id` and a non-empty `claimed_by`, treat that item as `in_progress` and claimed, including when `master` still says `ready`.
3. Using that overlaid view, classify each `in_progress` item. It is live when an open pull request is listed in `stack`, an open pull request edits the item file, more than one claimant is overlaid, or nothing is open and `claimed_at` equals today's UTC date (the claimant may be between slices). It is idle when `in_progress` is on `master`, nothing is open, and `claimed_at` is empty or a `YYYY-MM-DD` string before today's UTC date. Compare those strings directly. Every `in_progress` item occupies its areas. The owner can set `claimed_at` to an earlier date to make a same-day item idle.
4. Walk idle items by `priority`, then `id`. Add one to the launch set as an adoption when it does not collide with a live item or with an idle item already chosen. Leave live items unadopted.
5. Ready candidates are items whose overlaid status is `ready`, whose `claimed_by` is empty, and whose `depends_on` and `after` ids are all `done` on `master`.
6. Walk ready candidates by `priority`, then `id`. Add an item when it does not collide with any `in_progress` item and does not collide with a ready item already chosen.

A scheduler starts one worker per id in the set and passes that id. A worker with an assigned id takes it only when the id is in the set; otherwise it stops. A worker with no assignment takes the first id and leaves the rest.

## Claim

1. Branch from current `master`.
2. For a new item, set `status: in_progress`, `claimed_by` to the worker's GitHub login or agent id, and `claimed_at` to today's UTC date. Leave `stack` empty until the first pull request has a number.
3. For an adoption, keep `status: in_progress` and the existing `stack`. Replace `claimed_by` and `claimed_at`. Continue the remaining slices.
4. Commit only that file, push, and open the pull request before any other commit.
5. Fetch again and ignore your own pull request. If another open pull request has a different non-empty `claimed_by` for this id, the lower pull request number keeps the claim and the other closes. If `master` has a non-empty `claimed_by` that is not yours, and on an adoption is not the claimant you replaced, close yours and stop.
6. A worker that stops after its claim is on `master`, with no open pull request left in the stack, leaves the item for adoption once `claimed_at` is before the current UTC date. Merged slices stay on `master`.

The first pull request then receives the first slice. The claim commit stays the first commit on that branch.

## Stacks

Owner rules in `AGENTS.md` apply to every pull request: small enough to review on their own, and a description of a few lines. When `## Slices` is filled in, implement in that order. The worker may split a slice further.

Record the stack on the tip branch only, after each pull request exists:

```yaml
stack:
  - pr: 101
    branch: 001-models
    base: master
  - pr: 102
    branch: 001-admin
    base: 001-models
```

That block shows the shape. Real stacks are recorded on item files.

For each next slice:

1. Branch from the parent pull request's head.
2. Open the pull request with that head branch as its base, so the diff is the new slice.
3. When the forge records a stack parent, set it to the parent pull request. The item file is still the record other workers read.
4. Append `{pr, branch, base}` on the tip branch.

List order is stack order. After a parent merges, rebase the child onto `master`, retarget the child pull request to `master`, and set that entry's `base` to `master`. Then the following child rebases onto the new head the same way.

On the pull request that finishes the item, once its base is `master`, set `status: done` in the item file on that branch. Merging it completes the item. If the slices merged without that edit, open one pull request based on `master` that only sets `status: done`.

## Scheduler

A later automation can launch work without further convention:

1. Fetch `master` and the open pull requests.
2. Parse `roadmap/items/*.md` as this file describes. Ignore `_template.md` and `template: true`.
3. Build the launch set.
4. Start one worker per id. Tell it the id, and that `AGENTS.md` is the checklist from claim through `done`.
5. Run again after the claims have pushed, so the next wave sees them.

Workers read `roadmap/efforts.md` while implementing.

## Efforts

`roadmap/efforts.md` holds refactor and documentation work that rides along with other edits. Every implementation checks the Active list, including work that did not come from an item. Apply an effort when a file you are already changing matches its `applies_to` paths, using the path overlap rule above. Honor `limit`. Name the effort in the pull request description. The effort stays in the list until the owner removes it.
