#!/usr/bin/env python3
"""Deterministic Pre-LLM Review Dossier Generator for pr-review-orchestrator (v4).

Inspired by The-PR-Agent/pr-agent (deterministic_risk.py, structural_reach.py,
chunk_runner.py) and CodeRabbit's pre-LLM context curation.

Produces in <1s (zero LLM tokens, Python stdlib only):
  1. `dossier.md` + `dossier.json`: Deterministic risk flags (sensitive paths,
     destructive SQL, secrets, cache mutations, unforwarded env vars vs
     compose.yml), excluded-file inventory, and a pre-computed call-site graph
     of files OUTSIDE the diff that reference modified exported symbols.
  2. `diff_chunk_1.diff` .. `diff_chunk_N.diff`: Function-context (`git diff -W`)
     diff excluding generated/lock/binary files, auto-chunked to <=max-lines per
     packet (including splitting oversized single-file diffs on hunk boundaries)
     so large PRs never suffer middle-of-diff attention decay.

Usage:
  python3 <SKILL_DIR>/scripts/prep_review_dossier.py --repo /path/to/repo --base origin/main --out /tmp/dossier
  python3 <SKILL_DIR>/scripts/prep_review_dossier.py --repo /path/to/repo --pr 141 --out /tmp/dossier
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
    "drizzle/*.sql",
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
        re.compile(
            r"(?i)\b(?:DROP\s+(?:DATABASE|SCHEMA|TABLE|VIEW|INDEX|COLUMN)|TRUNCATE\s+TABLE|ALTER\s+TABLE\s+\S+\s+(?:DROP|RENAME)|REVOKE\s+)"
        ),
    ),
    (
        "rls_or_view_risk",
        "SQL view/materialized view (verify security_invoker & RLS)",
        re.compile(r"(?i)\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:MATERIALIZED\s+)?VIEW\b"),
    ),
    (
        "auth_or_secret",
        "Potential credential / secret assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key|jwt[_-]?secret|password|passwd)\b\s*[:=]\s*['\"][^'\"]{4,}['\"]"
        ),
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
    r"(?:"
    r"\bprocess\.env\.|\bprocess\.env\[\s*['\"]"
    r"|\benv\."
    r"|\bos\.getenv\(\s*['\"]"
    r"|\bos\.environ\.get\(\s*['\"]"
    r"|\bos\.environ\[\s*['\"]"
    r")([A-Z][A-Z0-9_]{2,})"
)

SYMBOL_DECL_BODY = (
    r"(?:"
    r"export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|let|interface|type)\s+"
    r"|(?:async\s+)?def\s+|class\s+|func\s+(?:\([^)]*\)\s+)?|pub\s+(?:async\s+)?(?:fn|struct|enum|trait)\s+"
    r")([A-Za-z_][A-Za-z0-9_]{2,})\b"
)

SYMBOL_DEF_RE = re.compile(r"^[+ ]\s*" + SYMBOL_DECL_BODY)

HUNK_SYMBOL_RE = re.compile(
    r"@@\s+[^@]+@@\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?"
    r"(?:function|class|const|let|def|func(?:\s+\([^)]*\))?|pub\s+(?:async\s+)?(?:fn|struct|enum|trait))\s+"
    r"([A-Za-z_][A-Za-z0-9_]{2,})\b"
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
    "req", "res", "ctx", "err", "key", "val", "row", "ids", "map", "set",
}

MAX_PATTERN_HITS = 40
MAX_SYMBOLS = 40


def run_cmd(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(args)}\n{res.stderr.strip()}")
    return res


def matches_any(path: str, globs: tuple[str, ...]) -> bool:
    norm = path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    for g in globs:
        if fnmatch.fnmatchcase(norm, g) or fnmatch.fnmatchcase(name, g):
            return True
        if g.startswith("**/") and fnmatch.fnmatchcase(norm, g[3:]):
            return True
    return False


def decode_git_path(raw: str) -> str:
    """Unquote a C-escaped Git path (e.g. '"b/caf\\303\\251.py"') and strip a/ or b/ prefix."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        out_bytes = bytearray()
        i = 0
        escape_map = {"n": 10, "r": 13, "t": 9, "\\": 92, '"': 34, "a": 7, "b": 8, "f": 12, "v": 11}
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                if nxt in "01234567":
                    oct_digits = inner[i + 1 : i + 4]
                    m = re.match(r"[0-7]{1,3}", oct_digits)
                    if m:
                        out_bytes.append(int(m.group(0), 8) & 0xFF)
                        i += 1 + len(m.group(0))
                        continue
                if nxt in escape_map:
                    out_bytes.append(escape_map[nxt])
                    i += 2
                    continue
            out_bytes.extend(ch.encode("utf-8"))
            i += 1
        s = out_bytes.decode("utf-8", errors="replace")
    if s.startswith(("a/", "b/")):
        s = s[2:]
    return s


