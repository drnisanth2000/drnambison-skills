#!/usr/bin/env python3
"""Deterministic Pre-LLM Review Dossier Generator for pr-review-orchestrator (v4).

Inspired by The-PR-Agent/pr-agent (deterministic_risk.py, structural_reach.py,
chunk_runner.py) and CodeRabbit's pre-LLM context curation.

Produces in <1s (zero LLM tokens, Python stdlib only):
  1. `dossier.md`: Deterministic risk flags (sensitive paths, destructive SQL,
     secrets, cache mutations, unforwarded env vars vs compose.yml), plus a
     pre-computed call-site / dependent graph of files OUTSIDE the diff that
     reference modified exported symbols.
  2. `diff_chunk_1.diff` .. `diff_chunk_N.diff`: Function-context (`git diff -W`)
     diff excluding generated/lock/binary files, auto-chunked to <=500 lines per
     packet so large PRs never suffer middle-of-diff attention decay.

Usage:
  python3 prep_review_dossier.py --repo /path/to/repo --base origin/main --out /tmp/dossier
  python3 prep_review_dossier.py --repo /path/to/repo --pr 141 --out /tmp/dossier
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SENSITIVE_PATH_GLOBS: tuple[str, ...] = (
    ".github/workflows/*",
    ".github/workflows/**",
    ".github/actions/**",
    "*Dockerfile*",
    "*compose*.yml",
    "*compose*.yaml",
    "*.tf",
    "*.tfvars",
    "*migration*",
    "*migrations/**",
    "**/drizzle/*.sql",
    "*CODEOWNERS",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "requirements*.txt",
    "pyproject.toml",
    "go.mod",
    "Cargo.toml",
)

IGNORED_DIFF_GLOBS: tuple[str, ...] = (
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "uv.lock",
    "Cargo.lock",
    "go.sum",
    "design/screens/**",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.webp",
    "*.pdf",
    "*.ico",
)

RISK_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "destructive_sql",
        "Destructive SQL / DDL",
        re.compile(r"(?i)\b(?:DROP\s+(?:DATABASE|SCHEMA|TABLE|VIEW|INDEX|COLUMN)|TRUNCATE\s+TABLE|ALTER\s+TABLE\s+\S+\s+(?:DROP|RENAME)|REVOKE\s+)"),
    ),
    (
        "rls_or_view_risk",
        "SQL view/materialized view (verify security_invoker & RLS)",
        re.compile(r"(?i)\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:MATERIALIZED\s+)?VIEW\b"),
    ),
    (
        "auth_or_secret",
        "Potential credential / secret assignment",
        re.compile(r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key|jwt[_-]?secret|password|passwd)\b\s*[:=]\s*['\"][^'\"]{4,}['\"]"),
    ),
    (
        "cache_mutation",
        "Cache write / flush / invalidation (verify TTL & deterministic wipe)",
        re.compile(r"(?i)\b(?:cache|redis|memcached)\.(?:set|setex|delete|del|invalidate|clear|flush|flushdb|flushall)\b"),
    ),
    (
        "unsafe_shell_or_eval",
        "Dynamic execution / shell invocation",
        re.compile(r"\b(?:eval\(|new\s+Function\(|child_process\.exec\(|shell\s*=\s*True)"),
    ),
)

ENV_VAR_RE = re.compile(
    r"(?:process\.env\.|env\.|os\.getenv\(\s*['\"]|os\.environ(?:\.get)?\[\s*['\"])([A-Z][A-Z0-9_]{2,})"
)

SYMBOL_DEF_RE = re.compile(
    r"^\+\s*(?:"
    r"export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|interface|type)\s+"
    r"|(?:async\s+)?def\s+|class\s+|func\s+(?:\([^)]*\)\s+)?|pub\s+(?:async\s+)?(?:fn|struct|enum|trait)\s+"
    r")([A-Za-z_][A-Za-z0-9_]{3,})\b"
)

HUNK_SYMBOL_RE = re.compile(
    r"@@\s+[^@]+@@\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?"
    r"(?:function|class|def|func(?:\s+\([^)]*\))?|pub\s+(?:async\s+)?(?:fn|struct|enum|trait))\s+"
    r"([A-Za-z_][A-Za-z0-9_]{3,})\b"
)

NON_CODE_GLOBS: tuple[str, ...] = (
    "docs/**",
    "design/**",
    "*.md",
    "*.mdx",
    "*.html",
    "*.dc.html",
    "*.txt",
    "LICENSE*",
    "CHANGELOG*",
)

SKIP_SYMBOLS = {
    "main", "init", "test", "describe", "render", "handler", "default",
    "config", "setup", "teardown", "index", "indexOf", "length", "result",
    "value", "error", "data", "item", "items", "list", "state", "props",
}


def run_cmd(args: list[str], cwd: Path, check: bool = True) -> str:
    res = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(args)}\n{res.stderr.strip()}")
    return res.stdout


def matches_any(path: str, globs: tuple[str, ...]) -> bool:
    norm = path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    for g in globs:
        if fnmatch.fnmatch(norm, g) or fnmatch.fnmatch(name, g):
            return True
    return False


def find_compose_files(repo: Path) -> list[Path]:
    found: list[Path] = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "dist", "build", ".venv", "__pycache__"}]
        for f in files:
            if f in {"compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml"}:
                found.append(Path(root) / f)
    return found


def scan_risks(diff_text: str, changed_files: list[str], repo: Path) -> dict:
    sensitive_files = [f for f in changed_files if matches_any(f, SENSITIVE_PATH_GLOBS)]
    pattern_hits: list[dict] = []
    added_env_vars: set[str] = set()
    modified_symbols: set[str] = set()

    current_file = ""
    current_line = 0
    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++ b/"):
            current_file = raw_line[6:].strip()
            continue
        if raw_line.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw_line)
            current_line = int(m.group(1)) if m else 0
            if current_file and not matches_any(current_file, IGNORED_DIFF_GLOBS):
                hm = HUNK_SYMBOL_RE.search(raw_line)
                if hm and hm.group(1) not in SKIP_SYMBOLS:
                    modified_symbols.add(hm.group(1))
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            added = raw_line[1:]
            if not matches_any(current_file, IGNORED_DIFF_GLOBS):
                for cat, label, pat in RISK_PATTERNS:
                    if pat.search(added) and len(pattern_hits) < 40:
                        pattern_hits.append({
                            "category": cat,
                            "label": label,
                            "file": current_file,
                            "line": current_line,
                            "snippet": added.strip()[:140],
                        })
                for m in ENV_VAR_RE.finditer(added):
                    added_env_vars.add(m.group(1))
                sm = SYMBOL_DEF_RE.match(raw_line)
                if sm and sm.group(1) not in SKIP_SYMBOLS:
                    modified_symbols.add(sm.group(1))
            current_line += 1
        elif not raw_line.startswith("-"):
            current_line += 1

    # Check if newly referenced env vars are missing from compose files (if repo has compose files)
    compose_files = find_compose_files(repo)
    unforwarded_env_vars: list[str] = []
    if compose_files and added_env_vars:
        compose_blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in compose_files)
        for var in sorted(added_env_vars):
            if var in {"NODE_ENV", "PORT", "HOST", "PATH", "HOME", "CI", "TZ", "PWD"}:
                continue
            if var not in compose_blob:
                unforwarded_env_vars.append(var)

    return {
        "sensitive_files": sensitive_files,
        "pattern_hits": pattern_hits,
        "added_env_vars": sorted(added_env_vars),
        "unforwarded_env_vars": unforwarded_env_vars,
        "compose_files": [str(p.relative_to(repo)) for p in compose_files],
        "modified_symbols": sorted(modified_symbols)[:25],
    }


def find_external_callers(repo: Path, symbols: list[str], changed_files: set[str]) -> dict[str, list[str]]:
    callers: dict[str, list[str]] = {}
    for sym in symbols:
        out = run_cmd(
            ["git", "grep", "-l", "-w", "--", sym],
            cwd=repo,
            check=False,
        )
        hits = [
            line.strip()
            for line in out.splitlines()
            if line.strip()
            and line.strip() not in changed_files
            and not matches_any(line.strip(), IGNORED_DIFF_GLOBS)
            and not matches_any(line.strip(), NON_CODE_GLOBS)
        ]
        if hits:
            callers[sym] = hits[:12]
    return callers


def split_diff_by_file(diff_text: str) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    cur_file = ""
    cur_lines: list[str] = []
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if cur_file and cur_lines:
                chunks.append((cur_file, "".join(cur_lines)))
            m = re.search(r" b/(.+)$", line.strip())
            cur_file = m.group(1) if m else "unknown"
            cur_lines = [line]
        else:
            cur_lines.append(line)
    if cur_file and cur_lines:
        chunks.append((cur_file, "".join(cur_lines)))
    return chunks


def write_chunks(file_diffs: list[tuple[str, str]], out_dir: Path, max_lines: int) -> list[dict]:
    written: list[dict] = []
    cur_files: list[str] = []
    cur_buf: list[str] = []
    cur_count = 0
    idx = 1

    def flush() -> None:
        nonlocal idx, cur_files, cur_buf, cur_count
        if not cur_buf:
            return
        fname = f"diff_chunk_{idx}.diff"
        (out_dir / fname).write_text("".join(cur_buf), encoding="utf-8")
        written.append({"file": fname, "lines": cur_count, "files_included": list(cur_files)})
        idx += 1
        cur_files = []
        cur_buf = []
        cur_count = 0

    for path, content in file_diffs:
        if matches_any(path, IGNORED_DIFF_GLOBS):
            continue
        lines = content.count("\n")
        if cur_count > 0 and cur_count + lines > max_lines:
            flush()
        cur_files.append(path)
        cur_buf.append(content)
        cur_count += lines
    flush()
    return written


def build_dossier_markdown(
    target_label: str,
    changed_files: list[str],
    risks: dict,
    callers: dict[str, list[str]],
    chunks: list[dict],
) -> str:
    lines: list[str] = [
        f"# Pre-LLM Review Dossier — {target_label}",
        "",
        f"- **Changed files:** {len(changed_files)}",
        f"- **Diff chunks (<=max_lines, function-context):** {len(chunks)}",
        "",
        "## 1. Deterministic Risk Pre-Scan (0 LLM Tokens)",
    ]

    if risks["sensitive_files"]:
        lines.append("### Sensitive Paths Touched")
        for f in risks["sensitive_files"]:
            lines.append(f"- `{f}`")
    else:
        lines.append("- Sensitive paths touched: none")

    if risks["unforwarded_env_vars"]:
        lines.append("")
        lines.append("### ⚠️ Env Vars Added in Code but NOT Found in Compose Files")
        lines.append(f"Checked compose files: {', '.join(f'`{c}`' for c in risks['compose_files'])}")
        for v in risks["unforwarded_env_vars"]:
            lines.append(f"- `{v}` — verify whether `{v}: ${{{v}:-}}` must be forwarded in Compose/CI/runbooks")

    if risks["pattern_hits"]:
        lines.append("")
        lines.append("### Risk Pattern Hits")
        for h in risks["pattern_hits"]:
            lines.append(f"- **{h['label']}** (`{h['file']}:{h['line']}`): `{h['snippet']}`")
    else:
        lines.append("- Risk pattern hits: none")

    lines.extend(["", "## 2. Pre-Computed Call-Site Graph (Files OUTSIDE the Diff)"])
    if callers:
        lines.append("Inspect these external callers/consumers to prevent cross-file & generic-reader regressions:")
        for sym, files in callers.items():
            joined = ", ".join(f"`{f}`" for f in files)
            lines.append(f"- `{sym}` → {joined}")
    else:
        lines.append("- No external callers found for modified exported symbols.")

    lines.extend(["", "## 3. Diff Chunks"])
    for c in chunks:
        flist = ", ".join(f"`{f}`" for f in c["files_included"])
        lines.append(f"- `{c['file']}` ({c['lines']} lines): {flist}")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic pre-LLM PR review dossier.")
    parser.add_argument("--repo", default=".", help="Path to git repository")
    parser.add_argument("--base", default="origin/main", help="Base ref for local branch diff (ignored if --pr is set)")
    parser.add_argument("--pr", type=int, default=None, help="GitHub PR number (uses gh pr diff)")
    parser.add_argument("--out", required=True, help="Output directory for dossier.md and diff chunks")
    parser.add_argument("--max-lines", type=int, default=500, help="Max lines per diff chunk (default 500)")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.pr is not None:
        target_label = f"PR #{args.pr}"
        diff_text = run_cmd(["gh", "pr", "diff", str(args.pr)], cwd=repo)
        changed_files = [
            f.strip()
            for f in run_cmd(["gh", "pr", "view", str(args.pr), "--json", "files", "--jq", ".files[].path"], cwd=repo).splitlines()
            if f.strip()
        ]
    else:
        target_label = f"{args.base}...HEAD"
        # Use --function-context (-W) so the reviewer sees the full enclosing function/class, not just 3 lines.
        diff_text = run_cmd(["git", "diff", "-W", f"{args.base}...HEAD"], cwd=repo)
        changed_files = [
            f.strip()
            for f in run_cmd(["git", "diff", "--name-only", f"{args.base}...HEAD"], cwd=repo).splitlines()
            if f.strip()
        ]

    risks = scan_risks(diff_text, changed_files, repo)
    callers = find_external_callers(repo, risks["modified_symbols"], set(changed_files))
    file_diffs = split_diff_by_file(diff_text)
    chunks = write_chunks(file_diffs, out_dir, args.max_lines)

    dossier_md = build_dossier_markdown(target_label, changed_files, risks, callers, chunks)
    (out_dir / "dossier.md").write_text(dossier_md, encoding="utf-8")
    (out_dir / "dossier.json").write_text(
        json.dumps({"target": target_label, "changed_files": changed_files, "risks": risks, "callers": callers, "chunks": chunks}, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {out_dir / 'dossier.md'} ({len(chunks)} chunk(s), {len(risks['pattern_hits'])} risk hit(s), {len(callers)} symbol caller group(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
