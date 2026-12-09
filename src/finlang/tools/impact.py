# impact.py
# FinLang — Rule-Change Impact Analysis (SOL-105 Branch 1)
# Copyright (C) 2026 FinLang Ltd
#
# This file is part of FinLang, licensed under the GNU Affero General Public
# License v3.0 or later. See <https://www.gnu.org/licenses/agpl-3.0.html>.
#
# Commercial licensing: contact@finlang.co.uk

"""
Rule-change impact analysis for FinLang (SOL-105).

Runs the same normalised input frame through two rulepacks — baseline
(`--rules`) and candidate (`--impact-rules`) — and reports exactly what
the change does: which rows re-categorise, the indicative amount moved
between categories, which rules gain or lose matches, and row-level
before/after attribution.

Architecture: one frame, two passes, in-process. Both passes share the
same loaded/mapped/normalised frame, so row identity and order are
identical by construction — none of reconcile's alignment machinery is
needed, and determinism is inherited from the engine. Pass isolation is
guaranteed by `run_audit`'s internal `df.copy()` (engine purity verified
against source at build time; regression-tested via the leak-detector
test in test_impact.py).

Diff semantics:
  - Behavioural change  = any difference in category, flags, status, memo, or exclude.
    Flags compare by SET equality (space-separated tokens; the engine
    de-duplicates tokens and attaches no semantics to order).
    Behavioural changes drive exit code 3 — review required.
  - Attribution-only    = same outcome, different rule produced it
    (rename, reorder, shadow). Reported prominently, never gating —
    harmless renames must not make CI noisy.

Amount discipline: indicative sums use the engine-normalised amount
column. Float sums are reproducible (same input → same sum, every run)
but are not accounting-grade decimal arithmetic — the disclaimer ships
in the CLI summary itself, not only in docs.

No printing in this module's analysis path — `run_impact` returns data;
the CLI layer prints `format_summary`'s lines.
"""

import csv
import hashlib
import json
import math
import os
import time
from collections import Counter
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import NamedTuple, List, Dict, Any, Optional

import pandas as pd

from finlang import __version__
from finlang.engine.finlang_engine import parse_action, run_audit
from finlang.utils.report_artifacts import managed_reports
from finlang.tools.reconcile import index_audit_entries, _RowWriters


IMPACT_ARTIFACTS = ("impact_report.json", "impact_report.html", "impact_changes.csv")

_ENGINE_COLS = ["counterparty", "amount", "date", "memo",
                "category", "flags", "status", "exclude"]
_UNCATEGORISED = "(uncategorised)"
FLOAT_DISCLAIMER = ("Indicative totals — float arithmetic, "
                    "not accounting-grade.")


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

class ImpactResult(NamedTuple):
    rows_compared: int
    behavioural_changed: int
    attribution_changed: int
    rows_stable: int
    # Aggregates — tuples of plain dicts (immutable defaults; JSON-ready).
    transitions: tuple        # {old_category, new_category, rows, indicative_amount}
    rule_deltas: tuple        # {rule, matches_baseline, matches_candidate, delta, presence}
    flag_deltas: tuple        # {flag, rows_gained, rows_lost}
    status_deltas: tuple      # {status, rows_baseline, rows_candidate, delta}
    changed_rows: tuple       # row-level dicts, sorted by row_number (artefact source)
    input_file: str
    baseline_rules_file: str
    candidate_rules_file: str
    duration_seconds: float
    # SHA-256 of the rule TEXT each pass actually consumed (the combined
    # rules file) — ties the report to the exact text reviewed. "" when
    # no hash source was provided (direct API calls without files).
    baseline_rules_sha256: str = ""
    candidate_rules_sha256: str = ""


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _tokens(s: str) -> frozenset:
    """Flag string → set of tokens (engine semantics: order carries none)."""
    return frozenset(str(s).split())


