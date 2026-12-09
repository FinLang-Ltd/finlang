# verify.py
# FinLang — Post-Engine Integrity Verification (v0.7.7)
# Copyright (C) 2026 FinLang Ltd
#
# This file is part of FinLang, licensed under the GNU Affero General Public
# License v3.0 or later. See <https://www.gnu.org/licenses/agpl-3.0.html>.
#
# Commercial licensing: contact@finlang.co.uk

"""
Post-engine integrity verification for FinLang.

Computes SHA-256 fingerprints on immutable fields (date, amount, counterparty)
and compares them by row position alongside the source and output row counts.

Two modes:
  - fast: fingerprint comparison only
  - full: fingerprint + field-by-field comparison

Reads finished input/output CSVs. Header mapping and date conventions match the importer.
Bank amounts are parsed independently from the original text.
"""

import codecs
import csv
import hashlib
import io
import json
import math
import os
import re
import time
import warnings
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from typing import NamedTuple, List, Optional

import pandas as pd

from finlang.mapping.bank import load_header_map, normalize_header_map, source_headers
from finlang.utils.safe_text import encode_safe_text, decode_safe_text
from finlang.utils.report_artifacts import managed_reports
from finlang.utils.dates import parse_input_date, parse_input_dates


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

# Single source of truth for what verification does and does not cover.
# The HTML report renders these verbatim so it cannot drift from the code
# (SOL-111 §8: a report that disagrees with the engine is worse than none).
IMMUTABLE_FIELDS = ("date", "amount", "counterparty")
CATEGORISATION_FIELDS = ("category", "flags", "memo")

# How many fingerprint pairs the HTML report shows inline. The full set is
# always in verify_proof.csv; this is a readable sample, not a data dump.
PROOF_SAMPLE_SIZE = 10
VERIFY_ARTIFACTS = ("verify_report.json", "verify_proof.csv", "verify_mismatches.csv", "verify_report.html")


class VerifyResult(NamedTuple):
    success: bool
    rows_checked: int
    mismatches: int
    mismatch_rows: List[dict]  # List of {row, reason, ...} dicts
    mode: str
    duration_seconds: float
    input_file: str
    output_file: str
    # --- SOL-111 additions (additive; defaults immutable) ---------------
    # First N rows of the fingerprint proof, for the HTML report's evidence
    # sample. Held here rather than re-read from verify_proof.csv so the
    # report never depends on another artefact existing.
    proof_sample: tuple = ()
    # Locale parameters the run actually used, so the report can state them
    # in plain English instead of assuming defaults.
    run_params: Optional[dict] = None
    rows_in: Optional[int] = None
    rows_out: Optional[int] = None


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

# Currency symbols and NBSP regex — mirrors _CURRENCY_NBSP_RE in run_finlang.py
_CURRENCY_NBSP_RE = re.compile("[£€$¥₹\u00A0\u202F]")

# CR/DR detection — mirrors run_finlang.py (v0.7.6 no-\b fix)
_CR_RE = re.compile(r"(?:CR|CRED|CREDIT)\.?\s*$", re.IGNORECASE)
_DR_RE = re.compile(r"(?:DR|DEB|DEBIT)\.?\s*$", re.IGNORECASE)

# CR/DR stripping — mirrors run_finlang.py
_CR_STRIP_RE = re.compile(r"(?i)\s*(?:CR|CRED|CREDIT)\.?\s*$")
_DR_STRIP_RE = re.compile(r"(?i)\s*(?:DR|DEB|DEBIT)\.?\s*$")


