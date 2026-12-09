# FinLang Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [0.9.3] - 2026-12-09

### Fixed

- Compare and Test a change identify the rules behind differing fields. Test a change includes memo updates and exclusions.
- The importer preserves bank text and reads dates consistently across row order and date-order settings for ISO input. Rejected records are counted. Verify checks mapped fields and the original debit and credit text.
- Report tools protect the input file and clear stale results. Workbench exports support reversible text escaping.

### Upgrade notes

- Write `match:` before `set:` and double-quote patterns with an apostrophe, such as `"*MCDONALD'S*"`. Invalid rule files stop the run with exit code 2.
- Select day-first for UK bank files. Banking Pack v1.0 customers need the corrected 101-rule download.
- See the [full release notes](docs/release_notes/release_notes_v0_9_3.md) for rule-file examples, API changes and pack updates.

## [0.9.2] - 2026-11-18

### Changed
- **The Workbench has a new look (the "Statement" redesign).** The dark navy screens are replaced by a light, calm layout, one task per screen. Screens are named for their job: **Categorise** (was Run), **Rules**, **Find gaps** (was Growth loop), **Test a change** (was Impact), plus Home. Each is a short set of numbered steps. Verify and Compare are switches; the audit trail is a select that defaults to Full. Results open with a banner and tags, and the rows ledger shows the rule that set each row's category. Click a row (or press Enter or Space on it) to open **Why this category**: every rule that matched, in the order it ran, what each one changed, and which earlier result a later rule replaced, with a **Copy explanation** button. **Compare with another system** gains *How rows are paired*: row by row (the default), identity check, or key matching, as one choice. Categorise and Test a change show the equivalent command. The page holds no rule logic of its own: validation and categorisation still go through the engine. See `docs/workbench.md`.

### Fixed
- **Repeating `--rules` now adds the files together.** `--rules a.fin --rules b.fin` used argparse's default `store` action, so each `--rules` replaced the one before and only the last group's files were loaded. The earlier files were dropped with no error, and a missing file in an earlier group wasn't reported. Every listed file now loads, in command-line order, and a missing file in any group is fatal (exit 2). `--rules a.fin b.fin` (one flag, several files) worked before and still does, as does combining either form with `--include-pack`. CLI only: the HTTP API sends one rules file per request and is unaffected. Found because the Banking Pack quick start repeated the flag and ran 1 of its 3 files. Its examples now use the single-flag form, which works on every version.
- **After an upgrade, a browser could show a new Workbench page with an old stylesheet.** `/ui` was served without a `Cache-Control` header, so the browser guessed how long to keep files. It is now served with `Cache-Control: no-cache`: the browser re-checks each load, and an unchanged file still comes back as a `304`. On a page that looks half-styled from an earlier version, press `Ctrl+F5` once.
- **Find gaps:** switching from a carried-over Categorise output to a fresh file failed and did nothing. It now uses the fresh file.
- **Test a change:** the engine-summary table showed nested values as `[object Object]` and pushed the page about 1,700px wide. Nested values are now a collapsible JSON block.

### Tests
- `tests/test_cli_smoke.py` 11 → 13: repeated `--rules` applies both files in order, and a missing named rules file is fatal whether it sits in the first or a later group.
- Standalone Workbench suites: UI-contract 17 → 18 (the `/ui` `Cache-Control` header) and Playwright end-to-end 10 → 99, driving the redesigned screens against a live server and the real CLI. Standalone API suite unchanged at 43. Daily gate unchanged at 204 tests / 10 gates. The engine's categorisation logic is unchanged.

## [0.9.1] - 2026-09-27

### Fixed
- **The Workbench's "Engine output" no longer shows a pandas warning with your install path.** On pandas 3, which a fresh `pip install finlang` resolves, every run raised a `Pandas4Warning` from the CSV formula-injection guard. Since 0.9.0 the server runs the engine as `python -m`, and Python prints deprecation warnings from the program it runs directly, so the Workbench run log showed that warning on every run, with the full path to your Python installation (which usually includes your username). Nothing was sent anywhere, but it looked like a fault and could leak the path in a shared screenshot. The `finlang` command itself stayed silent. Both guards (`run_finlang` and `finlang-discover`, which the Growth loop uses) now select text columns with pandas' documented cross-version form, `include=["object", "string"]`.
- **The CSV formula-injection guard now covers every pandas text column type, on pandas 2 and 3.** On pandas 2, columns of pandas' nullable `string` type were never selected, so formula-leading cells in them (`=`, `+`, `-`, `@`, tab) were not escaped. pandas has also deprecated the behaviour that let the old selector match pandas 3's text columns, so the guard would have gone quiet on a future pandas. **This is a deliberate output change:** formula-leading cells in nullable-string columns are now written with a leading `'`, like every other text column. Standard CSV input produces no such columns, and the golden-master fixtures are unchanged.