def _changed_flags(before: pd.Series, after: pd.Series):
    """Collect disputed tokens and counts only for distinct pairs of unequal strings."""
    different = before != after
    if not different.any():
        return {}, []
    pairs = pd.DataFrame({"before": before[different], "after": after[different]})
    disputed = {}
    gained, lost = Counter(), Counter()
    for (old, new), positions in pairs.groupby(["before", "after"], sort=False).groups.items():
        old_tokens, new_tokens = _tokens(old), _tokens(new)
        if old_tokens == new_tokens:
            continue
        tokens = tuple(sorted(old_tokens ^ new_tokens))
        disputed.update((i, tokens) for i in positions)
        for token in new_tokens - old_tokens:
            gained[token] += len(positions)
        for token in old_tokens - new_tokens:
            lost[token] += len(positions)
    deltas = [{"flag": token, "rows_gained": gained[token], "rows_lost": lost[token]}
              for token in sorted(gained.keys() | lost.keys())]
    return disputed, deltas


def _result_col(df: pd.DataFrame, name: str, n: int) -> pd.Series:
    """Engine-managed column as a clean positional string Series."""
    if name in df.columns:
        return df[name].fillna("").astype(str).reset_index(drop=True)
    return pd.Series([""] * n, dtype=object)


def _writer_names(writers: Optional[_RowWriters]) -> Dict[str, str]:
    """Use the same field and per-token writers as the comparison report."""
    if writers is None:
        return {}
    names = {field: rule.name for field, rule in writers.fields.items()}
    names.update((f"flags[{token}]", rule.name) for token, rule in writers.flags.items())
    return names


def _rule_cell(labels: List[str], names: Dict[str, str]) -> str:
    if len(labels) == 1:
        return names.get(labels[0], "")
    return "; ".join(f"{label}: {names[label]}" for label in labels if label in names)


def _scalar_operation(actions):
    """Summarize a rule's actions on one text field after its last assignment."""
    op, value = actions[0]
    if op == "=":
        for _, suffix in actions[1:]:
            value = f"{value} {suffix}".strip()
        return op, value, False
    # The engine strips after every append. Blank suffixes after a nonempty
    # append do nothing. A leading blank append can trim an existing input.
    suffix = " ".join(text.rstrip() for _, text in actions if text.strip())
    return op, suffix, not value.strip()


def _scalar_programs(rules):
    """For fields that can append in this comparison, group each rule's effective actions."""
    programs = {}
    appended = set()
    for rule in rules:
        actions = tuple(rule.get("set", ()))
        if actions in programs:
            continue
        fields = {}
        for action in actions:
            field, op, value = parse_action(action)
            if field not in ("category", "status", "memo"):
                continue
            if op == "=":
                fields[field] = [(op, value)]  # replaces all earlier actions on this field
            else:
                appended.add(field)
                fields.setdefault(field, []).append((op, value))
        programs[actions] = fields
    return appended, {key: {field: _scalar_operation(ops) for field, ops in fields.items() if field in appended}
                      for key, fields in programs.items()}


def _scalar_history(audit, programs):
    """Keep the assignment and subsequent effective appends for each row and field."""
    history = {}
    for entry in audit:
        fields = programs.get(tuple(entry.get("set", ())), {})
        for field, (op, value, trim_first) in fields.items():
            change = entry.get("changes", {}).get(field)
            if op == "+=" and not change:
                continue  # an append that left the value untouched contributed nothing
            before = (change or {}).get("old") or ""
            part = (entry["rule"], op, value, trim_first and before != before.strip())
            row = history.setdefault(entry["index"], {})
            if op == "=":
                row[field] = [part]
            else:
                row.setdefault(field, []).append(part)
    return history


def _different_contributors(old, new, value_changed):
    """Discard identical contributions anywhere in the ordered assignment/append history."""
    left = old if value_changed else [part[0] for part in old]
    right = new if value_changed else [part[0] for part in new]
    if left == right:
        return "", ""
    before, after = [], []
    for tag, i, j, k, m in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag != "equal":
            before.extend(part[0] for part in old[i:j])
            after.extend(part[0] for part in new[k:m])
    return ", ".join(dict.fromkeys(before)), ", ".join(dict.fromkeys(after))