def parse_diff_git_b_path(header_line: str) -> str:
    """Extract the destination path from a `diff --git ...` header line (quoted or unquoted)."""
    rest = header_line[len("diff --git ") :].strip()
    if not rest:
        return "unknown"
    # Handle quoted paths: diff --git "a/..." "b/..." or mixed quoted/unquoted
    tokens: list[str] = []
    i = 0
    n = len(rest)
    while i < n:
        while i < n and rest[i] == " ":
            i += 1
        if i >= n:
            break
        if rest[i] == '"':
            j = i + 1
            while j < n:
                if rest[j] == "\\" and j + 1 < n:
                    j += 2
                elif rest[j] == '"':
                    j += 1
                    break
                else:
                    j += 1
            tokens.append(rest[i:j])
            i = j
        else:
            # Unquoted path: look for separator " b/" or ' "b/'
            m = re.search(r' (?:"?b/)', rest[i:])
            if m and not tokens:
                tokens.append(rest[i : i + m.start()])
                i += m.start() + 1
            else:
                tokens.append(rest[i:])
                break
    if len(tokens) >= 2:
        return decode_git_path(tokens[-1])
    return decode_git_path(tokens[0]) if tokens else "unknown"


def find_compose_files(repo: Path) -> list[Path]:
    found: list[Path] = []
    for root, dirs, files in os.walk(repo, followlinks=False):
        dirs[:] = [
            d
            for d in dirs
            if d not in {".git", "node_modules", "dist", "build", ".venv", "__pycache__"}
            and not (Path(root) / d).is_symlink()
        ]
        for f in files:
            if f in {"compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml"}:
                candidate = Path(root) / f
                if not candidate.is_symlink() and candidate.is_file():
                    found.append(candidate)
    return found


def strip_yaml_comments(text: str) -> str:
    """Strip # comments outside single/double quotes for conservative compose env matching."""
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        in_sq = False
        in_dq = False
        cut = len(line)
        for idx, ch in enumerate(line):
            if ch == "'" and not in_dq:
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif ch == "#" and not in_sq and not in_dq and (idx == 0 or line[idx - 1].isspace()):
                cut = idx
                break
        cleaned_lines.append(line[:cut])
    return "\n".join(cleaned_lines)