def _parse_bank_number(amount: str, decimal: str, thousands: Optional[str]) -> Optional[Decimal]:
    """Read the original bank text independently of the importer's numeric conversion."""
    s = amount.strip()

    # Unicode minus → ASCII minus
    s = s.replace("\u2212", "-")

    # Trailing minus: 123.45- → -123.45
    if s.endswith("-"):
        s = "-" + s[:-1]

    # Detect CR/DR before stripping
    s_upper = s.upper()
    is_cr = bool(_CR_RE.search(s_upper))
    is_dr = bool(_DR_RE.search(s_upper))

    # Strip CR/DR tokens
    s = _CR_STRIP_RE.sub("", s)
    s = _DR_STRIP_RE.sub("", s)

    # Accounting parens: (123.45) → -123.45
    s = s.strip()
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1].strip()

    # Thousands removal
    if thousands:
        s = s.replace(thousands, "")

    # Currency symbol and NBSP stripping
    s = _CURRENCY_NBSP_RE.sub("", s)

    # Decimal swap
    if decimal and decimal != ".":
        s = s.replace(decimal, ".")

    # Decimal accepts Unicode digits and underscores that bank import rejects.
    if not s.isascii() or "_" in s:
        return None
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None
    if not val.is_finite() or not math.isfinite(float(val)):
        return None
    if val.is_zero():
        return Decimal(0)
    if float(val) == 0:
        return None  # nonzero bank digits outside the importer's numeric range
    if is_dr:
        return val.copy_abs().copy_negate()
    return val.copy_abs() if is_cr else val


def _normalize_amount_string(amount: str, decimal: str = ".", thousands: Optional[str] = None) -> str:
    val = _parse_bank_number(amount, decimal, thousands)
    return amount.strip() if val is None else _amount_2dp(str(val))


def _verify_bank_legs(frame, decimal, thousands):
    """A missing leg contributes zero. A nonempty unreadable leg invalidates the payment."""
    def magnitude(name):
        if name not in frame:
            return pd.Series(Decimal(0), index=frame.index)
        return _map_uniques(frame[name], lambda s: _parse_bank_number(s, decimal, thousands) if s else Decimal(0))

    credit, debit = magnitude("credit"), magnitude("debit")
    valid = credit.notna() & debit.notna()
    text = pd.Series("", index=frame.index, dtype=object)
    # Preserve every supplied decimal place, including when unlike exponents
    # require more than Decimal's default precision for exact subtraction.
    pairs = list(zip(credit[valid], debit[valid]))
    unique_nets = {}
    for cr, dr in set(pairs):
        with localcontext() as context:
            context.prec = max(28, max(cr.adjusted(), dr.adjusted()) -
                               min(cr.as_tuple().exponent, dr.as_tuple().exponent) + 2)
            unique_nets[cr, dr] = _amount_2dp(str(cr.copy_abs() - dr.copy_abs()))
    text.loc[valid] = [unique_nets[pair] for pair in pairs]
    if not valid.all():
        bad = frame.loc[~valid]
        text.loc[~valid] = "debit=[" + bad.get("debit", "") + "], credit=[" + bad.get("credit", "") + "]"
    return text, ~valid


# Mirrors run_finlang._csv_safe_text's danger set. That write-time guard
# prefixes ' to any text cell whose lstripped value starts with one of these,
# so engine-written CSVs can legitimately differ from raw source values.
_SAFE_TEXT_DANGER = ("=", "+", "-", "@", "\t")


def _strip_injection_quote(value: str) -> str:
    """Undo the engine's formula-injection quote for comparison purposes.

    Decode the historic single-quote spelling for a danger-leading text value.
    Verification first checks the actual source and output text before using
    this spelling to reproduce a legacy proof.
    """
    if value.startswith("'") and value[1:].lstrip(" ").startswith(_SAFE_TEXT_DANGER):
        return value[1:]
    return value


def _strip_injection_quote_series(s: "pd.Series") -> "pd.Series":
    """Vectorised twin of _strip_injection_quote (SOL-110).

    Must stay value-for-value identical to the scalar function — the
    equivalence property test in test_verify.py holds the two in lockstep.
    """
    rest = s.str.slice(1)
    mask = s.str.startswith("'") & rest.str.lstrip(" ").str.startswith(_SAFE_TEXT_DANGER)
    return s.where(~mask, rest)


def _map_uniques(series: "pd.Series", fn) -> "pd.Series":
    """Apply a scalar normaliser once per unique value, then broadcast (SOL-110).

    Reuses the scalar function while avoiding repeated work on values that recur
    throughout a ledger, such as amounts and fingerprint inputs.
    """
    return series.map({u: fn(u) for u in series.unique()})


