# Multi-Reviewer Bake-Off Scorecard

Track each PR reviewed across your internal adversarial subagent and external AI bots so you can decide with data which reviewers to keep and which to retire.

## Per-PR Log

| # | PR | Tier | Subagent (C/M/m) | Semgrep OSS (CI) | Gemini Code Assist (C/M/m) | CodeRabbit (C/M/m) | Greptile / Other (C/M/m) | Unique Catches Winner | False Positives | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `#___` | Tier-1A | 0/0/0 | 0 | 0/0/0 | 0/0/0 | — | — | — | — |

*(Legend: `C` = Critical, `M` = Major, `m` = Minor. Count only **verified, valid** bugs in `C/M/m`; log rejected nits/false alarms in `False Positives`.)*

## Cumulative Totals (after N PRs)

| Reviewer | Unique Critical | Unique Major | Shared Catches | False Positives | Median Turnaround | Rate-Limit Friction | Keep? |
|---|---|---|---|---|---|---|---|
| **Adversarial Subagent (R1/R2)** | 0 | 0 | 0 | 0 | — | None | Baseline |
| **Semgrep OSS (CI SAST)** | 0 | 0 | 0 | 0 | ~20s | None | Baseline |
| **Gemini Code Assist** | 0 | 0 | 0 | 0 | ~45s | Low (free) | TBD |
| **CodeRabbit** | 0 | 0 | 0 | 0 | — | High (1/hr) | TBD |
| **Greptile** | 0 | 0 | 0 | 0 | — | Low | TBD |
| **Qodo / Copilot / Codex** | 0 | 0 | 0 | 0 | — | Low / Trial | TBD |

## Decision Rule (after 10 PRs)

- **Keep** any paid reviewer that consistently finds **unique Critical/Major bugs** missed by both your adversarial subagent and faster/cheaper bots.
- **Downgrade to Tier-1A only** if a rate-limited reviewer finds unique bugs only on high-risk security/privacy PRs.
- **Retire** any reviewer with 0–1 unique Critical/Major catches over 10 PRs or high false-positive noise.
