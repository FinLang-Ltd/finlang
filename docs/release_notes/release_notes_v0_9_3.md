# FinLang 0.9.3 release notes

## Upgrading rule files

FinLang checks the whole rule file before processing transactions. A rejected rule returns exit code 2 and an error with its location.

| If your 0.9.2 rule used this | What to write in 0.9.3 |
| --- | --- |
| `set:` before `match:` | Move the condition block first. Every rule must have `match:` followed by `set:`. |
| An unquoted pattern containing an apostrophe, such as `*MCDONALD'S*` | Put double quotes around the whole pattern, for example `counterparty ~ "*MCDONALD'S*"`. The apostrophe stays part of the merchant name. |
| Plain text between rules | Start the comment with `#` or `//`. |
| A condition with no action | Add a `set:` block with an action, or remove the unfinished rule. |
| `exclude = yes` | Choose `exclude = true` or `exclude = false`. In 0.9.2, `yes` silently evaluated to false. |

Braces inside quoted patterns and single-line rules can now match. [Rule language guide](../rule_language.md)

## Dates, amounts and missing rows

- Month-first remains the default. For a UK bank file, select **Day first** in the Workbench, pass `--dayfirst` on the CLI, or set `dayfirst=true` in the API. For example, `05/01/2026` means 1 May by default and 5 January with day-first. ISO dates keep their meaning under either setting. Reordering the input cannot change a payment’s date.
- The CLI, API and Workbench report rejected rows, including malformed CSV records. An unreadable debit or credit, a non-finite amount, or an amount that cannot be represented safely can cause a row to be rejected. A genuinely blank debit or credit leg still contributes zero.
- Bank text and extra columns retain their spelling, including `000123`, `1.10` and a payee literally named `NA`. Custom maps preserve the memo used by memo rules.

## Verify, Compare and Test a change

- Verify uses the importer’s header mapping, including `posted_date` and custom aliases. It checks debit and credit against the original text. Import and Verify share the date parser, so a date interpretation error common to both requires an independent check.
- Compare identifies the rule responsible for each differing field. A trailing flag rule can no longer take credit for a category. When the audit limit prevents reliable attribution, the report says so. A blank key stops a keyed comparison.
- Test a change includes memo and exclusion changes, shows which rules caused the differences, and counts excluded rows when reporting how many outcomes stayed the same.
- FinLang rejects a destination that would overwrite the input. Report tools clear their own previous results before the next run, so a failed run cannot leave a previous pass looking current. A `.finlang-reports.lock` file coordinates access to a report directory.

## API and Workbench

The API adds `output_safe_text`, `rows_dropped`, `rows_malformed` and `input_warnings` in the relevant responses. On Windows, `output_csv` preserves CRLF line endings. Workbench CSV downloads use reversible text escaping, including for a payee whose first character is an apostrophe. CLI exports keep their earlier default. Choose `--output-text-format reversible` to produce this format and `--input-safe-text` when re-importing it. [API reference](../api_reference.md)

## Rule packs

The bundled compliance pack can now flag payments over 1,000,000 under its large-transaction rule. The sanity pack’s refund memo rule is named `Sanity: Memo Mentions REFUND`.

If you use the separately purchased **Banking Pack v1.0**, download the corrected 101-rule pack before upgrading. The older 92-rule ZIP contains a stray closing brace and fails validation in 0.9.3.