def _amount_2dp(value: str) -> str:
    """Keep the historical cents spelling and every additional significant place."""
    raw = str(value).strip()
    if not raw.isascii() or "_" in raw:
        return raw
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return raw
    if not number.is_finite():
        return raw
    if not number:
        return "0.00"
    # Avoid expanding extreme exponents from malformed files into enormous strings.
    if not -1000 <= number.adjusted() <= 1000:
        return str(number)
    whole, _, fraction = format(number, "f").partition(".")
    return whole + "." + fraction.rstrip("0").ljust(2, "0")



def _normalize_date_string(date: str, dayfirst: bool = False,
                           date_format: Optional[str] = None) -> str:
    """Normalize a single date for a day-level reconciliation identity."""
    s = date.strip()
    if not s:
        return s
    dt = parse_input_date(s, dayfirst=dayfirst, date_format=date_format)
    return s if pd.isna(dt) else dt.strftime("%Y-%m-%d")


def _normalize_field(field: str, value: str, decimal: str = ".",
                     thousands: Optional[str] = None, dayfirst: bool = False,
                     date_format: Optional[str] = None) -> str:
    """Normalize a field value for comparison, applying type-appropriate logic."""
    if field == "amount":
        return _normalize_amount_string(value, decimal, thousands)
    elif field == "date":
        return _normalize_date_string(value, dayfirst, date_format)
    return value


def _sha16(composite: str) -> str:
    """SHA-256 of a composite fingerprint key, first 16 hex chars.

    Module-level so tests can monkeypatch it to force collisions and prove
    the full-mode field comparison catches what the hash then cannot.
    """
    return hashlib.sha256(composite.encode("utf-8")).hexdigest()[:16]


def _fingerprint(date: str, amount: str, counterparty: str) -> str:
    """SHA-256 fingerprint of immutable fields (first 16 hex chars).

    Expects pre-normalised values (standard locale, ISO date).
    Amount text preserves significant precision while tolerating trailing zeros.
    """
    normalized_amount = _amount_2dp(amount)
    composite = f"{date}|{normalized_amount}|{counterparty}"
    return _sha16(composite)


_FIELD_COLUMNS = ("csv_row", "date", "amount", "counterparty", "memo", "category", "flags")


def _field_sources(headers, header_map, validate=False):
    # Input uses the importer's mapping. Output must carry canonical field names.
    if header_map is None:
        sources = {name.lower(): name for name in headers}
    else:
        sources = source_headers(headers, header_map)
    fields = {name: sources.get(name) for name in _FIELD_COLUMNS[1:]}
    if header_map is not None and "amount" not in sources:
        fields.update((leg, sources[leg]) for leg in ("debit", "credit") if leg in sources)
    if validate:
        missing = [field for field in IMMUTABLE_FIELDS if not fields.get(field)]
        if "debit" in fields or "credit" in fields:
            missing.remove("amount")
        if missing:
            raise ValueError("Verification requires column(s): " + ", ".join(missing))
        if header_map is None and len({h.lower() for h in headers}) != len(headers):
            raise ValueError("Verification output has duplicate column names")
    return fields


def _read_immutable_fields(path: str, header_map=None, encoding="utf-8-sig", *, validate=False) -> List[dict]:
    """Read date, amount, counterparty (+ memo, category, flags for context) from a CSV."""
    rows = []
    with open(path, "r", newline="", encoding=encoding) as f:
        # Auto-detect delimiter (handles semicolons, tabs, pipes, etc.)
        sample = f.read(8192)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = "excel"  # Fall back to comma-delimited
        reader = csv.DictReader(f, dialect=dialect)
        headers = reader.fieldnames or []
        if header_map is not None and len(set(headers)) != len(headers):
            # DictReader would otherwise discard the first payment column on a
            # repeated header. Ask the importer's pandas reader for the exact
            # positional labels, including suffixes already present in the file.
            header_record = io.StringIO()
            csv.writer(header_record).writerow(headers)
            header_record.seek(0)
            headers = pd.read_csv(header_record, nrows=0).columns.tolist()
            reader.fieldnames = headers
        sources = _field_sources(headers, header_map, validate)
        for i, row in enumerate(reader):
            # DictReader pads short rows with None. Preserve original values
            # for the independent comparison, including any debit/credit legs.
            item = {name: (row.get(col) or "").strip() if col is not None else ""
                    for name, col in sources.items()}
            rows.append({"csv_row": i + 2, **item})
    return rows


