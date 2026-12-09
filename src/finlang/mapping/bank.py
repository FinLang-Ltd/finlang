# FinLang — Financial Rules DSL
# Copyright (C) 2026 FinLang Ltd
#
# This file is part of FinLang.
#
# FinLang is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, version 3.
#
# FinLang is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with FinLang.  If not, see <https://www.gnu.org/licenses/>.
#
# Commercial licensing is available. Contact FinLang Ltd for terms.
#
# FinLang™ is a trademark of FinLang Ltd.

"""Read and apply the bank mapping to original CSV columns."""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal, localcontext
from functools import lru_cache
from finlang.utils.resources import BundledText, read_bundled_text
from pathlib import Path
from typing import Any, Optional

import pandas as pd


def default_map_resource() -> BundledText:
    """Read the packaged bank map or its source-tree fallback."""
    fname = "bank.map.json"
    # Fallbacks
    here = Path(__file__).resolve().parents[1] / "cli"
    candidates = [
        here / "mapping" / fname,
        here.parent / "mapping" / fname,
        here.parent / "finlang" / "mapping" / fname,
    ]
    return read_bundled_text("finlang.mapping", fname, candidates) or BundledText("{}", None)


def load_header_map(path: str | None = None, *, default_resource: BundledText | None = None) -> dict:
    """Read a custom map or the packaged bank map."""
    if path is None:
        text = (default_resource or default_map_resource()).text
        if not text.strip():
            return {}
    else:
        text = Path(path).read_text(encoding="utf-8-sig")
    return normalize_header_map(json.loads(text))


def normalize_header_map(raw: dict) -> dict:
    mapping: dict[str, Any] = {}
    # (RC1a Patch): Normalize the entire map structure (keys and values) to lowercase and strip whitespace.
    for canon, aliases in raw.items():
        canon_l = str(canon).strip().lower()
        if isinstance(aliases, dict):
            norm: dict[str, Any] = {}
            for k, v in aliases.items():
                k_l = str(k).strip().lower()
                if isinstance(v, list):
                    # Ensure list items (aliases) are normalized
                    norm[k_l] = [str(a).strip().lower() for a in v if str(a).strip()]
                else:
                    # Ensure values (explicit names for debit/credit) are also normalized
                    norm[k_l] = str(v).strip().lower()
            mapping[canon_l] = norm
        elif isinstance(aliases, str):
            mapping[canon_l] = [aliases.strip().lower()]
        elif isinstance(aliases, list):
            mapping[canon_l] = [str(a).strip().lower() for a in aliases if str(a).strip()]
    return mapping


def _header_renames(names, mapping: dict) -> dict[str, str]:
    """Resolve aliases in map order, preserving canonical columns already present."""
    rename_dict: dict[str, str] = {}
    current_columns = set(names)

    # Helper to manage renaming and tracking usage
    def map_alias(canon, alias):
        if alias in current_columns:
            rename_dict[alias] = canon
            current_columns.remove(alias)
            current_columns.add(canon)
            return True
        return False

    # Phase 1: Standard aliases (including 'amount' aliases)
    for canon, spec in mapping.items():
        # Check if the canonical name already exists
        if canon in current_columns:
            continue

        cand_list: list[str] = []
        if isinstance(spec, str):
            cand_list = [spec]
        elif isinstance(spec, list):
            cand_list = spec
        elif isinstance(spec, dict) and canon == "amount":
            # Handle 'amount' aliases specifically
            aliases = spec.get("aliases", [])
            if isinstance(aliases, str): aliases = [aliases]
            if isinstance(aliases, list): cand_list = aliases

        for alias in cand_list:
            if map_alias(canon, alias):
                break

    # Phase 2: Debit/Credit specific handling (Surgical Patch)
    # This relies on the 'amount' specification in the map to find and normalize debit/credit columns.
    amt_spec = mapping.get("amount")
    if isinstance(amt_spec, dict):
        for leg in ("debit", "credit"):
            # If the canonical leg name already exists, skip.
            if leg in current_columns:
                continue

            # Check configuration (normalized by load_header_map)
            explicit_name = amt_spec.get(leg)
            leg_aliases = amt_spec.get(f"{leg}_aliases", [])

            # 1. Check if the exact name specified in the map exists in the CSV and map it
            if isinstance(explicit_name, str) and map_alias(leg, explicit_name):
                 continue

            # 2. If exact name didn't match or wasn't specified, check aliases.
            if isinstance(leg_aliases, str): leg_aliases = [leg_aliases]

            if isinstance(leg_aliases, list):
                for alias in leg_aliases:
                    if map_alias(leg, alias):
                        break

    return rename_dict


def normalized_headers(columns) -> list[str]:
    """Give repeated normalized names the first unused positional suffix."""
    names = [str(column).strip().lower() for column in columns]
    reserved = set(names)
    next_suffix = {}
    for index, name in enumerate(names):
        if name in next_suffix:
            suffix = next_suffix[name]
            while f"{name}.{suffix}" in reserved:
                suffix += 1
            names[index] = f"{name}.{suffix}"
            reserved.add(names[index])
            next_suffix[name] = suffix + 1
        else:
            next_suffix[name] = 1
    return names


