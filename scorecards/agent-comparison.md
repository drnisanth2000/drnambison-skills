# Cross-Agent PR Review Comparison Log

> **Legend:** `C/M/m` = verified **Critical / Major / Minor** bugs (`—` = did not run or skipped).  
> **Goal:** Measure whether our internal **v4 Adversarial Reviewer** (Pre-LLM Dossier + 4-Pass + Stage-2 Judge) closes the gap with external bots, and harvest every external unique catch back into the skill.

---

## Historical Baseline — Pre-v4 Era (19-PR First Release Bake-Off, `nambox` PRs `#104`–`#128`)

| Metric | Adversarial Subagent (v1/v2) | Greptile | Qodo | CodeRabbit (Free 1/hr) |
|---|---|---|---|---|
| **Critical escape rate (Subagent + Greptile + Qodo)** | 0 / 19 PRs | — | — | 0 Criticals missed |
| **Unique Major catches after others** | Baseline pre-bot gate | High cross-file catches | Fast Draft catches | ~30 unique Majors (IMAP/SMTP, PHI, auth, budgets) |
| **Rate-limit friction** | None | Low | Low | High (1/hr) |
| **Takeaway** | Led to v3 (4-Pass Waves A–C) and v4 (Dossier + Judge) upgrades | Keep (when active) | Keep in Draft | Keep on Free 1/hr for Tier-1A only |

---

## v4 Era Per-PR Comparison Log (Starting 2026-12-30)

| # | Date (UTC) | Repo & PR | Tier | Subagent v4 (C/M/m) | CodeRabbit (C/M/m) | Qodo (C/M/m) | Greptile (C/M/m) | Other (Copilot/Codex) | Unique Catches Breakdown | False Positives | Learnings Fed Back |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 2026-12-30 | `drnisanth2000/drnambison-skills#5` (v4 Dossier + Judge) | Tier-1B | **0 / 8 / 3** (+ R2 Judge `PASS`) | **0 / 3 / 11** | **0 / 2 / 7** | — | — | **Subagent unique (Major):** in-hunk `++ b/package-lock.json` risk-scanner bypass, `--base=--output=` git option injection, `subprocess` `UnicodeDecodeError` on non-UTF-8, Stage-1/Stage-2 `<TICKET_OR_SPEC>` mismatch, `\ No newline` line-number drift, root `drizzle/*.sql` glob. **CodeRabbit unique:** `find_compose_files` symlink/FIFO DoS, `color.ui=always` / `diff.noprefix=true`, `git grep` exit 1 vs >1, `<SKILL_DIR>` path (shared w/ Qodo), PR-head checkout mismatch (shared w/ Subagent). **Qodo unique:** excluded-files list in `dossier.md`, Stage-2 PR-scope check for pre-existing bugs, arrow-function `const` symbol extractor. | 0 | All 23 bot threads + 11 subagent findings fixed in `d93a785` with 8 stdlib regression tests |
| 2 | 2026-12-30 | `drnisanth2000/nambox#199` (NamBox reviewer v4) | Tier-2 | **0 / 0 / 1** | **0 / 0 / 1** | **0 / 0 / 1** | — (skipped) | — | **Shared (Subagent + Qodo):** `EnrollMailInput` lives in `server/src/study/study.ts`, not `ask.ts`. **CodeRabbit unique (Minor):** deleted/renamed-file verification rule in Step 5 live-line check. | 0 | Added deleted/renamed-file rule to NamBox `agent.md` Step 5 (`14f227c`) |

---

## Running v4 Cumulative Totals (2 PRs Logged)

| Reviewer | PRs Reviewed | Verified C / M / m | Unique Critical | Unique Major | Unique Minor | False Positives | Median Turnaround | Rate-Limit Friction | Status |
|---|---|---|---|---|---|---|---|---|---|
| **Adversarial Subagent v4 (Dossier + Judge)** | 2 | **0 / 8 / 4** | 0 | **4** | 2 | 0 | ~45–90s | None | Baseline |
| **CodeRabbit** | 2 | **0 / 3 / 12** | 0 | **1** (`color.ui`/`noprefix` & PR-head) | **4** (symlink DoS, `git grep` err, deleted-file rule, etc.) | 0 | ~3–6m | High (1/hr) | Tier-1A / Active |
| **Qodo** | 2 | **0 / 2 / 8** | 0 | **0** | **3** (excluded-files list, Judge PR-scope, arrow `const`) | 0 | ~60–90s | Low (trial) | Active |
| **Greptile** | 0 | **0 / 0 / 0** | 0 | 0 | 0 | 0 | — | Low | Inactive / Skipped |
| **Copilot / Codex** | 0 | **0 / 0 / 0** | 0 | 0 | 0 | 0 | — | Low | Not triggered yet |
