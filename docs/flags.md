# 🚩 FinLang Flags & Canonical Formats
> **Applies to:** FinLang v0.7+
> **Status:** Active
> **Last verified:** v0.9.3

This page defines the **single source of truth** for CLI flags and their **expected input formats**.
These definitions cover FinLang 0.9.3.

---

## 1) Date & Time Flags

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--since-date` | **ISO 8601** `YYYY-MM-DD` (e.g., `2025-01-01`) | Filter records with `date >= since_date` | Implemented only for `finlang-discover`. |
| `--dayfirst` | *(boolean switch)* | Interpret ambiguous dates as **DD/MM/YYYY** | `05/01/2026` means 1 May by default or 5 January with this switch. ISO dates keep their calendar date in either mode. |
| `--date-format` | e.g., `"%d/%m/%Y"` | Explicit parser for custom formats | Overrides ambiguity. Prefer ISO when possible. |

Six-digit dates use `MMDDYY` by default and `DDMMYY` with `--dayfirst`. An English weekday such as `Mon` or `Monday,` can precede the date in either mode. With an explicit format, include the weekday directive if the input contains one, for example `%a %d/%m/%Y` for `Mon 05/01/2026`.

**Locale guidance:** One locale per run. See **[i18n Examples](i18n_examples.md)** for regional recipes.

---

## 2) Number & Locale Flags

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--decimal` | `.` or `,` | Decimal character | EU often uses `,` (comma). |
| `--thousands` | `,` `.` `'` or space (`' '`) | Thousands separator | Switzerland commonly uses **apostrophe `'`**. |
| `--encoding` | `utf-8-sig` *(default)*, `auto`, `utf-8`, `latin-1`, … | CSV text encoding | `auto` safely detects UTF-8 / Latin-1 in most cases. |
| `--input-safe-text` | boolean | Read a spreadsheet-protected FinLang export | Categorise reads raw bank text by default. Discover normally reads protected output. Use `--no-input-safe-text` for raw Discover input. |
| `--output-text-format` | `legacy` (default) or `reversible` | Select how spreadsheet-protected text is written | Use `reversible` when saving an export for another FinLang run. |
| `--output-encoding` | `utf-8` *(default)* or any valid codec | Output CSV encoding | Use when downstream tools require a specific codec. |
| `--verify` | *(flag, no value)* | Fast SHA-256 integrity check | Post-engine fingerprint comparison on immutable fields. See [verify.md](verify.md). |
| `--verify-full` | *(flag, no value)* | Full integrity check | Fingerprint + field-by-field comparison. See [verify.md](verify.md). |
| `--verify-output-dir` | Directory path | Verification artifact output | Writes `verify_report.json`, `verify_proof.csv`, and `verify_mismatches.csv` (on failure). Requires `--verify` or `--verify-full`. |

**Shell safety:** Always quote separator characters to prevent shell interpretation:
```bash
--decimal ","   --thousands "."   # EU
--decimal "."   --thousands ","   # UK/US with explicit thousands
--thousands "'"                   # Switzerland (apostrophe)
```
> **Why?** PowerShell treats bare `,` `;` `'` as operators. Quoting works safely in **all** shells (PowerShell, Bash, CMD).
>
> **Bash/Linux users:** Quoting is optional for most separators but recommended for consistency across environments.

**Common pitfalls:**  
- “199,99 → 19999.0” = wrong `--decimal/--thousands` pairing.  
- CR/DR suffixes and trailing minus are normalized automatically.

---

## 3) Strictness & Safety

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--strict-parse` | *(boolean switch)* | Enforce delimiter/header consistency | Fails early on malformed CSVs. |
| `--fail-threshold` | **fraction `0.0–1.0`** (e.g., `0.05`) | Abort if drop-rate exceeds threshold | Protects against silent data loss. |
| `--headless` | *(boolean switch)* | Suppress non-essential console output | Good for CI. |
| `--timings` | *(boolean switch)* | Report phase timings | Pairs well with `--fastio`. |

---

## 4) Performance

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--fastio` | *(boolean switch)* | Prefer PyArrow for I/O | 20–40% speed-up on large files (PyArrow ≥ 16). |

---

