---
name: full-project-sync
description: Reconcile a repository's documentation with its working code and recorded decisions, treating the code as the source of truth. Use when asked to sync documentation with the implementation, reconcile or refresh the docs, run a project sync, or check that the README, architecture notes, API and schema docs, setup steps and agent instruction files still describe what the code actually does. Also use at a release or phase gate, or when several merges have landed without their documentation.
---

# Full project sync

Documentation rots quietly. Code gets merged, decisions get taken in a chat,
and the files that are supposed to describe the system carry on describing the
one that was planned. This skill reconciles the two, in one direction:
**working code is the source of truth.** Where a document and the code
disagree, the document is wrong until proven otherwise.

This skill adds to the repository's own rules; it does not replace them. Read
`AGENTS.md`, `CLAUDE.md` or the contributing guide first. Where they disagree
with this skill, they win.

## Pick the cadence first

Three sizes. Running the largest every time is why this routine gets skipped.

| Cadence | When | Scope |
|---|---|---|
| `small` | on every pull request | only the documentation the diff touches |
| `full` | every 5 merges, or weekly | the whole checklist below |
| `audit` | at a release or phase gate | `full`, plus proving every recorded decision still matches the code |

If the caller did not say which, infer it and state which you chose in one
line:

- uncommitted changes or an open pull request → `small`
- otherwise count what has landed since the last sync:
  ```sh
  git log --oneline -i --grep="project sync" -20
  git rev-list --count --first-parent <last-sync-commit>..HEAD
  ```
  If no prior `"project sync"` commit exists, inspect recent commits
  (`git log --oneline -20`). Five or more landed changes (or more than a
  week since the last sync) → `full`
- a tag, release branch or gate named in the request → `audit`

Default to `small` when you cannot tell. A small sync that runs beats a full
one that does not.

## Find the documentation surface

Do not work from a remembered list. Find what this repository actually has:

```sh
git ls-files '*.md' '*.mdx' 'docs/*' 'doc/*' '*.rst' | head -100
```

Then cover each of these that exists:

- **README** — what it is, how to run it, what it needs
- **Architecture** — components, boundaries, data flow
- **API and schema** — routes, payloads, migrations, generated schemas
- **Setup and operations** — install, environment variables, deploy, runbooks
- **Agent instructions** — `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`
- **TODO / roadmap**, **changelog**, **ADRs or decision records**

Two traps to check before editing anything:

- **Symlinks.** `CLAUDE.md`, `.cursorrules` and `GEMINI.md` are often symlinks
  to one canonical file. Run `ls -l` first and edit only the canonical file,
  or the same change lands three times and conflicts with itself.
- **Mirrors and exports.** A file generated from somewhere else — an export of
  an external document, or a generator's output — is not the source. Editing
  it diverges silently from what it mirrors. Report the finding, name the real
  source, and leave the file alone.

## Reconcile

For every document in scope, in this order:

1. **Add** what the code does and the document never mentioned.
2. **Update** what both mention and describe differently. The code wins.
3. **Remove** what the document describes and the code no longer has. Deleting
   a stale paragraph is worth more than adding a new one: a wrong instruction
   costs a reader an hour, a missing one costs them a question.
4. **Record** decisions taken but never written down — in the repository's own
   decision or ADR format if it has one, never a second format beside it.

Quote the code that settles each disagreement. "The README says Postgres 14 and
`docker-compose.yml` pins 16" is a finding. "The README looks out of date" is
not.

## Check the code, carefully

Verify and report. Change far less.

- **Architecture** — does the code still have the shape the docs claim?
- **Modularity and separation of concerns** — is a boundary the docs describe
  actually enforced, or only intended?
- **Duplication** — the same logic in several places, drifting apart
- **Dependencies** — anything installed and unused, used and undeclared, or
  pinned in two files at two versions
- **Configuration** — a value hardcoded that the docs call configurable
- **Single source of truth** — one fact stated in two places that can
  disagree. This is the one worth hunting: every such pair is a future wrong
  document.

**Factor out a reusable component only where it materially improves
maintainability.** Three copies of a non-trivial function, about to become
four, is a reason. Two short similar blocks is not. Do not refactor for
elegance during a sync: a documentation pass that quietly rewrites code stops
being reviewable. Anything beyond a clear win goes under Technical Debt as a
proposal, not into the diff.

## Report

Start with the metadata header (`Cadence`, `Range`, `Documents in scope`) and
end with these seven headings, in this order, every time. A heading with
nothing under it is reported as **None** and never left out — an absent
heading reads as "not checked".

```
## Added
## Changed
## Removed
## Refactored
## Decisions
## Technical Debt
## Remaining Gaps
```

- **Decisions** — what was settled and written down, and where it now lives
- **Technical Debt** — what is wrong and was deliberately left, with why
- **Remaining Gaps** — what could not be verified, and what would settle it.
  An honest gap is the most useful line in the report; silence here is how a
  sync turns into a false clean bill of health.

`report.template.md` in this folder is the blank form.

## This skill does not

- merge, release, or change version numbers
- rewrite generated files, or mirrors of an external source
- refactor beyond a clear maintainability win
- invent a decision the owner has not taken. An undocumented choice visible in
  the code is recorded as "the code does X"; whether X was *intended* is a
  question for the owner, and belongs under Remaining Gaps.