def _rows_to_df(rows: List[dict]) -> "pd.DataFrame":
    """Convert scalar-reader row dicts to the DataFrame shape used by verify."""
    columns = list(_FIELD_COLUMNS)
    if rows:
        columns.extend(leg for leg in ("debit", "credit") if leg in rows[0])
    return pd.DataFrame(rows, columns=columns)


def _read_immutable_fields_df(path: str, header_map=None, encoding="utf-8-sig", *, validate=False) -> Optional["pd.DataFrame"]:
    """Vectorised twin of _read_immutable_fields (SOL-110).

    Returns None on any structure the scalar reader tolerates but pandas
    parses differently (exactly-duplicated header names, empty file, or any
    unexpected parse failure) — the caller falls back to the scalar reader,
    which stays authoritative for CSV semantics. Ragged long rows stay on
    the fast path: pandas truncates surplus fields to the header width,
    which matches DictReader ignoring extras under its None key.
    """
    try:
        with open(path, "r", newline="", encoding=encoding) as f:
            sample = f.read(8192)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except csv.Error:
                dialect = None  # csv "excel" defaults, as in the scalar reader
            header = next(csv.reader(f, dialect=dialect or "excel"), None)
            # pandas' C CSV reader discards text after a NUL, including digits.
            # Scan decoded text in chunks so UTF-16 encoding bytes are not mistaken for NULs.
            if "\x00" in sample or any("\x00" in chunk for chunk in iter(lambda: f.read(1024 * 1024), "")):
                return None
        if header and len(set(header)) != len(header):
            return None  # DictReader is last-wins on exact duplicates; pandas mangles
        # index_col=False stops pandas promoting columns to an index on ragged
        # long rows; surplus fields are instead truncated to the header width,
        # matching DictReader's behaviour of ignoring extras (None key).
        kwargs = dict(dtype=str, keep_default_na=False, encoding=encoding,
                      engine="c", index_col=False)
        if dialect is not None:
            kwargs.update(sep=dialect.delimiter, quotechar=dialect.quotechar,
                          doublequote=dialect.doublequote,
                          skipinitialspace=dialect.skipinitialspace)
        with warnings.catch_warnings():
            # Ragged long rows truncate to the header width (as DictReader
            # ignores extras) — silence the ParserWarning so console output
            # stays identical to the scalar reader's.
            warnings.simplefilter("ignore")
            raw = pd.read_csv(path, **kwargs)
        raw = raw.fillna("")  # ragged short rows pad with NaN, DictReader pads with ""
        sources = _field_sources(raw.columns, header_map, validate)
        n = len(raw)
        df = pd.DataFrame(index=pd.RangeIndex(n))
        df["csv_row"] = range(2, n + 2)  # 1-indexed, header = row 1
        for name, col in sources.items():
            if col is None:
                df[name] = [""] * n
            else:
                s = raw[col].astype(str).str.strip()
                df[name] = s
        return df
    except Exception:
        return None