def scan_risks(diff_text: str, changed_files: list[str], repo: Path) -> dict:
    sensitive_files = [f for f in changed_files if matches_any(f, SENSITIVE_PATH_GLOBS)]
    pattern_hits: list[dict] = []
    dropped_pattern_hits = 0
    added_env_vars: set[str] = set()
    modified_symbols: set[str] = set()

    current_file = ""
    current_line = 0
    in_hunk = False

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            current_file = parse_diff_git_b_path(raw_line)
            current_line = 0
            in_hunk = False
            continue
        if not in_hunk and raw_line.startswith("+++ "):
            target = raw_line[4:].strip()
            current_file = "" if target == "/dev/null" else decode_git_path(target)
            continue
        if raw_line.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw_line)
            current_line = int(m.group(1)) if m else 0
            in_hunk = True
            if current_file and not matches_any(current_file, IGNORED_DIFF_GLOBS):
                hm = HUNK_SYMBOL_RE.search(raw_line)
                if hm and hm.group(1) not in SKIP_SYMBOLS:
                    modified_symbols.add(hm.group(1))
            continue
        if not in_hunk:
            continue

        if raw_line.startswith("+"):
            added = raw_line[1:]
            if current_file and not matches_any(current_file, IGNORED_DIFF_GLOBS):
                for cat, label, pat in RISK_PATTERNS:
                    if pat.search(added):
                        if len(pattern_hits) < MAX_PATTERN_HITS:
                            pattern_hits.append({
                                "category": cat,
                                "label": label,
                                "file": current_file,
                                "line": current_line,
                                "snippet": added.strip()[:140],
                            })
                        else:
                            dropped_pattern_hits += 1
                for m in ENV_VAR_RE.finditer(added):
                    added_env_vars.add(m.group(1))
                sm = SYMBOL_DEF_RE.match(raw_line)
                if sm and sm.group(1) not in SKIP_SYMBOLS:
                    modified_symbols.add(sm.group(1))
            current_line += 1
        elif raw_line.startswith(" "):
            if current_file and not matches_any(current_file, IGNORED_DIFF_GLOBS):
                sm = SYMBOL_DEF_RE.match(raw_line)
                if sm and sm.group(1) not in SKIP_SYMBOLS:
                    modified_symbols.add(sm.group(1))
            current_line += 1
        # Deleted lines ('-') and '\ No newline at end of file' do NOT advance current_line.

    compose_files = find_compose_files(repo)
    unforwarded_env_vars: list[str] = []
    if compose_files and added_env_vars:
        compose_blob = "\n".join(
            strip_yaml_comments(p.read_text(encoding="utf-8", errors="ignore")) for p in compose_files
        )
        for var in sorted(added_env_vars):
            if var in {"NODE_ENV", "PORT", "HOST", "PATH", "HOME", "CI", "TZ", "PWD"}:
                continue
            if not re.search(rf"(?<![A-Za-z0-9_]){re.escape(var)}(?![A-Za-z0-9_])", compose_blob):
                unforwarded_env_vars.append(var)

    all_symbols = sorted(modified_symbols)
    omitted_symbols_count = max(0, len(all_symbols) - MAX_SYMBOLS)

    return {
        "sensitive_files": sensitive_files,
        "pattern_hits": pattern_hits,
        "dropped_pattern_hits": dropped_pattern_hits,
        "added_env_vars": sorted(added_env_vars),
        "unforwarded_env_vars": unforwarded_env_vars,
        "compose_files": [str(p.relative_to(repo)) for p in compose_files],
        "modified_symbols": all_symbols[:MAX_SYMBOLS],
        "omitted_symbols_count": omitted_symbols_count,
    }


def find_external_callers(
    repo: Path, symbols: list[str], changed_files: set[str]
) -> tuple[dict[str, list[str]], list[str]]:
    callers: dict[str, list[str]] = {}
    errors: list[str] = []
    for sym in symbols:
        res = run_cmd(
            ["git", "-c", "core.quotePath=false", "grep", "--no-color", "-l", "-w", "--", sym],
            cwd=repo,
            check=False,
        )
        if res.returncode not in (0, 1):
            errors.append(f"`git grep` failed for `{sym}` (exit {res.returncode}): {res.stderr.strip()[:120]}")
            continue
        hits = [
            line.strip()
            for line in res.stdout.splitlines()
            if line.strip()
            and line.strip() not in changed_files
            and not matches_any(line.strip(), IGNORED_DIFF_GLOBS)
            and not matches_any(line.strip(), NON_CODE_GLOBS)
        ]
        if hits:
            callers[sym] = hits[:12]
    return callers, errors


