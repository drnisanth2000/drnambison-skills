# drnambison-skills

A collection of reusable AI coding agent skills.

Licensed under the [MIT License](./LICENSE).

## Available skills

| Skill | Description |
|---|---|
| [`ai-review-routine`](./ai-review-routine) | Low-cost pull request review routine: free reviewers first, then one CodeRabbit review per PR |
| [`full-project-sync`](./full-project-sync) | Reconcile documentation with the working code, at three cadences, ending in a fixed seven-section report |
| [`pr-review-orchestrator`](./pr-review-orchestrator) | Multi-reviewer PR queue orchestration & bake-off workflow across adversarial subagents, CodeRabbit, Greptile, Qodo, Copilot, and Codex |

## Install a skill

### With the Skills CLI (`npx skills`)

Install a single skill:

```sh
npx skills add drnisanth2000/drnambison-skills --skill ai-review-routine
```

Or install all skills from this repository:

```sh
npx skills add drnisanth2000/drnambison-skills
```

### Manual install (git)

Copy the skill folder you want into `.agents/skills/` (for Antigravity, Codex,
and `.agents`-compatible agents) or `.claude/skills/` (for Claude Code):

```sh
git clone --depth 1 https://github.com/drnisanth2000/drnambison-skills /tmp/drnambison-skills
mkdir -p .agents/skills
cp -R /tmp/drnambison-skills/ai-review-routine .agents/skills/
rm -rf /tmp/drnambison-skills
```

## Adding a new skill

Each skill lives in its own folder at the repository root (`<skill-name>/`)
with a `SKILL.md` file containing YAML frontmatter (`name` and `description`)
plus any optional `README.md`, `references/`, `scripts/`, or template files.