def _row_attribution(audit_a, audit_b, field_changes, disputed_flags, behavioural, rules):
    """Explain changed outcomes; for equal outcomes compare the writers by name."""
    writers_a, _ = index_audit_entries(audit_a)
    writers_b, _ = index_audit_entries(audit_b)
    appended, programs = _scalar_programs(rules)
    history_a = _scalar_history(audit_a, programs) if appended else {}
    history_b = _scalar_history(audit_b, programs) if appended else {}
    n = len(behavioural)
    old_rules, new_rules = [""] * n, [""] * n
    attribution_only = pd.Series(False, index=range(n))
    for i in writers_a.keys() | writers_b.keys():
        old = _writer_names(writers_a.get(i))
        new = _writer_names(writers_b.get(i))
        changed_writers = set()
        for field in appended:
            old.pop(field, None)
            new.pop(field, None)
            before, after = _different_contributors(
                history_a.get(i, {}).get(field, []), history_b.get(i, {}).get(field, []),
                field_changes[field].iat[i])
            if before:
                old[field] = before
            if after:
                new[field] = after
            if before or after:
                changed_writers.add(field)
        if behavioural.iat[i]:
            labels = [field for field, changes in field_changes.items() if changes.iat[i]]
            labels.extend(f"flags[{token}]" for token in disputed_flags.get(i, ()))
        else:
            changed_writers.update(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))
            if not changed_writers:
                continue
            labels = sorted(changed_writers)
            attribution_only.iat[i] = True
        old_rules[i] = _rule_cell(labels, old)
        new_rules[i] = _rule_cell(labels, new)
    return old_rules, new_rules, attribution_only


def _rule_match_counts(audit_log: List[Dict[str, Any]]) -> Counter:
    """Rule name → number of rows it fired on (full-mode audit entries)."""
    return Counter(
        entry.get("rule", "")
        for entry in audit_log
        if isinstance(entry, dict) and isinstance(entry.get("index"), int)
    )


def _rule_names(rules: List[Dict[str, Any]]) -> List[str]:
    return [r.get("name", f"<unnamed_{i}>") for i, r in enumerate(rules)]


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def _distinguish_rule_names(baseline, candidate):
    """Assign occurrence numbers only to names repeated within either rulebook."""
    counts = Counter(_rule_names(baseline)) | Counter(_rule_names(candidate))
    reserved = set(counts)
    labels = {}
    for name, count in counts.items():
        if count < 2:
            continue
        for ordinal in range(1, count + 1):
            label = f"{name} [#{ordinal}]"
            while label in reserved:
                label += "#"
            reserved.add(label)
            labels[name, ordinal] = label
    if not labels:
        return baseline, candidate, {}
    definitions = {}
    for rules in (baseline, candidate):
        for rule, name in zip(rules, _rule_names(rules)):
            signature = (tuple(rule.get("match", ())), tuple(rule.get("set", ())))
            definitions.setdefault(name, set()).add(signature)
    # Exact copies have the same human explanation. Their match counts still
    # retain distinct identities so a single report row cannot exceed its cohort.
    display = {label: name for (name, _), label in labels.items() if len(definitions[name]) == 1}

    def identify(rules):
        seen = Counter()
        result = []
        for rule, name in zip(rules, _rule_names(rules)):
            seen[name] += 1
            result.append({**rule, "name": labels.get((name, seen[name]), name)})
        return result

    return identify(baseline), identify(candidate), display


def _sha256_of_rules_text(path: Optional[str]) -> str:
    """SHA-256 of the rule TEXT in a (combined) rules file.

    The CLI's `_combine_rules` wraps each source in provenance marker
    lines (`# --- BEGIN <name> ---` / `# --- END ---`) that embed the
    source FILENAME — two files with identical rule content would hash
    differently through them. Those markers are semantically inert
    comments, so they are excluded: the hash covers the rule text the
    engine actually evaluates. Newlines normalised to \\n so the digest
    is platform-independent. "" when path absent/unreadable.
    """
    if not path or not os.path.exists(str(path)):
        return ""
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            text = stream.read()
    except OSError:
        return ""
    kept = [
        line for line in text.splitlines()
        if not (line.strip().startswith("# --- BEGIN")
                or line.strip().startswith("# --- END"))
    ]
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()


@managed_reports(IMPACT_ARTIFACTS, ("input_file", "baseline_rules_file", "candidate_rules_file",
                                   "baseline_hash_source", "candidate_hash_source"))