def split_diff_by_file(diff_text: str) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    cur_file = ""
    cur_lines: list[str] = []
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            if cur_file and cur_lines:
                chunks.append((cur_file, "".join(cur_lines)))
            cur_file = parse_diff_git_b_path(line)
            cur_lines = [line]
        else:
            cur_lines.append(line)
    if cur_file and cur_lines:
        chunks.append((cur_file, "".join(cur_lines)))
    return chunks


def split_oversized_file_diff(path: str, patch: str, max_lines: int) -> list[tuple[str, str]]:
    """Split a single file diff exceeding max_lines on @@ hunk boundaries, repeating file headers."""
    lines = patch.splitlines(keepends=True)
    if len(lines) <= max_lines:
        return [(path, patch)]

    header: list[str] = []
    hunks: list[list[str]] = []
    cur_hunk: list[str] = []
    in_hunks = False
    for line in lines:
        if line.startswith("@@ "):
            in_hunks = True
            if cur_hunk:
                hunks.append(cur_hunk)
            cur_hunk = [line]
        elif in_hunks:
            cur_hunk.append(line)
        else:
            header.append(line)
    if cur_hunk:
        hunks.append(cur_hunk)

    if not hunks:
        return [(path, patch)]

    header_str = "".join(header)
    header_len = len(header)
    budget = max(1, max_lines - header_len)
    parts: list[tuple[str, str]] = []
    cur_part: list[str] = []
    cur_len = 0

    for h in hunks:
        if len(h) > budget:
            if cur_part:
                parts.append((path, header_str + "".join(cur_part)))
                cur_part, cur_len = [], 0
            # Split an individual oversized hunk cleanly into budget-sized slices
            hunk_hdr = h[0]
            body = h[1:]
            step = max(1, budget - 1)
            for start in range(0, len(body), step):
                slice_lines = [hunk_hdr] + body[start : start + step]
                parts.append((path, header_str + "".join(slice_lines)))
            continue
        if cur_part and cur_len + len(h) > budget:
            parts.append((path, header_str + "".join(cur_part)))
            cur_part, cur_len = [], 0
        cur_part.extend(h)
        cur_len += len(h)

    if cur_part:
        parts.append((path, header_str + "".join(cur_part)))
    return parts


def write_chunks(file_diffs: list[tuple[str, str]], out_dir: Path, max_lines: int) -> tuple[list[dict], list[str]]:
    # Clean stale chunks from any previous run in the same output directory
    for stale in out_dir.glob("diff_chunk_*.diff"):
        stale.unlink(missing_ok=True)

    excluded_files: list[str] = []
    expanded_units: list[tuple[str, str]] = []
    for path, patch in file_diffs:
        if matches_any(path, IGNORED_DIFF_GLOBS):
            excluded_files.append(path)
            continue
        expanded_units.extend(split_oversized_file_diff(path, patch, max_lines))

    written: list[dict] = []
    cur_files: list[str] = []
    cur_text: list[str] = []
    cur_count = 0
    idx = 1

    def flush() -> None:
        nonlocal idx, cur_files, cur_text, cur_count
        if not cur_text:
            return
        fname = f"diff_chunk_{idx}.diff"
        (out_dir / fname).write_text("".join(cur_text), encoding="utf-8")
        unique_files = list(dict.fromkeys(cur_files))
        written.append({"file": fname, "lines": cur_count, "files": unique_files})
        idx += 1
        cur_files, cur_text, cur_count = [], [], 0

    for path, patch in expanded_units:
        n = patch.count("\n") or 1
        if cur_count > 0 and cur_count + n > max_lines:
            flush()
        cur_files.append(path)
        cur_text.append(patch)
        cur_count += n
    flush()
    return written, excluded_files