@managed_reports(VERIFY_ARTIFACTS, ("input_path", "output_path"), independent_pair=True)
def run_verification(
    input_path: str,
    output_path: str,
    mode: str = "fast",
    output_dir: Optional[str] = None,
    headless: bool = False,
    decimal: str = ".",
    thousands: Optional[str] = None,
    dayfirst: bool = False,
    date_format: Optional[str] = None,
    *,
    header_map: Optional[dict] = None,
    input_encoding: str = "utf-8-sig",
    output_encoding: str = "utf-8-sig",
    input_safe_text: bool = False,
    output_text_format: Optional[str] = None,
) -> VerifyResult:
    """Run integrity verification on input vs output CSVs.

    Args:
        input_path: Path to original input CSV.
        output_path: Path to engine output CSV.
        mode: "fast" (fingerprint only) or "full" (fingerprint + field comparison).
        output_dir: If set, write verification artifacts here.
        headless: If True, suppress console output.
        decimal: Decimal separator used by the engine (for amount normalisation).
        thousands: Thousands separator used by the engine (for amount normalisation).
        dayfirst: Parse ambiguous dates as DD/MM (matches engine --dayfirst flag).
        date_format: Explicit strftime format for date parsing (matches engine --date-format).
        header_map: Bank input mapping. None selects the bundled map; a custom map replaces it.
        input_encoding: Encoding used to read the original bank export.
        output_encoding: Encoding used to write the engine output.

    Returns:
        VerifyResult namedtuple.
    """
    t0 = time.perf_counter()

    if output_text_format not in (None, "legacy", "reversible", "raw"):
        raise ValueError(f"Unsupported output text format: {output_text_format}")
    if mode not in ("fast", "full"):
        raise ValueError(f"Unsupported verification mode: {mode}")
    mapping = load_header_map() if header_map is None else normalize_header_map(header_map)
    # UTF-8 exports can include a BOM, including when labelled simply "utf-8".
    if codecs.lookup(input_encoding).name == "utf-8":
        input_encoding = "utf-8-sig"
    if codecs.lookup(output_encoding).name == "utf-8":
        output_encoding = "utf-8-sig"

    df_in = _read_immutable_fields_df(input_path, mapping, input_encoding, validate=True)
    if df_in is None:
        df_in = _rows_to_df(_read_immutable_fields(input_path, mapping, input_encoding, validate=True))
    df_out = _read_immutable_fields_df(output_path, encoding=output_encoding, validate=True)
    if df_out is None:
        df_out = _rows_to_df(_read_immutable_fields(output_path, encoding=output_encoding, validate=True))

    n_in, n_out = len(df_in), len(df_out)
    row_count = min(n_in, n_out)
    mismatches: List[dict] = []

    if row_count:
        # Normalize the source with the same date policy as the engine. pandas
        # renders this datetime Series in the same ISO form as the CSV writer,
        # retaining time and fractional seconds when present in the column.
        source_dates = df_in["date"].iloc[:row_count]
        parsed = parse_input_dates(source_dates, dayfirst=dayfirst, date_format=date_format)
        d_in = parsed.astype(str).where(parsed.notna(), source_dates)
        invalid_leg = pd.Series(False, index=source_dates.index)
        invalid_amount = invalid_leg.copy()
        if "debit" in df_in or "credit" in df_in:
            a_in, invalid_leg = _verify_bank_legs(df_in.iloc[:row_count], decimal, thousands)
        else:
            raw_amount = df_in["amount"].iloc[:row_count]
            source_numbers = _map_uniques(raw_amount, lambda v: _parse_bank_number(v, decimal, thousands))
            invalid_amount = source_numbers.isna()
            a_in = _map_uniques(source_numbers, lambda v: _amount_2dp(str(v))).where(~invalid_amount, raw_amount)
        c_in = df_in["counterparty"].iloc[:row_count]
        if input_safe_text:
            c_in = decode_safe_text(c_in)
        # This is the importer's explicit text normalization, only on the bank side.
        c_in = c_in.str.replace("[\x00-\x1f\x7f-\x9f\u200b-\u200d\u2028\u2029\ufeff]", "", regex=True).str.strip()
        d_out = df_out["date"].iloc[:row_count]
        a_out = df_out["amount"].iloc[:row_count]
        c_out = df_out["counterparty"].iloc[:row_count]
        # The writer may add an apostrophe. Match the forward transformation,
        # so a literal apostrophe disappearing from the source cannot pass.
        if output_text_format == "raw":
            exported = c_in
        else:
            exported = encode_safe_text(c_in, reversible=output_text_format != "legacy")
        invalid_spelling = (c_out.ne(exported) if output_text_format is not None else
                            pd.Series(False, index=c_in.index))
        # A pre-0.9.3 export kept an already-protected source unchanged.
        # Retain that exact proof spelling only after comparing the raw pair.
        # A missing original apostrophe cannot enter this equality branch.
        legacy_equal = c_out.eq(c_in) & c_in.str.startswith("'")
        legacy_equal &= ~invalid_spelling
        c_out = c_out.where(c_out.ne(exported), c_in)
        historical = _strip_injection_quote_series(c_in)
        c_in = c_in.where(~legacy_equal, historical)
        c_out = c_out.where(~legacy_equal, historical)
        df_out.loc[c_out.index, "counterparty"] = c_out

        # Canonical decimal text retains significant digits and ignores trailing zeros.
        a2_in = _map_uniques(a_in, _amount_2dp)
        a2_out = _map_uniques(a_out, _amount_2dp)

        fp_in = _map_uniques(d_in + "|" + a2_in + "|" + c_in, _sha16)
        fp_out = _map_uniques(d_out + "|" + a2_out + "|" + c_out, _sha16)

        invalid_date = parsed.isna()
        invalid_source = invalid_date | invalid_amount | invalid_leg
        fp_mm = fp_in.ne(fp_out) | invalid_source | invalid_spelling
        if mode == "full":
            # Field masks catch what a hash collision would hide.
            d_mm = d_in.ne(d_out) | invalid_date
            a_mm = a2_in.ne(a2_out) | invalid_leg | invalid_amount
            c_mm = c_in.ne(c_out) | invalid_spelling
            flagged = fp_mm | d_mm | a_mm | c_mm
        else:
            flagged = fp_mm

        for i in flagged[flagged].index:
            csv_row = int(df_out["csv_row"].iat[i])
            if fp_mm.iat[i]:
                reason = "fingerprint mismatch"
                if invalid_leg.iat[i]:
                    reason = "unreadable source debit/credit"
                elif invalid_amount.iat[i]:
                    reason = "unreadable source amount"
                elif invalid_date.iat[i]:
                    reason = "unreadable source date"
                elif invalid_spelling.iat[i] and c_in.iat[i] == c_out.iat[i]:
                    reason = f"counterparty does not match {output_text_format} export spelling"
                mismatch = {
                    "csv_row": csv_row,
                    "reason": reason,
                    "fingerprint_in": fp_in.iat[i],
                    "fingerprint_out": fp_out.iat[i],
                }
                if mode == "full":
                    # Field-level detail (input pre-normalised, output standard)
                    field_diffs = []
                    for field, mm, vi, vo in (("date", d_mm, d_in, d_out),
                                              ("amount", a_mm, a_in, a_out),
                                              ("counterparty", c_mm, c_in, c_out)):
                        if mm.iat[i]:
                            if field == "counterparty" and vi.iat[i] == vo.iat[i] and invalid_spelling.iat[i]:
                                field_diffs.append(f"counterparty export: '{exported.iat[i]}' → '{vo.iat[i]}'")
                            else:
                                field_diffs.append(f"{field}: '{vi.iat[i]}' → '{vo.iat[i]}'")
                    mismatch["field_diffs"] = "; ".join(field_diffs) if field_diffs else "hash differs (fields appear equal)"
                mismatches.append(mismatch)
            else:
                # Full mode only: fingerprints match but a field differs
                for field, mm, vi, vo in (("date", d_mm, d_in, d_out),
                                          ("amount", a_mm, a_in, a_out),
                                          ("counterparty", c_mm, c_in, c_out)):
                    if mm.iat[i]:
                        mismatches.append({
                            "csv_row": csv_row,
                            "reason": f"field mismatch ({field})",
                            "fingerprint_in": fp_in.iat[i],
                            "fingerprint_out": fp_out.iat[i],
                            "field_diffs": f"{field}: '{vi.iat[i]}' → '{vo.iat[i]}'",
                        })
                        break  # One mismatch per row is enough

    # Row count mismatch
    if n_in != n_out:
        mismatches.append({
            "csv_row": 0,
            "reason": f"row count mismatch: input={n_in}, output={n_out}",
            "fingerprint_in": "",
            "fingerprint_out": "",
        })

    duration = time.perf_counter() - t0
    success = len(mismatches) == 0

    result = VerifyResult(
        success=success,
        rows_checked=row_count,
        mismatches=len(mismatches),
        mismatch_rows=mismatches,
        mode=mode,
        duration_seconds=round(duration, 3),
        input_file=os.path.basename(input_path),
        output_file=os.path.basename(output_path),
        rows_in=n_in, rows_out=n_out,
        run_params={
            "decimal": decimal,
            "thousands": thousands,
            "dayfirst": dayfirst,
            "date_format": date_format,
        },
    )

    # Console output
    if not headless:
        _print_result(result)

    # Artifacts — per-row dicts are materialised only here, so the writers
    # (and their byte-for-byte output) are unchanged from the scalar build.
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        input_rows = [{"_fingerprint": fp_in.iat[i], "_status": "FAIL" if flagged.iat[i] else "PASS"}
                      for i in range(row_count)]
        output_rows = df_out.to_dict("records")
        for i in range(row_count):
            output_rows[i]["_fingerprint"] = fp_out.iat[i]
        _write_proof_csv(input_rows, output_rows, row_count, output_dir)
        if mismatches:
            _write_mismatches_csv(mismatches, output_dir)

        # Evidence sample for the HTML report (SOL-111): the first
        # PROOF_SAMPLE_SIZE fingerprint pairs, taken from the rows already
        # materialised above so this costs a bounded slice and nothing more.
        # Attached here rather than earlier because the vectorised path does
        # not materialise per-row dicts until this point.
        sample = []
        for i in range(min(PROOF_SAMPLE_SIZE, row_count)):
            f_in = input_rows[i].get("_fingerprint", "")
            f_out = output_rows[i].get("_fingerprint", "")
            sample.append({
                "row": i + 1,
                "counterparty": output_rows[i].get("counterparty", ""),
                "date": output_rows[i].get("date", ""),
                "amount": output_rows[i].get("amount", ""),
                "fingerprint_in": f_in,
                "fingerprint_out": f_out,
                "status": input_rows[i]["_status"],
            })
        result = result._replace(proof_sample=tuple(sample))
        _write_report_json(result, output_dir)

    return result


