# full-project-sync

A skill that teaches an AI coding agent to reconcile a repository's
documentation with its working code, treating the code as the source of truth.
It runs at three sizes — a small pass on every pull request, a full pass every
few merges, an audit at a gate — so the routine actually gets run instead of
being skipped for being too big.

Licensed under the [MIT License](../../LICENSE).

## What is in this folder

| File | What it is |
|---|---|
| `SKILL.md` | The routine the agent follows |
| `report.template.md` | The blank seven-section report the routine ends with |
| `README.md` | Setup instructions |

## Use it in your repository

1. Install this skill into `.agents/skills/full-project-sync/` (for
   Antigravity, Codex and other `.agents`-compatible agents) or
   `.claude/skills/full-project-sync/` (for Claude Code):
   ```sh
   npx skills add drnisanth2000/drnambison-skills --skill full-project-sync
   ```
   Or copy the folder manually:
   ```sh
   git clone --depth 1 https://github.com/drnisanth2000/drnambison-skills /tmp/drnambison-skills
   mkdir -p .agents/skills
   cp -R /tmp/drnambison-skills/skills/full-project-sync .agents/skills/
   rm -rf /tmp/drnambison-skills
   ```
   For agents that do not auto-discover `.agents/skills/`, add a line to your
   `AGENTS.md`: "Follow `.agents/skills/full-project-sync/SKILL.md` when
   reconciling documentation with the code."
2. Nothing else to configure. The skill reads the repository's own
   `AGENTS.md`, `CLAUDE.md` or contributing guide and defers to them where
   they disagree with it.

## Running it

Ask for it by name, or in your own words:

- "run a project sync"
- "reconcile the docs with the code"
- "full project sync before the release"

The agent picks the cadence from the state of the repository and says which it
chose. To force one, name it: "small project sync on this PR".

## What to expect back

Seven sections, always in this order, with `None` where there is nothing:
Added, Changed, Removed, Refactored, Decisions, Technical Debt, Remaining
Gaps.

Read **Remaining Gaps** first. It is where the sync admits what it could not
verify, and it is the only section that tells you whether to trust the other
six.