def escape_inline_code(text: str) -> str:
    """Safely render text as a Markdown inline code span even if it contains backticks."""
    longest = 0
    for m in re.finditer(r"`+", text):
        longest = max(longest, len(m.group(0)))
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def render_dossier(
    label: str,
    diff_mode_desc: str,
    changed_files: list[str],
    risks: dict,
    callers: dict[str, list[str]],
    caller_errors: list[str],
    chunks: list[dict],
    excluded_files: list[str],
    warnings: list[str],
) -> str:
    lines: list[str] = [
        f"# Pre-LLM Review Dossier — {label}",
        "",
        f"- **Changed files:** {len(changed_files)}",
        f"- **Diff chunks ({diff_mode_desc}):** {len(chunks)}",
        "",
    ]

    if warnings:
        lines.append("## Warnings")
        for w in warnings:
            lines.append(f"- ⚠️ {w}")
        lines.append("")

    lines.append("## 1. Deterministic Risk Pre-Scan (0 LLM Tokens)")

    if risks["sensitive_files"]:
        lines.append("### Sensitive Paths Touched")
        for f in risks["sensitive_files"]:
            lines.append(f"- `{f}`")
    else:
        lines.append("- Sensitive paths touched: none")

    if risks["unforwarded_env_vars"]:
        lines.append("### Unforwarded Environment Variables (Not Found in Compose)")
        lines.append(f"- Compose files checked: {', '.join(f'`{c}`' for c in risks['compose_files'])}")
        for v in risks["unforwarded_env_vars"]:
            lines.append(f"- **`{v}`** — referenced in diff, not found in compose files")

    if risks["pattern_hits"]:
        lines.append("### Risk Pattern Hits")
        for h in risks["pattern_hits"]:
            lines.append(
                f"- **[{h['category']}]** `{h['file']}:{h['line']}` ({h['label']}): {escape_inline_code(h['snippet'])}"
            )
        if risks["dropped_pattern_hits"] > 0:
            lines.append(
                f"- *(+{risks['dropped_pattern_hits']} additional risk pattern hit(s) truncated after cap of {MAX_PATTERN_HITS})*"
            )
    else:
        lines.append("- Risk pattern hits: none")

    lines.append("")
    lines.append("## 2. Pre-Computed Call-Site Graph (Files OUTSIDE the Diff)")
    if caller_errors:
        for err in caller_errors:
            lines.append(f"- ⚠️ {err}")
    if callers:
        lines.append("Inspect these external callers/consumers to prevent cross-file & generic-reader regressions:")
        for sym, files in callers.items():
            lines.append(f"- `{sym}` → {', '.join(f'`{f}`' for f in files)}")
    elif not caller_errors:
        lines.append("- No external callers found for modified exported symbols.")
    if risks["omitted_symbols_count"] > 0:
        lines.append(
            f"- *(+{risks['omitted_symbols_count']} additional modified symbol(s) omitted after cap of {MAX_SYMBOLS})*"
        )

    lines.append("")
    lines.append("## 3. Diff Chunks")
    if chunks:
        for c in chunks:
            lines.append(f"- `{c['file']}` ({c['lines']} lines): {', '.join(f'`{f}`' for f in c['files'])}")
    else:
        lines.append("- No non-ignored diff lines.")

    if excluded_files:
        lines.append("")
        lines.append("## 4. Excluded Files (Omitted from Diff Chunks)")
        for ef in excluded_files:
            lines.append(f"- `{ef}`")

    return "\n".join(lines) + "\n"