# ---------------------------------------------------------------------------
# Console output
# ---------------------------------------------------------------------------

def _print_result(result: VerifyResult) -> None:
    """Print verification result to console."""
    mode_label = "fast" if result.mode == "fast" else "full"
    rows_fmt = f"{result.rows_checked:,}"
    dur_fmt = f"{result.duration_seconds:.1f}s"

    if result.success:
        print(f"Integrity verified: {rows_fmt} rows, 0 mismatches ({mode_label} mode, {dur_fmt})")
    else:
        print(f"Integrity failure: {result.mismatches} mismatches detected in {rows_fmt} rows")
        # Show up to 10 mismatch details
        for m in result.mismatch_rows[:10]:
            row = m.get("csv_row", "?")
            reason = m.get("reason", "unknown")
            print(f"   Row {row}: {reason}")
        if result.mismatches > 10:
            print(f"   ... and {result.mismatches - 10} more")


# ---------------------------------------------------------------------------
# Artifact generation
# ---------------------------------------------------------------------------

def _write_report_json(result: VerifyResult, output_dir: str) -> None:
    """Write verify_report.json."""
    from datetime import datetime, timezone
    report = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_file": result.input_file,
        "output_file": result.output_file,
        "mode": result.mode,
        "rows_checked": result.rows_checked,
        "rows_in": result.rows_in,
        "rows_out": result.rows_out,
        "mismatches": result.mismatches,
        "duration_seconds": result.duration_seconds,
        "status": "PASS" if result.success else "FAIL",
    }
    path = os.path.join(output_dir, "verify_report.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)


def _write_proof_csv(input_rows, output_rows, row_count, output_dir: str) -> None:
    """Write verify_proof.csv with per-row fingerprint comparison."""
    path = os.path.join(output_dir, "verify_proof.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "date", "amount", "counterparty", "memo", "category", "flags",
            "_fingerprint_in", "_fingerprint_out", "_status",
        ])
        for i in range(row_count):
            out = output_rows[i]
            inp = input_rows[i]
            fp_in = inp.get("_fingerprint", "")
            fp_out = out.get("_fingerprint", "")
            status = inp["_status"]
            writer.writerow([
                out["date"], out["amount"], out["counterparty"],
                out["memo"], out["category"], out["flags"],
                fp_in, fp_out, status,
            ])


def _write_mismatches_csv(mismatches: List[dict], output_dir: str) -> None:
    """Write verify_mismatches.csv with failure details."""
    path = os.path.join(output_dir, "verify_mismatches.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["csv_row", "reason", "fingerprint_in", "fingerprint_out", "field_diffs"])
        for m in mismatches:
            writer.writerow([
                m.get("csv_row", ""),
                m.get("reason", ""),
                m.get("fingerprint_in", ""),
                m.get("fingerprint_out", ""),
                m.get("field_diffs", ""),
            ])