def source_headers(columns, mapping: dict) -> dict[str, str]:
    """Return the original CSV header selected for each canonical field."""
    names = normalized_headers(columns)
    renames = _header_renames(names, mapping)
    return {renames.get(name, name): source for name, source in zip(names, columns)}


def apply_header_map(df: pd.DataFrame, mapping: dict, *, headless: bool) -> pd.DataFrame:
    df.columns = normalized_headers(df.columns)
    renames = _header_renames(df.columns, mapping)
    if not headless and renames:
        matches = sorted((canon, alias) for alias, canon in renames.items())
        picks = ", ".join(f"{canon}<-{alias}" for canon, alias in matches)
        print(f"-> Normalized headers via map ({picks})")
    return df.rename(columns=renames) if renames else df


# Currency/NBSP removal
_CURRENCY_NBSP_RE = re.compile("[£€$¥₹\u00A0\u202F]")


def _bank_magnitude(value, decimal, thousands):
    """Recover source digits after the bank number grammar has accepted the cell."""
    text = str(value).strip().replace("\u2212", "-")
    text = re.sub(r"(?i)(?:CR|CRED|CREDIT|DR|DEB|DEBIT)\.?\s*$", "", text)
    if thousands:
        text = text.replace(thousands, "")
    text = _CURRENCY_NBSP_RE.sub("", text).replace(decimal or ".", ".")
    return Decimal(text.strip("()+- ") or "0").copy_abs()


def _to_number(series: pd.Series, decimal: str, thousands: Optional[str]) -> pd.Series:
    """Preserve signed amounts' source precision or mark unrepresentable values invalid."""
    values = _parse_numbers(series, decimal, thousands)
    text = series.astype("string").fillna("").str.strip()
    sensitive = values.notna() & (text.str.len().gt(14) | text.str.contains("[eE]", regex=True))
    for i in series.index[sensitive]:
        # For these values pandas can round an otherwise representable float,
        # or move a valid decimal/integer onto its neighbour.
        if not math.isfinite(values.at[i]):
            continue
        magnitude = _bank_magnitude(text.at[i], decimal, thousands)
        exact = magnitude.copy_negate() if values.at[i] < 0 else magnitude
        if Decimal(str(values.at[i])) == exact:
            continue
        rounded = float(exact)
        if math.isfinite(rounded) and Decimal(str(rounded)) == exact:
            values.at[i] = rounded
        else:
            values.at[i] = pd.NA
    return values