## 5) Rules, Maps & Auditing (Core CLI)

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--version` | — | Print the installed version (e.g. `FinLang 0.9.3`) and exit | Processes nothing. |
| `--rules` | Path(s) to `.fin` file(s) | Load user rules in command-line order | You can repeat the flag. On v0.9.1 and earlier, use a single flag with all paths. |
| `--include-pack` | Comma list (e.g., `retail,sanity`) | Include bundled rule packs | Optional. |
| `--map` | Path to header map JSON | Apply canonical field mapping | Defaults to built-in map if omitted. |
| `--audit` | Output path (`.json`) | Write audit log | Use with `--audit-mode`. |
| `--audit-mode` | `none` \| `lite` \| `full` | Diff verbosity | `lite` default; `full` for validation. |

---

## 5b) Reconciliation (v0.7.8+)

Independent ML validation layer. Compares FinLang's deterministic categorisation against an external system's CSV output. See [reconciliation.md](reconciliation.md) for the full feature explainer.

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--reconcile` | Path to ML output CSV | Trigger reconciliation against this file | Requires `--audit` AND `--audit-mode full`. Row count must match FinLang's output in positional mode; `--reconcile-key` relaxes this (match by key instead). |
| `--reconcile-fields` | Comma list (e.g., `category` or `category,flags`) | Fields to compare | Default: `category`. Empty value rejected at parse time. |
| `--verify-html` | *(flag, no value)* | Additionally emit `verify_report.html` — a readable integrity report | Requires `--verify` or `--verify-full`, AND `--verify-output-dir`. |
| `--reconcile-output-dir` | Directory path | Where to write `reconcile_report.json` and `reconcile_mismatches.csv` | Required when `--reconcile-html` is set. |
| `--reconcile-html` | *(flag, no value)* | Additionally emit `reconcile_report.html` | Requires BOTH `--reconcile` AND `--reconcile-output-dir`. |
| `--reconcile-identity-fields` | Comma list (e.g., `date,amount,counterparty`) | Identity guard: verify the named fields match positionally before comparing reconcile fields | Requires `--reconcile`. Empty value rejected at parse time. Misalignment = exit 1 + `reconcile_identity_failures.{csv,json}`; mismatch reporting suppressed. Mutually exclusive with `--reconcile-key`. |
| `--reconcile-key` | Comma list (e.g., `date,amount,counterparty`) | Key-based alignment: match rows by canonicalised composite key instead of position | Requires `--reconcile`. Empty value rejected at parse time. Row counts may differ; orphans → exit 3 + `reconcile_orphans_*.csv`; duplicate keys (either side) → exit 1. Mutually exclusive with `--reconcile-identity-fields`. |
| `--reconcile-date-format` | strftime format (e.g., `%d/%m/%Y`) | State the ML output's date convention explicitly instead of letting reconcile infer it from the column | Requires `--reconcile` plus `--reconcile-identity-fields` or `--reconcile-key` (the format only acts during alignment; positional field comparison does not parse dates, so the inert combination is exit 2, not a silent no-op). The format is validated against the actual ML dates — a format that does not parse them is exit 1. The decision (inferred / explicit / assumed) is recorded in `reconcile_report.json` as `ml_date_convention`. |

**Exit codes for reconciliation:**
- `0` — engine succeeded, all post-engine checks passed (verify and reconcile both clean)
- `1` — structural error (row-count mismatch in positional mode, missing reconcile/key field on either side, missing ML file, identity-guard failure via `--reconcile-identity-fields`, duplicate keys in `--reconcile-key` mode, explicit `--reconcile-date-format` that does not parse the ML dates)
- `2` — validation error (`--reconcile` without `--audit-mode full`, `--reconcile-html` without `--reconcile-output-dir`, empty `--reconcile-fields`/`--reconcile-identity-fields`/`--reconcile-key`, alignment flags without `--reconcile`, both alignment flags together, `--reconcile-date-format` without an alignment mode)
- `3` — reconciliation mismatch detected (one or more rows disagree, and/or orphan rows in key mode)

`--verify` and `--reconcile` are orthogonal. Both can run in the same invocation; both report independently. Exit code 3 is set if either fails.

---

## Impact analysis (`--impact-rules`)

Rule-change impact analysis: the same input runs through the baseline (`--rules`) and a candidate rulepack; the report shows what the change does before it goes live.

| Flag | Canonical Input | Meaning | Notes |
|-----|------------------|--------|------|
| `--impact-rules` | Path to candidate `.fin` file | Activate impact analysis (baseline vs candidate) | Mutually exclusive with `--reconcile` and `--verify`/`--verify-full`. Writes no categorised output — `--output` is not required in this mode. |
| `--impact-output-dir` | Directory path | Where to write `impact_report.json` + `impact_changes.csv` | Required in impact mode; created if absent. |
| `--impact-html` | *(flag, no value)* | Additionally emit a self-contained `impact_report.html` | Requires `--impact-rules` (and `--impact-output-dir`). Row-level table capped at 50; full set in the CSV. |