### Changed
- **Tests:** four cross-version tests in `tests/test_cli_smoke.py` pin both guards (no warning; dangerous cells escaped in inferred, `object` and nullable-`string` columns, including a pass-through column and discover's example names). CI runs them on pandas 2 (Python 3.10) and pandas 3 (3.11+). The standalone API suite goes 42 → 43 with a test that a clean run returns an empty "Engine output". Daily gate unchanged at 204 tests / 10 gates.

## [0.9.0] - 2026-09-26

### Added
- **The FinLang Workbench (SOL-112)** — `finlang-ui` opens a local browser interface over the same engine as the CLI, Python call and HTTP API. Five screens: **Run** (categorise, audit, verify and reconcile in any combination; every row shown with the rule that decided it; key-results charts from the run's own output; verify and reconcile HTML reports inline; a run log showing the equivalent `finlang` command for every run), **Rules** (editor plus a step-by-step builder; the engine's own parse read back in plain English), **Growth loop** (discover → suggest on a run's output), **Impact** (preview what a rule change moves before shipping it), and **Home**. The server is bound to `127.0.0.1` with no override; the page makes no external requests — no CDN, no telemetry, every asset ships in the wheel. The Workbench contains no rule logic of its own: validation and categorisation both go through the engine. See `docs/workbench.md`.
- **API: `GET /rulepacks`** — the bundled rulepacks by short name, served from the CLI's own `PACK_MAP` so the listing cannot drift from what the engine resolves.
- **API: `POST /rules/validate`** — parse-checks a rules file (upload or text) against the real engine; a parse failure is returned as a result (`ok: false` with the engine's `FATAL` message), not an HTTP error.

### Changed
- **`pip install finlang` now includes the Workbench and API server dependencies.** `fastapi`, `uvicorn[standard]` and `python-multipart` moved from the optional `[api]` extra to base dependencies, so a plain install can run `finlang-ui` (and `finlang-api`) directly. `pip install "finlang[api]"` remains valid as a no-op. On an environment missing the server packages, `finlang-ui` now prints a one-line fix instead of a traceback.
- **API behaviour change — a verify mismatch on `/process` returns HTTP 200, not 422.** When `verify`/`verify_full` is set and the engine exits 3, the response is now **200** with `stats.exit_code = 3`, the categorised `output_csv`, and the report in the normal `verify_report` / `verify_report_html` fields. Previously this was a 422 with the report carried in a structured `detail` object. This makes the exit-3 mapping uniform with `/reconcile` and `/impact`, where a finding was already a 200: a finding is a reported outcome, not a request error. **Clients that branched on a 422 `detail.error == "verify_failed"` should read `stats.exit_code == 3` on a 200 instead.**
- **Standalone test suites: API 29 → 42; new Workbench suites** — 17 UI-contract tests (every response field the screens read) and 10 Playwright end-to-end tests driving a real browser against a live server and CLI. Both remain outside the daily gate by design. Daily gate unchanged at 204 tests / 10 gates; the engine is unchanged in this release.

### Fixed
- **The API and Workbench always run their own engine.** The server located `finlang`, `finlang-discover` and `finlang-suggest` by searching PATH. Launched by full path (a shortcut, a double-click, a service) with no environment on PATH, the page loaded but every run failed; with another FinLang install earlier on PATH, requests could run that install instead. The server now runs each command as a module of its own Python interpreter (`python -m finlang.cli.run_finlang` and the two tools), so it can only ever run the FinLang it was installed with; each run starts from a fresh, private, empty working directory, so a `finlang` package elsewhere on disk (the server's folder, the shared temp directory) cannot shadow the installed one. `/health`'s `cli_resolved` checks the same modules. Subprocess isolation is unchanged. Pinned by three regression tests: PATH empty, a decoy `finlang` first on PATH, and a decoy `finlang` package in the temp root.
- **API `rows_in` / `rows_out` counts are now CSV-record-accurate.** The count was a raw line count read as UTF-8: a quoted field containing a newline was counted as extra rows, and files in other delimiters or encodings could be miscounted. Counting now reuses the engine's own delimiter detection and encoding handling (including `encoding="auto"`), so the reported counts match what the engine read. Categorised output was never affected — only the reported statistics.

## [0.8.3] - 2026-07-26

### Added
- **`--verify-html` (SOL-111)** — a readable integrity report alongside the existing JSON/CSV artefacts. Verification was the only trust-layer feature without one, while being the one aimed most directly at auditors. The report opens by stating the run in plain English (rows read, how dates and amounts were parsed, which locale overrides were supplied — or explicitly that none were), then shows the scope of the check (which fields were compared and which were deliberately not), a fingerprint sample with real before/after hashes, and mismatch detail only when there is any. Self-contained: no JavaScript, no external references, opens offline. Exposed via the API as `verify_html` on `/process`, returning the rendered report inline as `verify_report_html`.

### Changed
- **Reconcile infers the ML side's date convention (fix).** Reconcile canonicalised the ML output's dates with FinLang's own defaults, on a documented assumption that both sides are post-engine CSVs. That does not hold for the feature's main use case — an external ML system emits local formats. An identical transaction whose ML date read `05/01/2026` against FinLang's ISO `2026-01-05` was reported as **two orphans**, silently (pandas only warns when it must override, i.e. the unambiguous case). Reconcile now infers the convention from the ML date column, accepts `--reconcile-date-format` when the data cannot settle it, and records the decision in `reconcile_report.json` as `ml_date_convention` (`inferred` / `explicit` / `assumed`). Measured ~6% faster than before, since pandas no longer re-parses values under a mismatched convention. An explicit format is validated against the actual ML dates before being applied — a format that does not parse the data is a structural failure (exit 1), never recorded as applied; and because the format only ever acts during identity/key alignment, passing it in positional mode is fatal (exit 2) rather than a silent no-op. Exposed via the API as `reconcile_date_format` on `/reconcile`.
- **Daily test gate: 187 -> 204 tests**, 10 gates unchanged (Gate 4 engine: 26 -> 27; Gate 8 verify: 18 -> 29; Gate 10 reconcile + impact: 55 -> 60). Standalone API gate: 26 -> 29. Ship-with-repo CLI smoke tests: 5 -> 7 (`--help` renders for every entry point; `FINLANG_AUDIT_MAX` validation).

### Fixed
- **`FINLANG_AUDIT_MAX` is validated at startup.** A non-integer value previously crashed engine import with a raw traceback, and a negative value was accepted — silently corrupting audit capping arithmetic. Both are now a clean `FATAL` exit 2 naming the variable. The `run_audit(audit_max=...)` parameter enforces the same non-negative contract for direct in-process callers (raises `ValueError` instead of accepting `-1`).
- **docs: the default 5K integrity-harness run was described as fingerprint-only** (`benchmarks.md`); it runs full field-by-field + fingerprint validation — fast mode starts above the `--threshold` row count (default 100,000).

## [0.8.2] - 2026-07-20

### Changed
- **`--verify` is vectorised (SOL-110, supersedes SOL-039)** — the read/normalise/compare path now loads both CSVs through a pandas fast path (with automatic fallback to the original reader on unusual CSV structures) and runs normalisation/fingerprinting once per *unique* value instead of once per row. On the 500,000-row full-mode benchmark, wall-clock dropped from ~570s to ~15s on the same hardware (~38×). Artefacts are byte-identical and results field-identical to the scalar implementation — no semantic fork: the vectorised path reuses the same scalar normalisation functions. (Profiling attributed ~92% of the old runtime to per-row date-format guessing; the once-per-unique-value pass removes it.)
- **Daily test gate: 182 -> 187 tests, 10 gates unchanged** (Gate 8: 13 -> 18). The five new tests pin the equivalence: byte-identical artefact comparison, scalar/vector unquote property, hash-collision guard, reader equivalence + path selection across 19 hostile CSV structures, and fast-path liveness (the fallback reader cannot silently become the default). Standalone API gate unchanged at 26.

### Added
- (none — performance release: no new features, flags, or schema changes)

### Fixed
- (none — verify semantics, exit codes, and artefact formats are unchanged)

---

## [0.8.1] - 2026-07-16

### Fixed
- **Verify/reconcile no longer contradict the engine's own output**: the write-time CSV formula-injection guard prefixes `'` to danger-leading text (`=` `+` `-` `@`, tab); verify fingerprinting and reconcile identity/key canonicalisation now strip that guard symmetrically on both sides before comparing. Previously a counterparty like `+44 ...` made `--verify` report an integrity failure (exit 3) on perfectly processed data, and produced spurious identity failures / orphans in reconcile.
- **`--verify-full` no longer crashes on blank/unparseable amounts**: guarded numeric conversion at all comparison sites — a dropped-row misalignment reports as a mismatch instead of aborting with a generic error and no artefacts.
- **Rule attribution correct after dropped rows**: the drop-rate guard now resets the frame index, so `old_rule`/`new_rule` in `impact_changes.csv` and reconcile audit linkage no longer shift by one for every row after a dropped row (the reconcile side pre-existed since v0.7.8).
- **`audit.json` is run-reproducible**: the audit `changes` key order was set-iteration-dependent and could vary per process in the default (lite) audit mode; the field order is now canonical.
- **Lite-mode audit cap counts logged entries, not matched rows**: a wide-matching rule that changed few rows no longer trips the cap early and silently un-logs later rules' changes.
- **Named rules sources that fail to load are fatal**: a missing `--rules` file or unknown `--include-pack` now exits 2 with a FATAL message instead of warning and continuing with partial rules (previously exit 0 with output missing an entire rulepack).
- **Malformed/empty third-party CSVs fail structurally in reconcile**: ragged rows raise a row-named error instead of a raw AttributeError; zero-data-row files are rejected instead of reporting "0 rows compared, all match".
- **Wildcard `~` regex fallback anchors with `\Z`**: values with a trailing newline no longer match patterns the fast paths correctly reject.
- `list_rulepacks()` returns only `.fin` packs (a Python package file no longer leaks into the listing).

### Changed
- **API compatibility — `/process` verification-failure detail is now a structured object** (was a string): HTTP 422 `detail` carries `error`, `exit_code`, `message`, the full `verify_report`, and `stderr`. Consumers parsing `detail` as a string should branch on its type. Other 422 shapes on the endpoint are unchanged.
- **API compatibility — empty `FINLANG_API_KEY` is treated as unset (auth disabled)**; previously an empty value armed a gate that an empty `X-API-Key` header satisfied. Key comparison is now constant-time.
- Test-suite contract: the paranoia gate's unknown-pack check expects fatal exit 2 (the old warn/continue expectation asserted the bug this release fixes).
- **Daily test gate: 168 -> 182 tests, 10 gates unchanged** (Gate 4: 26, Gate 8: 13, Gate 10: 55). Standalone API gate: 24 -> 26.

### Added
- (none — hardening release: no new features, flags, or schema changes; categorisation output unchanged)

---

## [0.8.0] - 2026-06-29

### Added
- **`--reconcile-identity-fields <field[,field...]>` (SOL-103)** — identity guard for `--reconcile`. Verifies the named fields line up row-for-row between FinLang's output and the ML output *before* comparison. On misalignment the run stops with exit 1 and writes `reconcile_identity_failures.{csv,json}` naming the first divergent rows — catching silent row-shift before it produces misleading mismatch counts. Positional reconcile (v0.7.8 behaviour) is unchanged when the flag is omitted.
- **`--reconcile-key <field[,field...]>` (SOL-104)** — key-based reconciliation alignment. Matches rows by a canonicalised composite key (hash join, O(N+M)) instead of by position, so external systems can reorder, drop, or add rows. Rows present on only one side are reported as orphans: `reconcile_orphans_finlang.csv` (FinLang rows with no ML match) and `reconcile_orphans_ml.csv` (ML rows with no FinLang match); orphans set exit 3 (review-needed). Duplicate keys on either side stop the run with exit 1 (strict — an ambiguous key can't be reconciled). Mutually exclusive with `--reconcile-identity-fields`.
- **Rule-change impact analysis (SOL-105)** — `--impact-rules <candidate.fin>` runs the same input through the baseline rulepack (`--rules`) and a candidate rulepack and reports what the change does: rows re-categorised (behavioural change → exit 3), rules renamed with the same outcome (attribution-only → reported, never gates), and an indicative amount moved per category transition. `--impact-output-dir` writes `impact_report.json` (schema `impact/1`, including baseline + candidate rule-text SHA-256s) and `impact_changes.csv`; `--impact-html` adds a self-contained HTML report. Impact is an analysis run — it writes no categorised output.
- **New modules:** `src/finlang/tools/impact.py` (impact engine, decoupled from the FinLang engine) and `src/finlang/tools/impact_html.py` (HTML report generator, `html.escape()` on every user-provided string). `src/finlang/tools/reconcile_html.py` gained orphan sections.
- **HTTP API parity (SOL-041 wrapper extended):** `POST /reconcile` exposes `reconcile_identity_fields` + `reconcile_key` and surfaces `orphans_finlang_csv` / `orphans_ml_csv` in the response; new **`POST /impact`** endpoint (baseline `rules` vs candidate `impact_rules`, `impact_html`, `?format=html`) mirrors `/reconcile`. `test_api.py`: 17 → 24 standalone tests.
- **New documentation:** `docs/impact.md` (feature explainer); `docs/reconciliation.md` expanded for identity-guard, key alignment, and orphan artefacts; `docs/api.md` + `docs/api_reference.md` updated for the new params and `/impact`.

### Changed
- **Reconcile JSON report schema** gained `alignment_mode` (`positional` | `key:<fields>`) plus `orphans_finlang_count` / `orphans_ml_count` (additive — positional-mode reports are unchanged apart from the new `alignment_mode: positional` line). This schema change is the reason for the minor version bump (0.7.x → 0.8.0).
- **Engine `run_audit` gained an additive `audit_max` parameter** (used by impact's two-pass diff). The default code path is **output-identical** to v0.7.9 — existing categorisation, audit, verify, and reconcile output is unchanged.
- **Alignment API endpoints (`/reconcile`, `/impact`)** map engine exit 1 to HTTP 422 (an overloaded structural / client-data condition, mapped by its dominant meaning) with a structured discriminator body (`error` enum + `exit_code` + `message` + `stderr`); exit 3 → HTTP 200 (review-needed is the expected outcome, not an error).
- **Daily test gate:** 137 → 168 tests, 10 gates unchanged. Gate 10 now runs `test_reconcile.py` + `test_impact.py` (50 tests). Standalone API gate: 17 → 24.

### Fixed
- (none — additive feature release)

---

## [0.7.9] - 2026-05-18

### Added
- **`[api]` optional extras group** — `pip install finlang[api]` installs `fastapi`, `uvicorn`, `python-multipart`. Core install (`pip install finlang`) unchanged; users who don't install `[api]` are unaffected.
- **`finlang-api` console script** — runs the FastAPI app via uvicorn for local development and demo. Single-process by default; production deployments run behind a reverse proxy (nginx, Caddy) with TLS termination.
- **New module: `src/finlang/api/main.py`** — thin FastAPI wrapper over the published FinLang CLI entry points. Subprocess dispatch only; never imports engine internals.
- **Endpoints:** `GET /` (landing), `GET /health` (liveness + version), `POST /process` (categorise), `POST /discover` (find uncategorised counterparties), `POST /suggest` (generate draft `.fin` rules), `POST /reconcile` (ML reconciliation with optional HTML report).
- **`/reconcile` exit-code semantics:** exit code 3 (mismatches found) maps to HTTP 200 with mismatches in the response body. Mismatches are an expected review outcome of reconciliation, not an error. Only ops errors (exit 1 → 500) and validation errors (exit 2 → 422) map to error HTTP statuses on this endpoint.
- **`/reconcile?format=html` query param** — returns the HTML report directly with `Content-Type: text/html`, bypassing JSON wrapping. Convenient for human inspection (browsers, Swagger UI, curl piped to file); requires `reconcile_html=true`. Default `format=json` returns the full `ReconcileResponse` (existing behaviour, no breaking change). Closes the UX gap where viewing the HTML report from a JSON response required manual field extraction + backslash-escape cleanup.
- **Optional API-key authentication** — set `FINLANG_API_KEY` env var to enable `X-API-Key` header gating on all non-health endpoints. Auth is opt-in (disabled when env var unset). `/health` is always public.
- **Configurable limits** — `FINLANG_API_TIMEOUT` (default 300s subprocess timeout), `FINLANG_API_MAX_UPLOAD` (default 100 MiB upload cap), `FINLANG_API_HOST` / `FINLANG_API_PORT` / `FINLANG_API_LOG_LEVEL` for the `finlang-api` script.
- **API test suite: `test-suite/test_api.py`** — 17 tests covering health, root, `/process`, `/discover`, `/suggest`, `/reconcile` (perfect-match, mismatches, HTML emission, `format=html` direct-response, `format=html` validation), auth gating, and a CLI/API reconcile parity contract test. Standalone gate, **not** part of daily `quick_check.ps1` (137 tests / 10 gates unchanged); run via `python -m pytest test_api.py -v` from `test-suite/` with `pip install -e ../prod[api]` + `pip install httpx` in the test venv.
- **New documentation:** `docs/api.md` (user-facing workflow doc — when to use, request flow, worked example, configuration, exit-code mapping, limitations) and `docs/api_reference.md` (full endpoint reference with form-field tables, response schemas, curl recipes, deployment notes).
- **README + cli_reference.md** cross-linked to the new API docs.

### Changed
- Engine and CLI surfaces unchanged. SOL-041 is a curated wrapper — new CLI flags need explicit endpoint parameters, not auto-forwarded.

---

## [0.7.8] - 2026-05-15

### Added
- `--reconcile <ml_output.csv>` — independent ML validation layer. Compares FinLang's deterministic output against an external (typically ML) categorisation, producing a row-by-row mismatch report with rule attribution and audit reason. Requires `--audit` and `--audit-mode full`.
- `--reconcile-fields <field[,field...]>` — comma-separated fields to compare. Default: `category`.
- `--reconcile-output-dir <path>` — directory for reconciliation artifacts (`reconcile_report.json`, `reconcile_mismatches.csv`).
- `--reconcile-html` — additionally emit a self-contained HTML report (`reconcile_report.html`). Requires both `--reconcile` and `--reconcile-output-dir`. No JS, no external resources, opens offline.
- `memo` field surfaced on per-row mismatch dict (downstream presentation surfaces — HTML report, future audit viewer).
- New module: `src/finlang/tools/reconcile.py` — reconciliation engine, decoupled from the FinLang engine.
- New module: `src/finlang/tools/reconcile_html.py` — HTML report generator with `html.escape()` on every user-provided string.
- Exit code 3 on reconciliation mismatch (consistent with `--verify`).
- New documentation: `docs/reconciliation.md` (full feature explainer) and `docs/verify.md` (backfilled v0.7.7 explainer).

### Changed
- Daily test gate: 9 → 10 gates, 118 → 137 tests. New Gate 10 runs `test_reconcile.py` (19 tests).
- Post-engine validation phase refactored: `--verify` and `--reconcile` coexist via a `post_engine_failure` flag; both run independently and each reports its own artifacts. Exit code 3 set if either fails.

### Fixed
- (none — pure additive feature release)

---

## [0.7.7] - 2026-04-04

### Added
- `--verify` and `--verify-full` CLI flags — SHA-256 integrity verification with optional artifact output (`--verify-output-dir`)
- Exit code 3 for verification failure
- Stopword filter in fuzzy suggest mode (LTD, LLC, PLC, INC, GROUP, COMPANY, CO, SAS, GMBH, CORP)
- Intra-batch dedup in fuzzy suggest mode

### Fixed
- CR/DR no-space regex bug (`200DR` now correctly parsed as negative)
- Stale filename references in sync comments

## [0.7.6] - 2026-03-09

### Fixed
- Bundled rulepacks: reverted over-tightened `* FX *` patterns to `*FX*` in `05-financial.fin` and `06-compliance.flags.fin` — space-padding caused missed matches on FX memo variants
- Bundled rulepacks: reverted `ALDI*` to `*ALDI*` in `01-vendors-retail.fin` restoring 0.7.2 coverage parity

## [0.7.5] - 2026-03-08

### Fixed
- Bundled rulepacks — wildcard hardening across `02-transport.fin`, `01-vendors-retail.fin`, `05-financial.fin`, `06-compliance.flags.fin`. Unpadded short tokens replaced with space-padded equivalents to prevent false matches on counterparty names.

## [0.7.4.post1] - 2026-03-02

### Fixed
- discover.py: string "False" from CSV round-trip incorrectly filtered as excluded (silent data drop)
- suggest.py: Unicode emoji crashed on Windows cp1252 console encoding

## [0.7.4] - 2026-03-01

### Fixed
- **Critical:** Restored `exclude` functionality (broken since v0.6.4 launch — dead `continue` statement bypassed all exclude logic).
- **Critical:** Fixed cache staleness in rule chaining — rules matching on fields modified by earlier rules now correctly see updated values.
- **Engine:** Added defensive `.copy()` on post-state audit snapshots to prevent view-mutation issues.
- **Engine:** Audit diffs for `exclude` now serialize as JSON booleans (`true`/`false`), not strings (`"True"`/`"False"`).
- **CLI:** Added `exclude` to engine column selection and write-back loop so the column appears in output CSV.

### Added
- **Engine:** Intent-based exclude initialisation — column appears only when ruleset references exclude; absent otherwise (clean schema).
- **Engine:** Second-pass coercion — exclude column from a previous pass survives as proper booleans regardless of current ruleset.
- **Testing:** `test_rule_interactions.py` — 12 tests, 55 assertions covering cache invalidation, exclude semantics, exception pattern (blacklist/whitelist), audit modes, boolean serialisation, idempotency, and Option 2 contract (exclude does not freeze rows).
- **Testing:** Rule interaction tests integrated into `quick_check.ps1` daily gate (now 4 stages, 68 total assertions).

### Changed
- **Engine:** Renamed `finlang_engine_v0_6_4.py` → `finlang_engine.py` (imports updated across CLI, tests, and documentation).

## [0.7.3] - 2026-02-25

### Fixed
- Rule parser now strictly rejects whitespace in `flags +=` values to prevent silent token splitting. Use underscores or camelCase (e.g. `Large_Tx` or `LargeTx`).

## [0.7.2] - 2026-01-31
### Fixed
- **Critical:** Resolved a regex escaping incompatibility that could trigger crashes when the PyArrow backend was active (or installed). All internal patterns are now RE2-compatible across all backends.
- **Resilience:** Hardened `finlang-discover` against backend variability; improved graceful fallback behavior when optional dependencies are unavailable.

### Added
- **Transparency:** Added explicit engine reporting `(Engine: ...)` to `finlang-discover`, aligning runtime visibility with the main CLI.
- **Documentation:** Introduced `docs/runtime_contract.md`, establishing the authoritative runtime, backend, and IO behavior contract.

### Changed
- **Branding:** Refined CLI help text and version descriptors for a production-quality release.
- **Housekeeping:** Updated copyright headers to 2026 across the codebase.

## [0.7.1] - 2026-01-27
### Fixed
- **Engine:** Resolved a critical `RuntimeError` on Python 3.13+ and Pandas 3.0 where passing regex flags conflicted with pre-compiled patterns during fuzzy matching (`~`).

### Changed
- **Architecture:** Hardened the regex engine to use stateless string patterns with inline modifiers (`(?s)`), ensuring strict compatibility with modern Pandas versions.
- **CI:** Updated test matrix to officially support Python 3.13 and Python 3.14.

## [0.7.0] - 2025-12-30
### Added
- **Banking Pack v1.0:** First stable release of the Open Core rulepacks.
- **Rule Hardening:** Added split logic for M&S, Apple, BA, and Cash/ATM to ensure strict engine compatibility.
- **Engine:** Introduced strict validation for bundled rulepacks.

### Fixed
- **Rules:** Fixed "AND Trap" logic where multi-line matches were silently failing (Rules affected: 10/43).
- **CLI:** Eliminated silent write-back loss for status and memo fields.
- **Docs:** Clarified AND vs OR semantics in `08-examples.fin`.

## 📈 Internal/Engineering
**Status:** Added Tier 1 Contract Tests to enforce CLI/Engine schema parity.

## [v0.6.4.post4] — 2025-11-26 — Improvement
**Status:** Patch Release

### Added
- **Mapping:** Added "Started Date" and "Completed Date" to the default `bank.map.json` to support **Revolut** exports out-of-the-box.

## [v0.6.4.post3] — 2025-11-25 — Hotfix
**Status:** Critical Patch

### Fixed
- **CLI Integration:** Fixed a bug where `status` fields were not passed to the engine, and updates to `status` and `memo` were discarded before output. Both fields are now fully matchable and settable.

## [v0.6.4.post2] — 2025-11-14 — GA (Final Polish)
**Status:** Production-ready (Fully Validated)

### Fixed
- **CI/CD Hardening:** Fixed CLI exit code behavior to ensure pipeline reliability.
  - `--fail-threshold` violations now correctly exit with code `2` (Validation Error).
  - Output file write failures (e.g., read-only fs) now correctly exit with code `1` (Runtime Error).
- **Documentation:** Removed "Known Issues" section; all identified exit-code bugs are resolved.

## [v0.6.4] — 2025-11-09 — GA (Machine-Grade)


### 🚀 Highlights
- **GA Docs Suite (audited & approved):**
  - `cli_reference.md` (GA Rev 3.1) — complete CLI for `finlang`, `finlang-discover`, `finlang-suggest`, env vars, cross-platform examples.
  - `rule_language.md` (Rev 2) — stable DSL spec, stacked rules, determinism, best practices.
  - `flags.md` (Rev 2) — canonical inputs for all flags (incl. `--fail-threshold` as **fraction 0.0–1.0**).
  - `i18n_examples.md` (Rev 2) — regional recipes (FR/DE, UK, CH apostrophe, explicit `--dayfirst` for determinism).
  - `mapping_guide.md` (Rev 3.4) — **correct nested `amount` mapping** (`aliases` / `debit` / `credit`), case-insensitive matching, custom map **replaces** default, `exclude` = informational only in v0.6.4.
  - `growth_loop_best_practices.md` (Rev 2) — discover → **suggest** (`--emit-match exact`) → review/merge.
  - `workflows.md` (GA Rev 3.2) — Daily Run, Growth Loop, benchmarking, enterprise rollout; Windows/Linux/macOS parity.
  - `benchmarks.md` (GA Rev 3.1) — validated: **≈24k rows/s @ 5M×50**; audit overhead characterized (~38%).
  - `stateless_processing.md` (Rev 2), `amount_synthesis.md` (Rev 2), `release_notes_v0_6_4.md` (Rev 2), `install.md` (Rev 2), `faq.md`, `security.md`, `compliance_pack.md`.
  - Add CONTRIBUTING.md and CLA.md
### ✨ Engine / CLI
- Locale controls: `--decimal`, `--thousands`, `--dayfirst`; `--encoding utf-8-sig` (default) with `--encoding auto` available.
- Strictness: `--strict-parse`, `--fail-threshold` (**fraction**, e.g. `0.02`).
- Audit: `--audit`, `--audit-mode` (`none|lite|full`); CSV injection mitigations.
- Discovery & Suggestion workflow standardized:
  - `finlang-discover --candidates ... [--all/--all-candidates ...]`
  - `finlang-suggest --emit-match exact` recommended.

### 📈 Performance
- Linear scaling validated; ~24,003 rows/sec on 5M×50.
- Audit diff overhead characterized (~38%) with sustained throughput.

### 🗂 Mapping
- Default `bank.map.json` path documented; custom `--map` **replaces** default.
- `amount` mapping supports **single-column aliases** or **debit/credit synthesis**.
- `exclude` field: usable as a boolean marker in rules; **no automatic row dropping** in v0.6.4.

### 🧾 Legal & Governance
- **CLA v1.0** added (dual-licensing enablement; contributor retains copyright).
- `terms.md`, `privacy.md`, `compliance_pack.md` aligned under Scottish law.


## [0.6.4.post1] – 2025-11-03
**Status:** Production-ready (RC1 certified)

### Added
- Restored before/after **diff auditing** in both `lite` and `full` modes.
  - `lite`: logs one entry per **changed row** → `{index, rule, changes{old,new}}`.
  - `full`: adds rule context (`match[]`, `set[]`) plus per-row `changes`.
- Deep audit verification confirming deterministic, "machine-grade" operation.

### Improved
- **Internationalisation (I18n)**: locale-aware numeric parsing, CR/DR semantics,
  encoding/delimiter auto-detection, strict date handling.
- **Engine Hardening**: strict parsing (`--strict-parse`), fail-threshold guards,
  control-character stripping, and CSV formula-injection protection.
- **Performance**: validated 24k–39k rows/sec throughput with linear scaling.

### Fixed
- Regression in `run_audit()` (introduced during I18n refactor) that omitted
  before/after diffs.

  ### Known Issues
- `--fail-threshold`: Logs a **FATAL** error when the drop-rate is exceeded,  
  but returns exit code `0` in v0.6.4.  
  Planned fix: v0.7 will exit with code `1` when threshold is breached.

---

## [0.6.3] – 2025-09-30
### Added
- New `--emit-match exact` mode in `finlang-suggest` for 1:1 rule generation.
- De-duplication now checks both fuzzy (`~`) and exact (`==`) patterns.

---

## [0.5.2] – 2025-06-15
### Initial public release
- Core deterministic engine.
- `finlang`, `finlang-discover`, and `finlang-suggest` CLIs introduced.
- Basic auditing and rule application framework.