def run_impact(
    df: pd.DataFrame,
    baseline_rules: List[Dict[str, Any]],
    candidate_rules: List[Dict[str, Any]],
    input_file: str = "",
    baseline_rules_file: str = "",
    candidate_rules_file: str = "",
    output_dir: Optional[str] = None,
    baseline_hash_source: Optional[str] = None,
    candidate_hash_source: Optional[str] = None,
    emit_html: bool = False,
) -> ImpactResult:
    """Run impact analysis: one frame, two passes, vectorised diff.

    Args:
        df: The loaded/mapped/normalised input frame (the CLI's frame,
            post-normalisation, pre-engine). Never mutated.
        baseline_rules: Parsed rule dicts from `--rules` (+ packs).
        candidate_rules: Parsed rule dicts from `--impact-rules`.
        input_file / *_rules_file: Basenames for reporting.
        output_dir: If set, write `impact_report.json` (always) and
            `impact_changes.csv` (when changed rows exist) here.
        baseline_hash_source / candidate_hash_source: Paths to the rule
            text each pass actually consumed (the CLI passes the combined
            temp files). SHA-256 of these ties the report to the exact
            reviewed text.
        emit_html: If True (and ``output_dir`` is set), additionally write
            a self-contained ``impact_report.html`` alongside the JSON/CSV.
            Lazy-imports ``impact_html`` so non-HTML runs stay decoupled.

    Returns:
        ImpactResult. Caller prints `format_summary(result)` and exits 3
        when `behavioural_changed > 0`, else 0.
    """
    t0 = time.perf_counter()
    baseline_rules, candidate_rules, display_names = _distinguish_rule_names(baseline_rules, candidate_rules)
    n = len(df)
    engine_cols = [c for c in _ENGINE_COLS if c in df.columns]
    base_frame = df[engine_cols].reset_index(drop=True)  # Audit indices refer to row positions.

    # Attribution must stay complete for the per-rule deltas: raise the
    # audit ceiling to worst-case firings (every rule on every row).
    # CLI runs keep the default cap — this is analysis-mode only.
    audit_cap = max(
        n * max(len(baseline_rules), len(candidate_rules), 1), 5000)

    # Two passes. run_audit copies its input internally (verified pure —
    # pass A cannot contaminate pass B; see test_12_pass_isolation).
    df_a, audit_a = run_audit(base_frame, baseline_rules,
                              audit_mode="full", audit_max=audit_cap)
    df_b, audit_b = run_audit(base_frame, candidate_rules,
                              audit_mode="full", audit_max=audit_cap)

    cat_a, cat_b = _result_col(df_a, "category", n), _result_col(df_b, "category", n)
    fl_a, fl_b = _result_col(df_a, "flags", n), _result_col(df_b, "flags", n)
    st_a, st_b = _result_col(df_a, "status", n), _result_col(df_b, "status", n)

    memo_a, memo_b = _result_col(df_a, "memo", n), _result_col(df_b, "memo", n)
    # An absent exclude marker leaves the row included, just like explicit False.
    no_exclusions = pd.Series(False, index=base_frame.index)
    ex_a = df_a.get("exclude", no_exclusions).reset_index(drop=True)
    ex_b = df_b.get("exclude", no_exclusions).reset_index(drop=True)
    disputed_flags, flag_deltas = _changed_flags(fl_a, fl_b)

    cat_changed = cat_a != cat_b
    field_changes = {"category": cat_changed, "status": st_a != st_b,
                     "memo": memo_a != memo_b, "exclude": ex_a != ex_b}
    behavioural = cat_changed | field_changes["status"] | field_changes["memo"] | field_changes["exclude"]
    if disputed_flags:
        behavioural.loc[list(disputed_flags)] = True

    def explanations(audit):
        if not display_names:
            return audit
        return [{**entry, "rule": display_names.get(entry["rule"], entry["rule"])}
                if "rule" in entry else entry for entry in audit]

    rule_a, rule_b, attribution_only = _row_attribution(
        explanations(audit_a), explanations(audit_b), field_changes, disputed_flags, behavioural, baseline_rules + candidate_rules)

    amounts = pd.to_numeric(
        df["amount"], errors="coerce").astype("float64").fillna(0.0).abs().reset_index(drop=True) \
        if "amount" in df.columns else pd.Series([0.0] * n)

    # Transition matrix: category-changed rows, indicative absolute amounts.
    transitions: List[dict] = []
    if cat_changed.any():
        tdf = pd.DataFrame({
            "old_category": cat_a[cat_changed].replace("", _UNCATEGORISED),
            "new_category": cat_b[cat_changed].replace("", _UNCATEGORISED),
            "amount": amounts[cat_changed],
        })
        grouped = (tdf.groupby(["old_category", "new_category"], sort=True)
                   .agg(rows=("amount", "size"),
                        indicative_amount=("amount", "sum"))
                   .reset_index())
        grouped = grouped.sort_values(
            ["indicative_amount", "old_category", "new_category"],
            ascending=[False, True, True])
        for rec in grouped.to_dict("records"):
            rec["rows"] = int(rec["rows"])
            if not math.isfinite(rec["indicative_amount"]):
                raise ValueError("Impact transition volume exceeds the supported numeric range")
            rec["indicative_amount"] = round(float(rec["indicative_amount"]), 2)
            transitions.append(rec)

    # Per-rule match deltas (baseline order first, then candidate-only rules).
    counts_a = _rule_match_counts(audit_a)
    counts_b = _rule_match_counts(audit_b)
    names_a = _rule_names(baseline_rules)
    names_b = _rule_names(candidate_rules)
    ordered = list(dict.fromkeys(names_a + names_b))
    rule_deltas: List[dict] = []
    for name in ordered:
        in_a, in_b = name in names_a, name in names_b
        presence = "present" if (in_a and in_b) else ("removed" if in_a else "new")
        ma, mb = int(counts_a.get(name, 0)), int(counts_b.get(name, 0))
        rule_deltas.append({
            "rule": name, "matches_baseline": ma, "matches_candidate": mb,
            "delta": mb - ma, "presence": presence,
        })

    # Status deltas: per value, row counts both sides.
    vc_a, vc_b = st_a.value_counts(), st_b.value_counts()
    status_deltas: List[dict] = []
    for status in sorted(set(vc_a.index) | set(vc_b.index)):
        if status == "":
            continue
        ra, rb = int(vc_a.get(status, 0)), int(vc_b.get(status, 0))
        if ra != rb:
            status_deltas.append({"status": status, "rows_baseline": ra,
                                  "rows_candidate": rb, "delta": rb - ra})

    # Row-level changed rows (artefact source — written to CSV in Branch 2).
    changed_mask = behavioural | attribution_only
    changed_rows: List[dict] = []
    if changed_mask.any():
        change_class = behavioural.map(
            {True: "behavioural", False: "attribution"})
        ctx = pd.DataFrame({
            "row_number": pd.RangeIndex(1, n + 1),
            "counterparty": _result_col(df, "counterparty", n),
            "amount": _result_col(df, "amount", n),
            "date": _result_col(df, "date", n),
            "memo": _result_col(df, "memo", n),
            "old_category": cat_a, "new_category": cat_b,
            "old_flags": fl_a, "new_flags": fl_b,
            "old_status": st_a, "new_status": st_b,
            "old_rule": rule_a, "new_rule": rule_b,
            "change_class": change_class,
            "old_memo": memo_a, "new_memo": memo_b,
            "old_exclude": ex_a, "new_exclude": ex_b,
        })
        changed_rows = ctx[changed_mask].to_dict("records")

    behavioural_count = int(behavioural.sum())
    attribution_count = int(attribution_only.sum())

    result = ImpactResult(
        rows_compared=n,
        behavioural_changed=behavioural_count,
        attribution_changed=attribution_count,
        rows_stable=n - behavioural_count - attribution_count,
        transitions=tuple(transitions),
        rule_deltas=tuple(rule_deltas),
        flag_deltas=tuple(flag_deltas),
        status_deltas=tuple(status_deltas),
        changed_rows=tuple(changed_rows),
        input_file=input_file,
        baseline_rules_file=baseline_rules_file,
        candidate_rules_file=candidate_rules_file,
        duration_seconds=round(time.perf_counter() - t0, 3),
        baseline_rules_sha256=_sha256_of_rules_text(baseline_hash_source),
        candidate_rules_sha256=_sha256_of_rules_text(candidate_hash_source),
    )

    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        if result.changed_rows:
            _write_changes_csv(result, output_dir)
        if emit_html:
            # Lazy import keeps impact.py decoupled from the HTML module for
            # runs that don't need it (same pattern as reconcile/reconcile_html).
            from finlang.tools.impact_html import generate_html_report
            generate_html_report(
                result, os.path.join(output_dir, "impact_report.html")
            )
        _write_report_json(result, output_dir)

    return result


