# Cross-Agent PR Review Comparison Scorecards

Centralized, cross-repository ledger comparing findings from our internal **Adversarial Reviewer (`pr-review-orchestrator` v4: Pre-LLM Dossier + 4-Pass + Stage-2 Judge)** against external AI code reviewers (**CodeRabbit**, **Qodo**, **Greptile**, **GitHub Copilot**, **Codex**, and optional cross-model `pr-agent`).

## Rules for Every Entry

1. **No secrets or private data:** Never log real emails, tokens, private repo contents, or personal/patient data. Reference public PR numbers (`owner/repo#N`) or anonymized labels (`private-repo#N`) with generic bug categories only.
2. **Count verified findings only:** Report `C/M/m` (`Critical / Major / Minor`) strictly for **confirmed, valid** bugs verified against live code. Record rejected/speculative comments in the **False Positives** column.
3. **Track uniqueness & blind spots:** Explicitly note what each reviewer caught **uniquely** (missed by all other reviewers in that round). Every unique Critical/Major catch by an external bot is a training signal to tighten `pr-review-orchestrator/references/adversarial-prompt.md` or `scripts/prep_review_dossier.py`.
4. **Update cumulative totals:** Whenever you append a PR row to [`agent-comparison.md`](./agent-comparison.md), update the **Running v4 Cumulative Totals** table in the same commit.

## Decision Rule (Every 10 PRs)

- **Keep** any paid/rate-limited reviewer that consistently finds **unique Critical/Major bugs** missed by our v4 Adversarial Subagent + faster bots.
- **Tier-1A Only** if a rate-limited reviewer only adds unique value on high-risk auth/PHI/state-machine PRs.
- **Retire** any reviewer with `0–1` unique Critical/Major catches over 10 PRs or consistently high false-positive noise.