def validate_git_ref(ref: str, repo: Path) -> None:
    if not ref or ref.startswith("-"):
        raise ValueError(f"Invalid git ref (must not start with '-'): {ref!r}")
    run_cmd(["git", "rev-parse", "--verify", "--end-of-options", ref], cwd=repo)


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate Pre-LLM Review Dossier + chunked diffs.")
    ap.add_argument("--repo", required=True, help="Path to local git repository.")
    ap.add_argument("--out", required=True, help="Output directory for dossier.md and diff_chunk_*.diff.")
    ap.add_argument("--base", default="origin/main", help="Base git ref for local diff mode (default: origin/main).")
    ap.add_argument("--pr", type=int, default=None, help="GitHub PR number (uses gh pr diff / local PR head if checked out).")
    ap.add_argument("--max-lines", type=int, default=500, help="Max diff lines per chunk (default: 500).")
    args = ap.parse_args()

    if args.max_lines <= 0:
        print("Error: --max-lines must be a positive integer.", file=sys.stderr)
        return 2
    if args.pr is not None and args.pr <= 0:
        print("Error: --pr must be a positive integer.", file=sys.stderr)
        return 2

    repo = Path(args.repo).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    diff_mode_desc = f"<={args.max_lines} lines, function-context -W"

    if args.pr is not None:
        label = f"PR #{args.pr}"
        pr_meta_raw = run_cmd(
            ["gh", "pr", "view", str(args.pr), "--json", "headRefOid,baseRefOid,baseRefName"],
            cwd=repo,
            check=False,
        )
        head_oid = ""
        base_oid = ""
        if pr_meta_raw.returncode == 0 and pr_meta_raw.stdout.strip():
            meta = json.loads(pr_meta_raw.stdout)
            head_oid = meta.get("headRefOid", "")
            base_oid = meta.get("baseRefOid", "")

        local_head = run_cmd(["git", "rev-parse", "HEAD"], cwd=repo, check=False).stdout.strip()
        if head_oid and local_head and local_head != head_oid:
            warnings.append(
                f"Local checkout HEAD ({local_head[:10]}) differs from PR #{args.pr} head ({head_oid[:10]}). "
                "Compose env-var and external caller scans reflect the local checkout; check out the PR branch "
                "for exact PR-head context."
            )

        # Prefer local `git diff -W` if both base_oid and head_oid are available locally
        use_local_w = False
        if base_oid and head_oid:
            has_base = run_cmd(["git", "cat-file", "-e", f"{base_oid}^{{commit}}"], cwd=repo, check=False).returncode == 0
            has_head = run_cmd(["git", "cat-file", "-e", f"{head_oid}^{{commit}}"], cwd=repo, check=False).returncode == 0
            use_local_w = has_base and has_head

        if use_local_w:
            diff_text = run_cmd(
                [
                    "git",
                    "-c",
                    "core.quotePath=false",
                    "diff",
                    "--no-color",
                    "--src-prefix=a/",
                    "--dst-prefix=b/",
                    "-W",
                    f"{base_oid}...{head_oid}",
                    "--",
                ],
                cwd=repo,
            ).stdout
        else:
            diff_mode_desc = f"<={args.max_lines} lines, 3-line unified via gh pr diff"
            diff_text = run_cmd(["gh", "pr", "diff", str(args.pr), "--color=never"], cwd=repo).stdout
    else:
        validate_git_ref(args.base, repo)
        label = f"{args.base}...HEAD"
        diff_text = run_cmd(
            [
                "git",
                "-c",
                "core.quotePath=false",
                "diff",
                "--no-color",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "-W",
                f"{args.base}...HEAD",
                "--",
            ],
            cwd=repo,
        ).stdout

    file_diffs = split_diff_by_file(diff_text)
    changed_files = [p for p, _ in file_diffs]
    risks = scan_risks(diff_text, changed_files, repo)
    callers, caller_errors = find_external_callers(repo, risks["modified_symbols"], set(changed_files))
    chunks, excluded_files = write_chunks(file_diffs, out_dir, args.max_lines)

    dossier_md = render_dossier(
        label, diff_mode_desc, changed_files, risks, callers, caller_errors, chunks, excluded_files, warnings
    )
    (out_dir / "dossier.md").write_text(dossier_md, encoding="utf-8")
    (out_dir / "dossier.json").write_text(
        json.dumps(
            {
                "label": label,
                "diff_mode": diff_mode_desc,
                "warnings": warnings,
                "changed_files": changed_files,
                "excluded_files": excluded_files,
                "risks": risks,
                "external_callers": callers,
                "caller_errors": caller_errors,
                "chunks": chunks,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print(
        f"Wrote {out_dir / 'dossier.md'} "
        f"({len(chunks)} chunk(s), {len(risks['pattern_hits'])} risk hit(s), {len(callers)} symbol caller group(s))"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