**Exit codes for impact analysis:**
- `0` — no behavioural changes (attribution-only changes may exist; reported, never gating)
- `2` — validation error (missing `--impact-output-dir`, combined with `--reconcile` or `--verify`, `--impact-output-dir` without `--impact-rules`, `--impact-html` without `--impact-rules`)
- `3` — behavioural changes detected (a difference in category, flags, status, memo or the exclusion marker) — review required

Behavioural change = category, flags, status, memo or the exclusion marker differs. Attribution-only change = same outcome via a different rule (rename, shadow) — reported in the summary and `impact_changes.csv`, never drives the exit code. Indicative amount totals use float arithmetic, not accounting-grade decimals — the disclaimer appears in the CLI summary itself.

---

## 6) Discover / Suggest (Growth Loop)

**Discover (`finlang-discover`)**

| Flag | Canonical Input | Meaning |
|-----|------------------|--------|
| `--input` | Path to CSV | Source transactions |
| `--candidates` | Path to CSV | Output shortlisted candidate patterns |
| `--all-candidates` (alias: `--all`) | Path to CSV | Output full candidate set with aggregates |
| `--min-count` | Integer | Minimum frequency to include |
| `--min-amount` | Number | Minimum absolute amount |
| `--top-k` | Integer | Limit top results |
| `--since-date` | **ISO** `YYYY-MM-DD` | Time-bounded discovery |
| `--include-excluded` | switch | Include `exclude=True` rows (default: skip) |
| `--strict-parse` | switch | Hardened parsing |
| `--fail-threshold` | **fraction `0.0–1.0`** | Guardrail on drops |
| `--fastio` / `--headless` | switches | I/O speed / quiet mode |
| `--encoding` `--decimal` `--thousands` `--dayfirst` `--date-format` | per above | Locale controls |

**Suggest (`finlang-suggest`)**

| Flag | Canonical Input | Meaning |
|-----|------------------|--------|
| `--input` / `--output` | Paths | Read candidates / write rules |
| `--emit-match` | `exact` \| `fuzzy` | **Use `exact` for 1:1 production rules** |
| `--category` | String | Default category for emitted rules |
| `--prefix` | String | Add label prefix |
| `--rules` | Path | De-dupe against existing rules |
| `--append` / `--overwrite` | switches | File write mode |
| `--no-input-safe-text` | boolean | Suggest reads literal names from an unprotected candidate file. Its default accepts the protected output of Discover. |
| `--quote-style` | `"` \| `'` | Quote character used in suggested rules output. |

---

## 7) Environment Variables

| Variable | Component | Meaning |
|---------|-----------|--------|
| `FINLANG_SAFE_TEXT` | CLI | Enables CSV injection protection (prefix unsafe cells) |
| `FINLANG_AUDIT_MODE` | CLI | Default for `--audit-mode` |
| `FINLANG_AUDIT_MAX` | Engine | Cap audit log size |

---

## 8) Canonical Examples

**UK monthly run w/ date filter (ISO):**
```bash
finlang --input bank.csv --output out.csv --rules rules.fin   --dayfirst --strict-parse --encoding auto --fastio
```

**EU (France/Germany) discovery last 90 days (explicit determinism):**
```bash
finlang-discover --input cat.csv --candidates cand.csv --all-candidates all_cand.csv   --since-date 2025-08-01 --decimal "," --thousands "." --dayfirst --encoding auto   --strict-parse --top-k 50
```

**Suggest exact 1:1 rules from candidates:**
```bash
finlang-suggest --input cand.csv --output draft_rules.fin   --emit-match exact --category "Review" --append
```

---

## 🧪 Audit Reference
Cross-verified against **Independent Technical Audit (Nov 9, 2025)**.
The CLI reference lists options for FinLang v0.9.3.

---

## ⚠️ Known Issues (v0.9.3)

- The amount reader removes the configured thousands separator wherever it occurs. Check the separator against the bank’s export before processing.

---

## Links
- [CLI Reference](cli_reference.md) · [i18n Examples](i18n_examples.md) · [Growth Loop Best Practices](growth_loop_best_practices.md)

© FinLang Ltd