# ---------------------------------------------------------------------------
# Artefacts (SOL-105 Branch 2)
# ---------------------------------------------------------------------------

_CHANGES_CSV_COLUMNS = [
    "row_number", "counterparty", "amount", "date", "memo",
    "old_category", "new_category", "old_flags", "new_flags",
    "old_status", "new_status", "old_rule", "new_rule", "change_class",
    "old_memo", "new_memo", "old_exclude", "new_exclude",
]


def _write_report_json(result: ImpactResult, output_dir: str) -> None:
    """Write impact_report.json — versioned schema `impact/1`."""
    report: Dict[str, Any] = {
        "schema": "impact/1",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "finlang_version": __version__,
        "input_file": result.input_file,
        "baseline_rules_file": result.baseline_rules_file,
        "candidate_rules_file": result.candidate_rules_file,
        "baseline_rules_sha256": result.baseline_rules_sha256,
        "candidate_rules_sha256": result.candidate_rules_sha256,
        "rows_compared": result.rows_compared,
        "behavioural_changed": result.behavioural_changed,
        "attribution_changed": result.attribution_changed,
        "rows_stable": result.rows_stable,
        "transitions": list(result.transitions),
        "rule_deltas": list(result.rule_deltas),
        "flag_deltas": list(result.flag_deltas),
        "status_deltas": list(result.status_deltas),
        "amount_note": FLOAT_DISCLAIMER,
        "duration_seconds": result.duration_seconds,
        "status": ("REVIEW REQUIRED" if result.behavioural_changed
                   else "NO BEHAVIOURAL CHANGE"),
    }
    path = os.path.join(output_dir, "impact_report.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)


def _write_changes_csv(result: ImpactResult, output_dir: str) -> None:
    """Write impact_changes.csv — row-level before/after, sorted by
    row_number (positional honesty, per the reconcile precedent)."""
    path = os.path.join(output_dir, "impact_changes.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(_CHANGES_CSV_COLUMNS)
        for row in result.changed_rows:
            writer.writerow([row.get(col, "") for col in _CHANGES_CSV_COLUMNS])


# ---------------------------------------------------------------------------
# CLI summary (the CLI layer prints these lines)
# ---------------------------------------------------------------------------

def format_summary(result: ImpactResult) -> List[str]:
    """Build the CLI summary lines (mirrors reconcile's summary register)."""
    lines: List[str] = []
    lines.append(
        f"Impact analysis: {result.baseline_rules_file} -> "
        f"{result.candidate_rules_file} on {result.input_file} "
        f"({result.rows_compared:,} rows, {result.duration_seconds:.1f}s)"
    )
    pct_stable = (100.0 * result.rows_stable / result.rows_compared
                  if result.rows_compared else 100.0)
    lines.append(
        f"   {result.behavioural_changed} behavioural change(s), "
        f"{result.attribution_changed} attribution-only, "
        f"{result.rows_stable} stable ({pct_stable:.2f}% stable)"
    )
    for t in list(result.transitions)[:5]:
        lines.append(
            f"   {t['old_category']} -> {t['new_category']}: "
            f"{t['rows']} row(s), indicative amount {t['indicative_amount']:,.2f}"
        )
    if len(result.transitions) > 5:
        lines.append(f"   ... and {len(result.transitions) - 5} more transition(s)")
    added = sum(1 for r in result.rule_deltas if r["presence"] == "new")
    removed = sum(1 for r in result.rule_deltas if r["presence"] == "removed")
    if added or removed:
        lines.append(f"   Rules added: {added}, removed: {removed}")
    lines.append(f"   {FLOAT_DISCLAIMER}")
    if result.behavioural_changed:
        lines.append(
            f"   Result: REVIEW REQUIRED — {result.behavioural_changed} "
            f"row(s) change behaviour (exit 3)"
        )
    else:
        lines.append("   Result: no behavioural changes (exit 0)")
    return lines