def _parse_numbers(series: pd.Series, decimal: str, thousands: Optional[str]) -> pd.Series:
    """Optimized number conversion with locale hardening (Synchronized)."""
    # Already numeric -> done
    if pd.api.types.is_numeric_dtype(series.dtype):
        return pd.to_numeric(series, errors="coerce")

    s = series.astype(str).str.strip()
    # pandas can accept a valid number followed by a NUL as if the cell ended there.
    s = s.mask(s.str.contains("\x00", regex=False, na=False), "")
    if decimal in (".", None) and not thousands:
        plain = pd.to_numeric(s, errors="coerce")
        if (plain.notna() | s.eq("")).all():
            return plain

    # --- Sign normalization (always) ---
    # Unicode minus (U+2212) -> '-'
    s = s.str.replace('\u2212', '-', regex=False)

    # Trailing minus: '123,45-' -> '-123,45'
    trail_mask = s.str.endswith('-', na=False)
    if trail_mask.any():
        s = s.copy()
        s.loc[trail_mask] = '-' + s.loc[trail_mask].str[:-1]

    # Capture CR/DR indicators (case-insensitive) before stripping
    # Ensure non-capturing groups (?:...) for compatibility/performance
    s_upper = s.str.upper()
    # No \b before token — handles no-space variants like 200DR (v0.7.6 fix)
    cr_mask = s_upper.str.contains(r'(?:CR|CRED|CREDIT)\.?\s*$', regex=True, na=False)
    dr_mask = s_upper.str.contains(r'(?:DR|DEB|DEBIT)\.?\s*$', regex=True, na=False)

    # Strip CR/DR tokens (case-insensitive)
    # Ensure non-capturing groups (?:...)
    s = s.str.replace(r'(?i)\s*(?:CR|CRED|CREDIT)\.?\s*$', '', regex=True)
    s = s.str.replace(r'(?i)\s*(?:DR|DEB|DEBIT)\.?\s*$', '', regex=True)

    # --- Fast path: default locale and already clean numeric strings ---
    if (decimal == "." or decimal is None) and not thousands:
        # Updated regex to include optional scientific notation: ^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$
        maybe_clean = s.str.match(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$", na=False)
        if maybe_clean.all():
            vals = pd.to_numeric(s, errors="coerce")
            # Apply CR/DR semantics: DR => negative, CR => positive
            if dr_mask.any():
                vals = vals.copy()
                vals.loc[dr_mask] = vals.loc[dr_mask].abs() * -1
            if cr_mask.any():
                vals = vals.copy()
                vals.loc[cr_mask] = vals.loc[cr_mask].abs()
            return vals

    # --- Full canonicalization tail (baseline parity) ---
    # Accounting negatives: (123.45) -> -123.45
    mask_accounting = s.str.startswith("(", na=False) & s.str.endswith(")", na=False)
    if mask_accounting.any():
        # Copy only if we didn't already copy for trailing minus
        # Check if s is potentially a view of the original series
        if not trail_mask.any(): # Simplified check based on previous operations
            s = s.copy()
        s.loc[mask_accounting] = "-" + s.loc[mask_accounting].str.slice(1, -1).str.strip()

    # Thousands removal
    if thousands:
        s = s.str.replace(thousands, "", regex=False)

    # Remove currency symbols and NBSPs (Optimized Regex)
    s = s.str.replace(_CURRENCY_NBSP_RE, "", regex=True)

    # Decimal swap (Handles localized scientific notation conversion)
    if decimal and decimal != ".":
        s = s.str.replace(decimal, ".", regex=False)

    # pd.to_numeric handles standard scientific notation (e.g. 1.23E+5)
    vals = pd.to_numeric(s, errors="coerce")

    # Apply CR/DR semantics: DR => negative, CR => positive
    if dr_mask.any():
        vals = vals.copy()  # Ensure copy before modification
        vals.loc[dr_mask] = vals.loc[dr_mask].abs() * -1
    if cr_mask.any():
        vals = vals.copy()  # Ensure copy before modification
        vals.loc[cr_mask] = vals.loc[cr_mask].abs()
    return vals


def amount_from_legs(frame: pd.DataFrame, decimal: str, thousands: str | None) -> pd.Series:
    """Net the two mapped bank legs using the input file's number format."""
    @lru_cache(maxsize=2048)
    def original_magnitude(value):
        return _bank_magnitude(value, decimal, thousands)

    sensitive = pd.Series(False, index=frame.index)
    def magnitude(name):
        if name not in frame:
            return pd.Series(0, index=frame.index)
        text = frame[name].astype("string").fillna("").str.strip()
        values = _parse_numbers(text, decimal, thousands).abs()
        # A long mantissa or exponent can round to another banking value
        # before netting. Recover both legs together for those transactions.
        sensitive.loc[text.str.len().gt(14) | text.str.contains(r"[eE][+-]?\d", regex=True)] = True
        return values.mask(text.eq(""), 0).replace(float("inf"), float("nan"))

    credit, debit = magnitude("credit"), magnitude("debit")
    net = credit - debit
    # At 2**45 a binary64 step is 0.0078125, more than half a cent.
    # Rounding either leg before subtraction can change the net by a cent.
    # A negative magnitude also signals abs() overflowing at the signed minimum.
    large = ((credit >= 2**45) | (debit >= 2**45) | (credit < 0) | (debit < 0)) & net.notna()
    # Two nonzero fractional legs can lose a cent-boundary match even at
    # ordinary amounts: 0.30 - 0.20 must compare equal to a direct 0.10.
    both = credit.ne(0) & debit.ne(0) & net.notna() if pd.api.types.is_float_dtype(net) else False
    exact_rows = large | both | (sensitive & net.notna())
    if not exact_rows.any():
        return net

    amounts = net.astype("string").str.replace(r"\.0+$", "", regex=True)
    exact_values = {}
    for i in frame.index[exact_rows]:
        cr = original_magnitude(frame.at[i, "credit"]) if "credit" in frame else Decimal(0)
        dr = original_magnitude(frame.at[i, "debit"]) if "debit" in frame else Decimal(0)
        if not dr or not cr:
            exact = cr if not dr else dr.copy_negate()
        elif cr == dr:
            exact = Decimal(0)
        elif (not float(cr) or not float(dr)):
            # Unequal nonzero legs below the supported numeric range cannot
            # be subtracted and emitted without losing source precision.
            amounts.at[i] = pd.NA
            continue
        else:
            with localcontext() as context:
                context.prec = max(28, max(cr.adjusted(), dr.adjusted()) - min(cr.as_tuple().exponent, dr.as_tuple().exponent) + 2)
                exact = cr - dr
        exact_values[i] = exact
        amounts.at[i] = str(int(exact)) if exact == exact.to_integral_value() else str(exact)

    converted = pd.to_numeric(amounts, errors="coerce")
    if pd.api.types.is_float_dtype(converted):
        # Keep the already-parsed small nets when the large results need floats.
        converted.loc[~exact_rows] = net.loc[~exact_rows]
        for i, exact in exact_values.items():
            converted.at[i] = float(exact)
    for i, exact in exact_values.items():
        # A mixed numeric column can require a float even when this row is an
        # integer. Reject this payment if the CSV would publish a different sum.
        if pd.isna(converted.at[i]) or Decimal(str(converted.at[i])) != exact:
            converted.at[i] = pd.NA
    return converted
