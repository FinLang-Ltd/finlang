# 🖥 The FinLang Workbench
> **Applies to:** FinLang v0.9.0+ (`finlang-ui`)
> **Status:** Production
> **Last verified:** v0.9.3

The Workbench is FinLang's local browser interface: run `finlang-ui` and a page opens against a server on **your own machine**. Pick a CSV, pick rules, switch on the checks you want, and run — every match comes back with the rule that decided it, verification and reconciliation arrive as reports you can hand to a human, and a rule builder reads your rules back in plain English, checked by the same engine that runs them.

It is a fourth surface over the **same engine** as the CLI, the Python call, and the HTTP API — not a second implementation. Every run shows the equivalent `finlang` command line, so anything you click today you can script tomorrow.

---

## 🎯 Quick Navigation

**I want to…**
- [Get it running](#-setup) → one command
- [Do a first run](#-categorise-a-file) → files, checks, results
- [Choose how rows are paired](#choose-how-rows-are-paired) → category comparison, row order, duplicate transactions
- [Build and check rules](#-rules) → plain-English read-back
- [Find gaps or test a change](#-the-other-screens) → growth loop and impact
- [Understand the local-only design](#-local-by-design) → what leaves your machine (nothing)
- [Fix a problem](#-troubleshooting) → port, browser, PATH

---

## 📦 Setup

**Prerequisites:** Python 3.10+ and a modern browser. Nothing else — the Workbench's server ships in the base package.

```
pip install -U finlang
finlang-ui
```

Your default browser opens at `http://127.0.0.1:8484/ui/`. If a tab doesn't appear, open that address yourself — the server prints it on start.

- **Different port:** set `FINLANG_UI_PORT` before launching (e.g. `8485`) if 8484 is taken.
- **Stopping:** `Ctrl+C` in the terminal that ran `finlang-ui`. Nothing keeps running afterwards; the Workbench holds no state outside your browser.
- **Upgrading from an older install:** `pip install -U finlang` is sufficient. (Before v0.9.0 the server packages lived in the optional `[api]` extra; they are base dependencies now, and `pip install "finlang[api]"` remains valid as a no-op.)

---

## ▶ Categorise a file

*(Called the Run screen before the October 2026 redesign.)* One page, three numbered steps:

1. **Your file** — drop a CSV on the drop zone or choose it. Any columns, any order; it needs date, amount and counterparty to be findable (memo optional). Choose the input date order here. Month-first reads `05/01/2026` as 1 May. Day-first reads it as 5 January. Both settings read `2026-01-05` as 5 January, wherever it appears in the file. Open *Number format, encoding and column mapping* for the other import settings. Select *Read a spreadsheet-safe FinLang export* when uploading an earlier protected FinLang export. Categorise writes reversible text escaping so a later import can distinguish a literal leading apostrophe from spreadsheet protection. The results banner shows how many transactions were dropped for extra CSV columns or an invalid date or amount and any warning about a missing memo mapping.
2. **Rules** — a `.fin` file from your computer, a bundled starter pack, or your draft from the Rules screen. For the draft, the screen names its rules before you run, and Run waits until it has named them successfully: if the check fails or gets no answer within 30 seconds, it says why and offers Retry preview; if the engine refuses the draft, it gives the engine's reason and a link to the Rules screen. If the draft is changed in another tab, it is checked again once the editing pauses. A run sends exactly the draft it names.
3. **Checks** — the audit trail (`full` by default — it is what puts the deciding rule on every row), **Verify** (fast fingerprint or full field-by-field, with an HTML report), and **Compare with another system** — reconcile against another system's categories, showing the rule behind FinLang's answer when the audit trail records the deciding rule. Each check is a switch; its options open when it is on. Compare's **How rows are paired** choice is explained [below](#choose-how-rows-are-paired).

**Results** land in tabs:

| Tab | What it holds |
|---|---|
| rows | Every categorised row with the rule that decided it. Click a row (or press Enter on it) to open **Why this category**: every rule that matched, in the order it ran, what each one changed, and which earlier result a later rule replaced — with a *Copy explanation* button. With the light audit trail the list holds only rules that changed something, and where a later rule's value starts with the earlier one the trail can't show whether it replaced or added to it; the drawer says so. Filters narrow to rows the other system disagrees with, flagged rows, or rows more than one rule matched; *Every column* shows the full output |
| key results | Category totals from the run you just did, drawn as charts |
| verify report / reconcile / reconcile report | The same HTML reports the CLI can produce, inline, plus the reconcile summary |
| downloads | The output CSV, audit JSON, and report files |
| run log | **The exact `finlang` command line for this run** — copy it into a script or CI job and you can get the same answer without the Workbench |

The rows tab formats amounts directly from the CSV text. The banner counts all flagged rows. It credits flags to a rule only when the audit records a flag change on every flagged row.

A verify or reconcile *finding* is reported in the banner as the product working, not as an error — the run still completes and the reports say exactly what was found. When you compared with another system, the rows table gains an **Other system** column showing their category wherever it differs, and the banner counts rows with no match in their file and rows only their file has (the reconcile tab lists both). If every date in their file could be read either way, the banner says which convention the engine assumed and where to set it. If the comparison stops — for example the identity check finds the rows in a different order — your categorised rows are still shown, with the reason.

---

## Choose how rows are paired

**All three options compare categories. They differ in how they pair transactions before that comparison.**

| Option | How rows are paired | Check before comparing categories | Row counts |
|---|---|---|---|
| **Row by row** (default) | Row 1 with row 1, row 2 with row 2 | None: the same transactions in the same order are assumed. Dates, amounts and counterparties are not checked. | Must be equal |
| **Row by row, checking each pair is the same transaction** | Still row 1 with row 1, row 2 with row 2 | Your chosen columns must match at every position, or the comparison stops. Rows are not rearranged. | Must be equal |
| **Match on key columns** | Finds the matching values in your chosen columns anywhere in the other file | The chosen values must identify a unique row within each file. Transactions present in only one file are listed separately. | Can differ |

**Example with `date,amount,counterparty`:** FinLang row 1 is Tesco, £50, Groceries; the other system's row 1 is M&S, £85, Groceries. Basic row-by-row comparison can report category agreement. Checking each pair stops because amount and counterparty differ. Key matching searches for the corresponding Tesco transaction elsewhere in the other file.

- **Required columns:** the other system's CSV needs `category` in every option. Checking each pair and key matching also need every chosen column in both files.
- **Configurable columns:** the Workbench starts with `date,amount,counterparty` when you select either of those two options. You can change the list. These columns identify or check a pair; `category` is what gets compared afterwards.
- **Column order:** never matters. Headers are matched by name, ignoring case. In the columns used to pair or check rows, amounts compare as numbers, dates as dates, and text ignoring case and surrounding whitespace. Categories are case-sensitive after trimming surrounding whitespace: `Groceries` and `groceries` count as a disagreement.

**Two Tesco transactions for the same amount on the same day?** With `date,amount,counterparty` as the key, either file containing both transactions stops the entire comparison with a duplicate-key error, even if both files contain both transactions. Add a distinguishing column, such as a shared transaction ID or `memo` if the memos differ and match across files. A key must be unique within each file, and a blank key value stops the comparison too. If no shared column distinguishes the transactions, key matching cannot pair them uniquely.

For CLI equivalents, date-format handling and more examples, see [Reconciliation: choose how rows are paired](reconciliation.md#choose-how-rows-are-paired).

---

## ✏ Rules

Build a rule step by step on the left — name, match conditions, actions — and **Insert & check** appends it to the editor and runs the whole file through the engine. Or paste/type straight into the editor and hit **Check syntax**.

**What the engine understood** describes the conditions and actions returned by `/rules/validate`. For example, `TESCO*EXTRA` matches a counterparty that begins with `TESCO` and ends with `EXTRA`. In `*BP *`, the space after `BP` counts, so the pattern can match `BP London` and skip `BPM`. FinLang trims spaces from both ends of incoming counterparty, memo and category values. A leading space in `" TESCO*"` therefore prevents a match on an incoming counterparty. Use `amount == 12` for numeric equality. With `amount ~ "12"`, the engine compares the amount as text after reading it as a number. If the parsed amount is written as `12.0`, it misses that text pattern and still matches `amount == 12`.

Drafts autosave in your browser. After loading another rulebook, the next Save asks for its destination on browsers with a file picker. A save already in progress uses the rules that were on screen when it started. Rules run in file order, and when several rules set the category the last of them decides it (a rule that only adds flags doesn't) — put specific rules after general ones. With the audit trail off, or past its entry limit on a large file (`FINLANG_AUDIT_MAX`, 5,000 by default), the Workbench can't show which rule decided a category, and says so.

---

## 🔁 The other screens

- **Find gaps** (the growth loop) — takes a run's output, or any file plus rules, and lists the counterparties no rule claimed, grouped by name, then drafts candidate rules for the ones you tick. Nothing enters your ruleset without you accepting it. Find gaps shows how many input rows were dropped during categorisation or discovery. A link from Categorise identifies the run it belongs to. If another tab has replaced the stored result, select the downloaded CSV for the intended run. Names it cannot group (blank names, or names with no Latin letters or digits) are left out, so an empty list is not proof that every row has a category.
- **Test a change** runs your current and proposed rules on the same transactions. It shows changes to category, flags, status, memo and the exclusion marker, plus the value moving between categories. The summary counts how many rows keep the same outcome and says how many of those rows have a different credited rule. The changes tab shows the old and new values. Chart labels show the exact row count. For example, one change in 201 rows is shown as `1 · <1%`, and the other 200 as `200 · >99%`.

---

## 🔒 Local by design

- The page talks to a server bound to `127.0.0.1` — **pinned, with no override**. Your files are read by the engine on your machine and the results come back to your browser; nothing leaves.
- No CDN, no telemetry, no external fonts or scripts — everything the Workbench pages use ships inside the wheel. (The HTTP API's interactive docs at `/docs`, linked from the home page, are FastAPI's own and load Swagger UI from a CDN.)
- Your browser keeps, in this site's local storage between visits: your rules draft and its file name, and your last categorised output (up to about 2 MB) with the names of the file and rules it came from and when, so Find gaps can pick it up. A new run replaces the output. Clearing the site's data in your browser removes all of it.
- If you genuinely want the HTTP surface on a network, that is a separate, explicit decision: use [`finlang-api`](api.md), which exists for exactly that and makes the exposure yours to own.

---

## 🛠 Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Browser opens on a connection error | The port is taken — set `FINLANG_UI_PORT` to a free port and relaunch. The terminal shows uvicorn's own error. |
| No browser tab appears | Some environments block auto-open. The URL is printed on start — open it manually. |
| A page looks half-styled after upgrading | Your browser kept files from the older version. Press `Ctrl+F5` once; from this version on, the Workbench tells the browser to check for changes every time. |
| `finlang-ui: command not found` | The environment where FinLang is installed isn't active, or its scripts directory isn't on PATH. Activate the venv you installed into. |
| `finlang-ui` reports the web server is missing | Pre-v0.9.0 environment. `pip install -U finlang`. |
| A run fails with dropped rows or missing columns | A locale/mapping problem, not a Workbench one — the banner opens the locale block for you; see [mapping_guide.md](mapping_guide.md). |

---

## See also

- [install.md](install.md) — installation
- [cli_reference.md](cli_reference.md) — the CLI the Workbench mirrors (and shows you, per run)
- [api.md](api.md) — the HTTP surface the Workbench is served by
- [rule_language.md](rule_language.md) — the `.fin` language the Rules screen builds
