# run_finlang.py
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


from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import tempfile
# Removed unused unicodedata and Decimal imports
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
# from dataclasses import dataclass
from finlang.utils.resources import BundledText, read_bundled_text

from finlang.mapping.bank import _to_number, apply_header_map, default_map_resource, load_header_map, source_headers
from finlang.utils.csv_dates import RetryDateReadWithC
from finlang.utils.csv_records import check_dropped_rows, read_bank_records
from finlang.utils.dates import parse_input_dates
from finlang.utils.safe_text import encode_safe_text, has_legacy_ambiguity, safe_text_enabled

# --------------------------------------------------------------------------------------
# Data Input/Hygiene Utilities (Synchronized with discover.py)
# --------------------------------------------------------------------------------------

def _auto_pick_encoding(path: str, headless: bool = False) -> str:
    """Detect encoding with sensible fallbacks."""
    # utf-8-sig handles BOM correctly and is the safest default if detection fails.
    default = "utf-8-sig"
    # Try common encodings in order of preference
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                f.read(4096) # Read a chunk to verify
            if not headless:
                print(f"-> Auto-detected encoding: {enc}")
            return enc
        except UnicodeDecodeError:
            continue
        except FileNotFoundError:
             # If file not found, we can't detect, return default before main raises error
            return default
        except Exception:
            # Other file access error, fall back to default
            return default
    if not headless:
        print(f"-> Encoding auto-detection failed. Falling back to {default}.")
    return default


def _detect_delimiter(path: str, encoding: str = "utf-8-sig", sample_bytes: int = 65536) -> Optional[str]:
    """Heuristic delimiter detector for CSVs (EU-friendly)."""
    try:
        # Use errors="ignore" during detection phase to handle potential mixed encodings in sample
        with open(path, "r", encoding=encoding, errors="ignore") as f:
            sample = f.read(sample_bytes)
    except Exception:
        return None
    # Look at the first ~50 non-empty lines
    lines = [ln for ln in sample.splitlines() if ln.strip()][:50]
    if not lines:
        return None
    sample_text = "\n".join(lines)
    counts = {
        ";": sample_text.count(";"),
        ",": sample_text.count(","),
        "\t": sample_text.count("\t"),
        "|": sample_text.count("|"),
    }
    semi, comma, tab, pipe = counts[";"], counts[","], counts["\t"], counts["|"]
    if semi >= int(comma * 1.2) and semi > 0:
        return ";"
    if tab > max(semi, comma, pipe) and tab > 0:
        return "\t"
    if pipe > max(semi, comma, tab) and pipe > 0:
        return "|"
    if comma >= max(semi, tab, pipe) and comma > 0:
        return ","
    if semi > 0:
        return ";"
    return None

# --------------------------------------------------------------------------------------
# Version + Engine import (hardened)
# --------------------------------------------------------------------------------------
try:
    from finlang import __version__
except ImportError:
    __version__ = "0.9.2"  # fallback for standalone script execution

# Optional: keep the env var override if you ever need it for CI builds,
# otherwise just use the raw version.
if os.getenv("FINLANG_CLI_BUILD_TAG"):
    __version__ = f"{__version__}+{os.getenv('FINLANG_CLI_BUILD_TAG')}"

# Prefer packaged engine; then editable (relative) module; else fail fast (no silent mock)
try:
    from finlang.engine.finlang_engine import run_audit  # packaged install
except ImportError:
    try:
        # Editable dev path when running as "python -m finlang.cli.run_finlang"
        from ..engine.finlang_engine import run_audit
    except (ImportError, ValueError):
        print(
            "FATAL: FinLang engine not found. Ensure either the packaged engine "
            "(finlang.engine.finlang_engine) or a local engine file "
            "(src/finlang/engine/finlang_engine.py) is importable.",
            file=sys.stderr,
        )
        sys.exit(2)

# --------------------------------------------------------------------------------------
# Starter packs and Resource Helpers
# --------------------------------------------------------------------------------------
PACK_MAP = {
    "retail": "01-vendors-retail.fin",
    "transport": "02-transport.fin",
    "subs": "03-subscriptions.fin",
    "subscriptions": "03-subscriptions.fin",
    "travel": "04-travel.fin",
    "financial": "05-financial.fin",
    "compliance": "06-compliance.flags.fin",
    "sanity": "07-sanity.fin",
    "examples": "08-examples.fin",
}

try:
    _THIS_DIR = Path(__file__).resolve().parent           # .../src/finlang/cli
    _PKG_ROOT = _THIS_DIR.parent                          # .../src/finlang
    _LOCAL_RULEPACKS = _PKG_ROOT / "rulepacks"
except NameError:
    _THIS_DIR = Path(".").resolve()
    _PKG_ROOT = _THIS_DIR
    _LOCAL_RULEPACKS = _PKG_ROOT / "rulepacks"


def _read_pack_resource(pack_name: str) -> Optional[BundledText]:
    """Read a packaged rulepack by short name, with a local dev-folder fallback.

    Returns None when the pack is unknown or unreadable — a NAMED source
    that cannot be loaded is fatal upstream (4-Jul sweep: warn-and-continue
    produced partial categorisation with exit 0).
    """
    fname = PACK_MAP.get(pack_name.lower())
    if not fname:
        print(f"FATAL: Unknown pack '{pack_name}'. Known: {', '.join(sorted(PACK_MAP))}", file=sys.stderr)
        return None

    result = read_bundled_text("finlang.rulepacks", fname, (_LOCAL_RULEPACKS / fname,))
    if result is None:
        print(f"FATAL: Pack '{pack_name}' ({fname}) could not be read from the package or dev folder.", file=sys.stderr)
    return result


# --------------------------------------------------------------------------------------
# Rules concatenation & parsing
# --------------------------------------------------------------------------------------
def _combine_rules(rules_files: List[str], packs: list[tuple[str, Optional[BundledText]]]) -> tuple[Optional[Path], list[dict]]:
    """Parse each named source independently and preserve the text used for impact hashes."""
    parts = []
    rules = []

    def add_source(text, name, begin, end):
        try:
            parsed = _parse_rule_text(text)
            if not parsed:
                raise ValueError("No valid rules found.")
        except ValueError as exc:
            print(f"FATAL: Invalid rules in {name}: {exc}", file=sys.stderr)
            return False
        rules.extend(parsed)
        parts.append(f"# --- {begin} ---\n{text}\n# --- {end} ---")
        return True

    for filename in rules_files:
        path = Path(filename)
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            print(f"FATAL: Rules file not found: {path}", file=sys.stderr)
            return None, []
        except (OSError, UnicodeError) as exc:
            print(f"FATAL: Error reading rules file {path}: {exc}", file=sys.stderr)
            return None, []
        if not add_source(text, path, f"BEGIN {path.name}", "END"):
            return None, []

    for name, resource in packs:
        if resource is None or not add_source(resource.text, name, f"BEGIN PACK {name}", "END PACK"):
            return None, []

    if not parts:
        print("FATAL: No rules provided or found. Use --rules and/or --include-pack.", file=sys.stderr)
        return None, []
    try:
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".fin", encoding="utf-8") as combined:
            combined.write("\n\n".join(parts))
        return Path(combined.name), rules
    except OSError as exc:
        print(f"FATAL: Could not create temporary rules file: {exc}", file=sys.stderr)
        return None, []


_RULE_HEADER = re.compile(r"""rule\s+(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)'|([^\s{}"']+))""", re.I)
_RULE_TOKENS = re.compile(
    r"""(?P<quoted>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')"""
    r"""|(?P<bad_quote>["'])|(?P<comment>\#[^\n]*|//[^\n]*)"""
    r"""|(?P<brace>[{}])|(?P<newline>\n)|(?P<section>(?<![\w])(?:match|set):(?=\s|$))"""
    r"""|(?P<bullet>(?<!\S)-(?=\s))|(?P<text>[^{}"'#/\s]+|[^\n])""", re.I
)


def parse_fin_rules(path: str) -> List[Dict[str, Any]]:
    """Read the entire rule file. Delimiters inside strings/comments are literal."""
    return _parse_rule_text(Path(path).read_text(encoding="utf-8-sig"))


def _parse_rule_text(content: str) -> List[Dict[str, Any]]:
    from finlang.engine.finlang_engine import parse_action, parse_condition

    rules = []
    rule = None
    section = None
    pending = []
    line = 1

    def fail(message):
        raise ValueError(f"Rule file line {line}: {message}")

    def flush():
        text = "".join(pending).strip()
        pending.clear()
        if not text:
            return
        if not section:
            fail(f"unexpected text {text!r}")
        try:
            (parse_condition if section == "match" else parse_action)(text)
        except (KeyError, TypeError, ValueError) as exc:
            fail(str(exc))
        rule[section].append(text)

    for token in _RULE_TOKENS.finditer(content):
        kind, value = token.lastgroup, token.group()
        if kind == "comment":
            continue
        if kind == "bad_quote":
            fail("unterminated quoted text")
        if kind == "brace" and value == "{":
            header = "".join(pending).strip()
            match = _RULE_HEADER.fullmatch(header)
            if rule is not None or match is None:
                fail(f"invalid rule header {header!r}")
            name = next(group for group in match.groups() if group is not None)
            if header.endswith(('"', "'")):
                name = name.replace("\\" + header[-1], header[-1]).replace("\\\\", "\\")
            rule = {"name": name, "match": [], "set": []}
            pending.clear()
        elif kind == "brace":
            if rule is None:
                fail("unexpected closing brace")
            flush()
            if not rule["match"] or not rule["set"]:
                fail(f"rule {rule['name']!r} needs a match and an action")
            rules.append(rule)
            rule = section = None
        elif kind == "section":
            flush()
            new_section = value[:-1].lower()
            if rule is None or (new_section == "match" and section) or (new_section == "set" and section != "match"):
                fail(f"unexpected {value}")
            section = new_section
        elif kind == "bullet" and rule is not None:
            flush()
            if not section:
                fail("missing match: or set:")
        elif kind == "newline":
            if rule is not None:
                flush()
            else:
                pending.append(" ")
            line += 1
        else:
            pending.append(value)

    if rule is not None:
        fail(f"unterminated rule {rule['name']!r}")
    flush()
    return rules


# --------------------------------------------------------------------------------------
# Data hardening (optimized)
# --------------------------------------------------------------------------------------

# Compact regex covering C0, DEL, C1, and common problem format chars (ZW*, LS, PS, BOM)
_CONTROL_CHARS_RE = re.compile("[\x00-\x1F\x7F-\x9F\u200B-\u200D\u2028\u2029\uFEFF]")


def _strip_controls_series(series: pd.Series) -> pd.Series:
    s = series.fillna("").astype(str)     # ✅ fill first, then cast
    maybe = s.str.contains(_CONTROL_CHARS_RE, regex=True, na=False)
    if not maybe.any():
        return s
    return s.str.replace(_CONTROL_CHARS_RE, "", regex=True)

# --------------------------------------------------------------------------------------
# Canonical normalization
# --------------------------------------------------------------------------------------

REQUIRED_CANON = frozenset(["counterparty", "amount", "date"])


def _normalize_canonical(
    df: pd.DataFrame,
    *,
    headless: bool,
    dayfirst: bool,
    date_format: str | None,
    strict_parse: bool,      # Explicitly pass strict configuration
    fail_threshold: float,   # Explicitly pass threshold
    structural_drops: int = 0,
) -> pd.DataFrame:
    """Convert to canonical types and ensure required columns exist."""
    
    # Check required columns before making a copy
    missing = REQUIRED_CANON - set(df.columns)
    if missing:
        print(f"FATAL: Missing required columns after mapping: {sorted(list(missing))}.", file=sys.stderr)
        print("       Provide a mapping JSON via --map or preprocess your CSV first.", file=sys.stderr)
        return pd.DataFrame() # Return empty DF to signal fatal error

    df = df.copy()

    df["date"] = parse_input_dates(df["date"], dayfirst=dayfirst, date_format=date_format)

    # Ensure string cols are clean (optimized sanitizer with fast skip)
    for col in ("counterparty", "memo", "category"):
        if col in df.columns:
            df[col] = _strip_controls_series(df[col]).str.strip()
        else:
            # Ensure required 'counterparty' exists (checked earlier), initialize optional cols
            if col != "counterparty":
                df[col] = ""

    if "flags" not in df.columns:
        df["flags"] = ""

    # Coerce amount to numeric if needed before validity check
    # This assumes _to_number was already called if locale required it, 
    # or native parsing handled it. This is a final safety coercion.
    if not pd.api.types.is_numeric_dtype(df["amount"]):
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")

    # Validity check and Drop-Rate Guard (RC1 Requirement)
    bad_date = df["date"].isna()
    bad_amt = df["amount"].isna() | df["amount"].isin([float("inf"), float("-inf")])
    if pd.api.types.is_bool_dtype(df["amount"]):
        bad_amt = pd.Series(True, index=df.index)
    invalid_mask = bad_date | bad_amt
    
    # reset_index: downstream audit attribution treats row identity as
    # positional; a gapped label index after drops shifted impact/reconcile
    # rule attribution for every row past the gap (4-Jul sweep F1).
    df_out = df[~invalid_mask].copy().reset_index(drop=True)

    check_dropped_rows(total=len(df) + structural_drops, invalid=int(invalid_mask.sum()),
                       malformed=structural_drops, strict=strict_parse,
                       threshold=fail_threshold, headless=headless)

    return df_out


# --------------------------------------------------------------------------------------
# Safe write helpers
# --------------------------------------------------------------------------------------

def _csv_safe_text(df: pd.DataFrame, *, reversible: bool = True) -> pd.DataFrame:
    """Protect text exports, including literal apostrophes preceding a formula."""
    protected = df.copy()
    for column in df.select_dtypes(include=["object", "string"]):
        protected[column] = encode_safe_text(df[column], reversible=reversible)
    return protected


def _open_fallback(path: str, encoding: str):
    target = Path(path)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return tempfile.NamedTemporaryFile(mode="w", prefix=f"{target.stem}_{stamp}_",
                                       suffix=target.suffix, dir=target.parent,
                                       encoding=encoding, newline="", delete=False)


def _ensure_parent_dir(path: str):
    parent = os.path.dirname(path)
    if parent and parent != "." and parent != os.path.sep:
        os.makedirs(parent, exist_ok=True)

"""
Note:
  Set environment variable FINLANG_SAFE_TEXT=0 to skip spreadsheet formula
  injection protection during CSV output. Useful for benchmarks or CI runs.
"""

def safe_write_csv(df: pd.DataFrame, path: str, verbose: bool, encoding: str, *, reversible: bool = True) -> str:
    _ensure_parent_dir(path)

    # Allow disabling safe text via env (benchmarks)
    if safe_text_enabled():
        # _csv_safe_text returns a modified copy
        if not reversible and has_legacy_ambiguity(df):
            print("WARNING: This export contains literal apostrophes that can be lost on re-import. "
                  "Use --output-text-format reversible to preserve them.", file=sys.stderr)
        df = _csv_safe_text(df, reversible=reversible)
    elif verbose:
        print("-> Skipping CSV injection protection (FINLANG_SAFE_TEXT=0)")

    try:
        df.to_csv(path, index=False, encoding=encoding)
        return path
    except PermissionError:
        try:
            with _open_fallback(path, encoding) as alternate:
                fb = alternate.name
                df.to_csv(alternate, index=False)
            print(f"WARNING: Could not write {path}. CSV saved to {fb}", file=sys.stderr)
        except Exception as e:
             print(f"FATAL: Failed to write an alternate CSV for {path}: {e}", file=sys.stderr)
             raise
        return fb
    except Exception as e:
        print(f"FATAL: Failed to write CSV to {path}: {e}", file=sys.stderr)
        raise

def safe_write_json(obj, path: str, verbose: bool) -> str:
    _ensure_parent_dir(path)
    try:
        
        # Write JSON using standard utf-8
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
        return path
    except PermissionError:
        try:
            with _open_fallback(path, "utf-8") as alternate:
                fb = alternate.name
                json.dump(obj, alternate, indent=2, ensure_ascii=False, default=str)
            print(f"WARNING: Could not write {path}. Audit saved to {fb}", file=sys.stderr)
        except Exception as e:
             print(f"FATAL: Failed to write an alternate audit for {path}: {e}", file=sys.stderr)
             raise
        return fb
    except Exception as e:
        print(f"FATAL: Failed to write JSON to {path}: {e}", file=sys.stderr)
        raise

# --------------------------------------------------------------------------------------
# Strict Parsing Utilities (Synchronized with discover.py)
# --------------------------------------------------------------------------------------

def _assert_delimiter_consistency(path: str, encoding: str, sep: str, sample_bytes: int = 131072) -> None:
    """Verify that the detected delimiter is dominant across a representative sample."""
    try:
        # Use errors="ignore" for robustness during consistency check
        with open(path, "r", encoding=encoding, errors="ignore") as f:
            sample = f.read(sample_bytes)
    except Exception:
        return
    lines = [ln for ln in sample.splitlines() if ln.strip()][:200]
    if not lines:
        return
    seps = [",", ";", "\t", "|"]
    winners = []
    for ln in lines:
        counts = [(s, ln.count(s)) for s in seps]
        # Ensure max returns a valid result even if counts are zero
        winner = max(counts, key=lambda x: x[1])
        if winner[1] > 0:
            winners.append(winner[0])

    if not winners:
        return

    # 90% consensus threshold
    if winners.count(sep) < int(0.9 * len(winners)):
        raise ValueError(f"Strict parse: mixed delimiters detected (expected '{sep}').")

def _validate_headers(df: pd.DataFrame, *, strict: bool, headless: bool) -> None:
    """Validate DataFrame headers for emptiness and duplicates."""
    cols = list(df.columns)
    # Check for empty or whitespace-only headers
    if any(c is None or str(c).strip() == "" for c in cols):
        if strict:
            raise ValueError("Strict parse: empty/missing header detected.")
        elif not headless:
            print("WARN: empty/missing header detected.", flush=True)
    
    # Check for duplicate headers
    # Use a manual count to handle potential non-string headers correctly
    counts: dict[str, int] = {}
    for c in cols:
        s = str(c)
        counts[s] = counts.get(s, 0) + 1
        
    dups = {c for c, count in counts.items() if count > 1}
    if dups:
        if strict:
            raise ValueError(f"Strict parse: duplicate headers: {sorted(dups)}")
        elif not headless:
            print(f"WARN: duplicate headers: {sorted(dups)}", flush=True)

# --------------------------------------------------------------------------------------
# Hardened CSV reader with fast path
# --------------------------------------------------------------------------------------
def _read_csv_hardened(
    path: str,
    *,
    encoding: str = "utf-8-sig", # Ensure default is BOM-safe
    fastio: bool = False,
    header_map: Optional[dict] = None,
    decimal: str | None = None,
    thousands: str | None = None,
    headless: bool = False,
    strict_parse: bool = False, # Explicitly pass strict configuration
) -> tuple[pd.DataFrame, int]:
    """
    Robust CSV loader. Tries native parsing (fast path) first, then falls back
    to a string-only hardened path (locale-safe, injection-safe).
    """
    def bank_columns(columns):
        fields = source_headers(columns, header_map or {})
        legs = {} if "amount" in fields else {k: fields[k] for k in ("debit", "credit") if k in fields}
        return fields.get("date"), legs

    is_standard_locale = (decimal in (".", None)) and (thousands is None)
    base_kwargs = dict(encoding=encoding)

    # EU-friendly delimiter detection (Required for strict checks)
    sep = _detect_delimiter(path, encoding=encoding)
    if sep:
        base_kwargs["sep"] = sep
        if not headless and sep != ",":
             print(f"-> Detected delimiter '{sep}' (auto)")
        
        # Strict check: Delimiter consistency
        if strict_parse:
            _assert_delimiter_consistency(path, encoding, sep)

    # --- Fast path: Native parsing (Arrow/C) when locale is standard ---
    if is_standard_locale:
        engines = []
        if fastio:
            engines.append("pyarrow")
        engines.append("c")
        
        for engine in engines:
            try:
                df, structural_drops = read_bank_records(
                    path, engine=engine, bank_columns=bank_columns,
                    number_format=(decimal, thousands), **base_kwargs,
                )
                _validate_headers(df, strict=strict_parse, headless=headless)
                if not headless:
                    print(f"   (Engine: {engine})")
                return df, structural_drops
            except (ImportError, RetryDateReadWithC):
                if engine == "pyarrow":
                    continue
            except (ValueError, pd.errors.ParserError) as e:
                # Catch strict check failures or parser errors
                if strict_parse:
                    raise e
                if not headless:
                    print(f"   (Info: Native parse failed ({type(e).__name__} with {engine} engine); falling back to hardened reading)")
                break # Fallback to hardened path
            except Exception as e:
                if not headless:
                    print(f"   (Info: Unexpected error during native parse ({type(e).__name__} with {engine} engine); falling back)")
                break

    # --- Hardened path: Force string read (locale-safe) ---
    hardened_kwargs = base_kwargs.copy()
    hardened_kwargs["dtype"] = str
    # Do not pass decimal/thousands args when dtype=str, as they affect native parsing behavior which we bypass here.

    engines_to_try = []
    if fastio:
        engines_to_try.append("pyarrow")
    engines_to_try.extend(["c", "python"])

    last_error = None
    for engine in engines_to_try:
        try:
            df, structural_drops = read_bank_records(
                path, engine=engine, bank_columns=bank_columns,
                number_format=(decimal, thousands), **hardened_kwargs,
            )
            _validate_headers(df, strict=strict_parse, headless=headless)
            return df, structural_drops
        except (ImportError, RetryDateReadWithC):
            if engine == "pyarrow":
                continue
        except (ValueError, pd.errors.ParserError) as e:
            # Catch strict check failures or parser errors
            last_error = e
            if strict_parse:
                raise e
            if not headless and engine != "python":
                print(f"   (Info: {engine} engine failed ({type(e).__name__}); trying next engine...)")
            continue
        except Exception as e:
            last_error = e
            if not headless and engine != "python":
                 print(f"   (Info: Unexpected error with {engine} engine ({type(e).__name__}); trying next engine...)")
            continue

    if last_error:
        raise last_error
    raise RuntimeError("CSV parsing failed with all available engines.")


# --------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------
def _check_output_paths(args, locks, implicit_sources):
    """Reserve every artifact that this invocation may write or clear before opening any."""
    from finlang.utils.output_paths import require_distinct_outputs
    from finlang.utils.report_artifacts import LOCK_FILE, report_directory_lock

    sources = [args.input, args.map_path, args.reconcile, args.impact_rules, *(args.rules or ()), *implicit_sources]
    destinations = [args.input_stats]
    if not args.impact_rules:
        destinations.extend([args.output, args.audit])
    report_files = []
    if args.verify_output_dir:
        from finlang.tools.verify import VERIFY_ARTIFACTS
        report_files.extend(Path(args.verify_output_dir) / name for name in VERIFY_ARTIFACTS)
    if args.reconcile_output_dir:
        from finlang.tools.reconcile import RECONCILE_ARTIFACTS
        report_files.extend(Path(args.reconcile_output_dir) / name for name in RECONCILE_ARTIFACTS)
    if args.impact_output_dir:
        from finlang.tools.impact import IMPACT_ARTIFACTS
        report_files.extend(Path(args.impact_output_dir) / name for name in IMPACT_ARTIFACTS)
    directories = sorted({path.parent.resolve() for path in report_files})
    require_distinct_outputs(sources, [*destinations, *report_files, *(d / LOCK_FILE for d in directories)])
    for directory in directories:
        locks.enter_context(report_directory_lock(directory))
    # A later failure to parse the input or rulebook must not leave a previous PASS visible.
    for path in report_files:
        path.unlink(missing_ok=True)


def main(args_list=None):
    from contextlib import ExitStack
    with ExitStack() as report_locks:
        return _main(args_list, report_locks)


def _main(args_list, report_locks):
    ap = argparse.ArgumentParser(description=f"FinLang — High-Performance Financial Rules Engine ({__version__})")

    ap.add_argument("--version", action="version", version=f"FinLang {__version__}",
                    help="Show program's version number and exit.")
    ap.add_argument("--rules", nargs="+", action="extend",
                    help="One or more .fin files in command-line order. You can repeat the flag and combine it with --include-pack.")
    ap.add_argument("--include-pack", default="", help="Comma-separated starter packs to include (e.g. retail,transport,subs)")
    ap.add_argument("--input", required=True, help="Path to input CSV file")
    ap.add_argument("--output", help="Path to output CSV file. Required except in impact mode (--impact-rules), which writes no categorised output.")
    ap.add_argument("--map", dest="map_path", help="Optional header mapping JSON. If omitted, default packaged map is used when available.")
    ap.add_argument("--audit", help="Optional path to write audit.json")
    ap.add_argument("--audit-mode", choices=["none", "lite", "full"],
                    default=os.environ.get("FINLANG_AUDIT_MODE", "lite"),
                    help="Audit verbosity (overrides FINLANG_AUDIT_MODE).")
    # The API requests the parser's own counts in its private request directory.
    ap.add_argument("--_input-stats", dest="input_stats", type=Path, help=argparse.SUPPRESS)
    ap.add_argument("--headless", action="store_true", help="Suppress console status messages")
    ap.add_argument("--fastio", action="store_true", help="Use pyarrow engine for fast CSV IO")
    ap.add_argument("--timings", action="store_true", help="Print per-stage timing breakdown")
    

    # Internationalization and Strictness (RC1 Requirements)
    ap.add_argument("--strict-parse", action="store_true", help="Fail fast on mixed delimiters, bad headers, or excessive drops.")
    ap.add_argument("--fail-threshold", type=float, default=0.01, help="Max allowed fraction of input rows dropped (0 in strict).")
    # Updated default and help text to include 'auto'
    ap.add_argument("--encoding", default="utf-8-sig", help="Input file encoding (e.g. 'utf-8', 'latin-1', 'auto'). Default: utf-8-sig.")
    ap.add_argument("--decimal", default=".", help="Decimal separator for numeric fields (e.g., '.').")
    ap.add_argument("--thousands", default=None, help="Thousands separator for numeric fields (e.g., ',').")
    ap.add_argument("--dayfirst", action="store_true", help="Read ambiguous dates day-first: 05/01/2026 means 5 January. The default is month-first (1 May).")
    ap.add_argument(
        "--reconcile-date-format",
        help=(
            # NB: argparse %-formats help strings, so literal % must be
            # doubled. An unescaped '%d/%m/%Y' here crashes --help outright.
            "Explicit strftime format for dates in the ML output (e.g. "
            "'%%d/%%m/%%Y'). The ML file is a separate system's export and may "
            "use a different convention from --input. Omit to infer from the "
            "column; FinLang warns if every value is ambiguous."
        ),
    )
    ap.add_argument("--date-format", default=None, help="Explicit strftime format for date parsing.")
    ap.add_argument("--input-safe-text", action="store_true", help="Decode spreadsheet protection when rereading a FinLang export. Leave off for raw bank files.")
    ap.add_argument("--output-text-format", choices=["legacy", "reversible"], default="legacy",
                    help="Spreadsheet-protected text format. Legacy keeps historical CSV bytes; reversible preserves literal leading apostrophes on re-import.")
    ap.add_argument("--output-encoding", default="utf-8", help="Encoding for output CSV (e.g., 'utf-8', 'utf-8-sig').")

    # Verification flags (v0.7.6) — post-engine integrity check
    ap.add_argument("--verify", action="store_true", help="Fast SHA-256 integrity verification after engine run.")
    ap.add_argument("--verify-full", action="store_true", help="Full integrity verification (fingerprint + field comparison).")
    ap.add_argument("--verify-output-dir", default=None, help="Directory for verification artifacts (JSON report + proof CSV). Requires --verify or --verify-full.")

    # Reconciliation flags (v0.7.8, SOL-040) — independent ML validation layer
    ap.add_argument("--reconcile", default=None, help="Path to ML output CSV to reconcile against. Requires --audit and --audit-mode full.")
    ap.add_argument("--reconcile-fields", default="category", help="Comma-separated fields to compare. Default: category.")
    ap.add_argument("--reconcile-output-dir", default=None, help="Directory for reconciliation artifacts (JSON report + mismatches CSV).")
    ap.add_argument("--verify-html", action="store_true", help="Additionally emit a self-contained HTML integrity report (verify_report.html). Requires --verify or --verify-full, and --verify-output-dir.")
    ap.add_argument("--reconcile-html", action="store_true", help="Additionally emit a self-contained HTML report (reconcile_report.html). Requires --reconcile and --reconcile-output-dir.")
    ap.add_argument("--reconcile-identity-fields", default=None, help="Comma-separated fields to identity-check positionally before comparison (e.g. date,amount,counterparty). Misaligned rows = structural failure (exit 1), mismatch reporting suppressed. Requires --reconcile.")
    ap.add_argument("--reconcile-key", default=None, help="Comma-separated fields forming a composite key for key-based alignment (e.g. date,amount,counterparty). Replaces positional alignment: rows match by key, row counts may differ, unmatched rows are reported as orphans (exit 3). Duplicate keys = exit 1. Requires --reconcile; mutually exclusive with --reconcile-identity-fields.")

    # Impact analysis flags (SOL-105) — rule-change impact analysis
    ap.add_argument("--impact-rules", default=None, help="Path to a candidate .fin rulepack. Activates impact analysis: the input runs through both --rules (baseline) and this candidate; behavioural differences are reported with indicative amounts. Writes no categorised output. Exit 3 on behavioural change. Requires --impact-output-dir; mutually exclusive with --reconcile and --verify.")
    ap.add_argument("--impact-output-dir", default=None, help="Directory for impact-analysis artefacts. Required in impact mode; created if absent.")
    ap.add_argument("--impact-html", action="store_true", help="Additionally emit a self-contained HTML impact report (impact_report.html). Requires --impact-rules (and --impact-output-dir).")

    ap.epilog = (
    "Environment Variables:\n"
    "  FINLANG_SAFE_TEXT=0   Disable CSV injection protection (for benchmarking)\n"
    "  FINLANG_AUDIT_MODE    Default audit mode (none|lite|full)\n"
    )

    # Parse
    try:
        if args_list is not None:
            args = ap.parse_args(args_list)
        elif sys.argv[1:]:
            args = ap.parse_args()
        # Global state variables (GLOBAL_STRICT_PARSE, etc.) are removed entirely.
        # Configuration is passed explicitly via arguments.
        else:
            # If run without arguments
            ap.print_help()
            sys.exit(0)
    except SystemExit as e:
        # ArgumentParser calls sys.exit() on error or --help/--version. Propagate it.
        if e.code is not None:
            sys.exit(e.code)
        return

    # Validate separators (Exit codes reinstated for CLI behavior)
    if args.decimal is not None and len(args.decimal) != 1:
        print("FATAL: --decimal must be a single character '.' or ','.", file=sys.stderr); sys.exit(2)
    if args.thousands is not None and len(args.thousands) != 1:
        print("FATAL: --thousands must be a single character (e.g., ',' or '.').", file=sys.stderr); sys.exit(2)
    if args.decimal and args.thousands and args.decimal == args.thousands:
        print("FATAL: --decimal and --thousands cannot be the same.", file=sys.stderr); sys.exit(2)

    # Validate --verify-output-dir requires --verify or --verify-full
    if args.verify_output_dir and not (args.verify or args.verify_full):
        print("FATAL: --verify-output-dir requires --verify or --verify-full.", file=sys.stderr); sys.exit(2)

    # Validate --reconcile requires --audit and --audit-mode full (SOL-040 design point)
    if args.reconcile:
        if not args.audit:
            print("FATAL: --reconcile requires --audit for mismatch reasoning.", file=sys.stderr); sys.exit(2)
        if args.audit_mode != "full":
            print("FATAL: --reconcile requires --audit-mode full for mismatch reasoning.", file=sys.stderr); sys.exit(2)
        # Reject empty/whitespace-only --reconcile-fields at parse time
        _reconcile_fields_parsed = [s.strip() for s in args.reconcile_fields.split(",") if s.strip()]
        if not _reconcile_fields_parsed:
            print("FATAL: --reconcile-fields cannot be empty (got '%s')." % args.reconcile_fields, file=sys.stderr); sys.exit(2)
    if args.reconcile_output_dir and not args.reconcile:
        print("FATAL: --reconcile-output-dir requires --reconcile.", file=sys.stderr); sys.exit(2)
    # Identity guard (SOL-103): requires --reconcile; non-empty field list
    if args.reconcile_identity_fields is not None:
        if not args.reconcile:
            print("FATAL: --reconcile-identity-fields requires --reconcile.", file=sys.stderr); sys.exit(2)
        _identity_fields_parsed = [s.strip() for s in args.reconcile_identity_fields.split(",") if s.strip()]
        if not _identity_fields_parsed:
            print("FATAL: --reconcile-identity-fields cannot be empty (got '%s')." % args.reconcile_identity_fields, file=sys.stderr); sys.exit(2)
    # Key-based alignment (SOL-104): requires --reconcile; non-empty field
    # list; mutually exclusive with the positional identity guard
    if args.reconcile_key is not None:
        if not args.reconcile:
            print("FATAL: --reconcile-key requires --reconcile.", file=sys.stderr); sys.exit(2)
        if args.reconcile_identity_fields is not None:
            print("FATAL: --reconcile-key and --reconcile-identity-fields are mutually exclusive — one replaces positional alignment, the other guards it.", file=sys.stderr); sys.exit(2)
        _key_fields_parsed = [s.strip() for s in args.reconcile_key.split(",") if s.strip()]
        if not _key_fields_parsed:
            print("FATAL: --reconcile-key cannot be empty (got '%s')." % args.reconcile_key, file=sys.stderr); sys.exit(2)
    # An explicit ML date format only ever applies during identity/key
    # alignment (field comparison is raw-string). Silently ignoring an
    # explicit user instruction is the trap class this flag exists to close,
    # so an inert combination is fatal, not a no-op.
    if args.reconcile_date_format is not None:
        if not args.reconcile:
            print("FATAL: --reconcile-date-format requires --reconcile.", file=sys.stderr); sys.exit(2)
        if args.reconcile_identity_fields is None and args.reconcile_key is None:
            print("FATAL: --reconcile-date-format has no effect without --reconcile-identity-fields or --reconcile-key (positional field comparison does not parse dates). Remove the flag or add an alignment mode.", file=sys.stderr); sys.exit(2)
    # Impact analysis (SOL-105): analysis run, mutually exclusive with the
    # post-engine checks; writes no categorised output (--output not needed)
    if args.impact_rules:
        if args.reconcile:
            print("FATAL: --impact-rules and --reconcile are mutually exclusive — impact compares two rulepacks; reconcile compares against an external system.", file=sys.stderr); sys.exit(2)
        if args.verify or args.verify_full:
            print("FATAL: --impact-rules and --verify/--verify-full are mutually exclusive — impact expects differences by design.", file=sys.stderr); sys.exit(2)
        if not args.impact_output_dir:
            print("FATAL: --impact-rules requires --impact-output-dir.", file=sys.stderr); sys.exit(2)
    if args.impact_output_dir and not args.impact_rules:
        print("FATAL: --impact-output-dir requires --impact-rules.", file=sys.stderr); sys.exit(2)
    if args.impact_html and not args.impact_rules:
        print("FATAL: --impact-html requires --impact-rules (and --impact-output-dir).", file=sys.stderr); sys.exit(2)
    if not args.output and not args.impact_rules:
        print("FATAL: --output is required (impact mode is the only mode that writes no categorised output).", file=sys.stderr); sys.exit(2)
    # --reconcile-html requires BOTH --reconcile AND --reconcile-output-dir
    # (Branch 3 thinktank-mandated dual-flag validation: no place to write
    # the HTML without an output dir; no reconciliation to render without
    # --reconcile.)
    # --verify-html requires a verify mode AND an output directory to write into
    if args.verify_html:
        if not (args.verify or args.verify_full):
            print("FATAL: --verify-html requires --verify or --verify-full.", file=sys.stderr); sys.exit(2)
        if not args.verify_output_dir:
            print("FATAL: --verify-html requires --verify-output-dir.", file=sys.stderr); sys.exit(2)

    if args.reconcile_html:
        if not args.reconcile:
            print("FATAL: --reconcile-html requires --reconcile.", file=sys.stderr); sys.exit(2)
        if not args.reconcile_output_dir:
            print("FATAL: --reconcile-html requires --reconcile-output-dir.", file=sys.stderr); sys.exit(2)

    if not 0 <= args.fail_threshold <= 1:
        ap.error("--fail-threshold must be a finite fraction from 0 to 1")
    try:
        pack_names = [word.strip() for word in args.include_pack.split(",") if word.strip()]
        packs = [(name, _read_pack_resource(name)) for name in pack_names]
        bank_map = default_map_resource() if not args.map_path else None
        sources = [resource.source for _, resource in packs if resource]
        if bank_map:
            sources.append(bank_map.source)
        _check_output_paths(args, report_locks, sources)
    except (ValueError, OSError) as exc:
        ap.error(str(exc))

    # Check pyarrow if fastio is requested
    if args.fastio:
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            if not args.headless:
                print("   (Info: --fastio requires 'pyarrow'. Falling back to default IO behavior.)")
            args.fastio = False

    def log(msg: str):
        if not args.headless:
            print(msg, flush=True)

    t0 = time.perf_counter()
    combined_rules_path = None
    impact_combined_path = None
    # Initialize timing markers
    t_rules, t_read, t_norm, t_engine, t_write = t0, t0, t0, t0, t0


    try:
        # 1) Rules
        log("1. Parsing rules file(s)...")
        rules_files = args.rules or []

        combined_rules_path, rules = _combine_rules(rules_files, packs)
        if not combined_rules_path or not combined_rules_path.exists():
            sys.exit(2) # Exit if rule combination failed fatally

        if not args.headless:
            names = [r.get("name", "<unnamed>") for r in rules]
            preview = ", ".join(names[:10]) + (f", ... (+{len(names)-10})" if len(names) > 10 else "")
            print(f"-> Parsed {len(rules)} rule(s): {preview}")
        t_rules = time.perf_counter()

        # Resolve the date source before CSV readers can infer a numeric or UTC value.
        header_map: Optional[dict] = None
        if getattr(args, "map_path", None):
            try:
                header_map = load_header_map(args.map_path)
            except FileNotFoundError:
                print(f"(Warning) Mapping file not found: {args.map_path}. Continuing without it.", file=sys.stderr)
            except Exception as e:
                print(f"(Warning) Failed to load mapping file '{args.map_path}': {e}. Continuing.", file=sys.stderr)
        else:
            # (RC1a Patch): Ensure default map loading uses the robust, normalizing loader logic.
            try:
                header_map = load_header_map(default_resource=bank_map)
                if not args.headless and header_map:
                    print("-> Loaded default mapping: bank.map.json")
            except Exception as e:
                if not args.headless:
                    print(f"(Warning) Failed to load or normalize default mapping: {e}. Continuing.")
                header_map = {}

        # 2) Read CSV
        log(f"2. Loading {os.path.basename(args.input)}...")

        # Handle auto encoding detection
        input_encoding = args.encoding
        if input_encoding.lower() == "auto":
            input_encoding = _auto_pick_encoding(args.input, headless=args.headless)

        try:
            # Pass configuration explicitly to _read_csv_hardened
            df, structural_drops = _read_csv_hardened(
                args.input,
                encoding=input_encoding,
                fastio=args.fastio,
                header_map=header_map,
                decimal=args.decimal,
                thousands=args.thousands,
                headless=args.headless,
                strict_parse=args.strict_parse,
            )
        except FileNotFoundError:
            print(f"FATAL: Input CSV file not found at '{args.input}'", file=sys.stderr)
            sys.exit(1)
        except ValueError as e:
            # Catch specific errors from strict checks
            print(f"FATAL: Failed to read CSV '{args.input}': {e}", file=sys.stderr)
            sys.exit(2)
        except Exception as e:
            print(f"FATAL: Failed to read CSV '{args.input}': {type(e).__name__}: {e}", file=sys.stderr)
            sys.exit(1)
        split_amount = df.attrs.pop("bank_leg_amount", None)
        if args.input_safe_text:
            from finlang.utils.safe_text import decode_safe_frame
            df = decode_safe_frame(df)
        t_read = time.perf_counter()

        df = apply_header_map(df, header_map or {}, headless=args.headless)

        if split_amount is not None:
            df["amount"] = split_amount
            if not args.headless:
                print("-> Synthesized 'amount' from debit/credit columns (credit - debit, abs-safe)")

        elif "amount" in df.columns and not pd.api.types.is_numeric_dtype(df["amount"]):
            # If amount exists but is not numeric (hardened path), convert it.
            df["amount"] = _to_number(df["amount"], decimal=args.decimal, thousands=args.thousands)
        # If amount exists and is numeric (native path), it's already handled.

        # 4) Canonical normalization
        # Pass configuration explicitly to _normalize_canonical
        rows_read = len(df) + structural_drops
        missing_custom_memo = bool(args.map_path) and "memo" not in df.columns
        df = _normalize_canonical(
            df,
            headless=args.headless,
            dayfirst=args.dayfirst,
            date_format=args.date_format,
            strict_parse=args.strict_parse,
            fail_threshold=args.fail_threshold,
            structural_drops=structural_drops,
        )
        
        # Check if normalization failed fatally or dropped all rows.
        if df.empty:
            # If the returned DF does not have the required columns, it indicates a fatal error (missing columns or drop rate exceeded).
            # The specific error message was already printed in _normalize_canonical.
            if not REQUIRED_CANON.issubset(df.columns):
                 sys.exit(2)
            
            # Columns exist, but 0 rows (e.g. input file was empty or all data invalid but format OK)
            log("-> DataFrame is empty after normalization. Proceeding with 0 transactions.")
            # Proceed to engine/write steps with 0 rows.

        t_norm = time.perf_counter()

        # 4b) Impact analysis mode (SOL-105): one frame, two passes,
        # vectorised diff. Replaces the normal engine+write flow — an
        # analysis run, not a production run (no categorised output).
        candidate_rules = []
        if args.impact_rules:
            log("3. Impact analysis: parsing candidate rulepack...")
            impact_combined_path, candidate_rules = _combine_rules([args.impact_rules], [])
            if not impact_combined_path or not impact_combined_path.exists():
                sys.exit(2)
        input_warnings = []
        if missing_custom_memo and any(
            condition.lower().split(maxsplit=1)[:1] == ["memo"]
            for rule in (*rules, *candidate_rules) for condition in rule["match"]
        ):
            message = ("A rule matches on memo, but the custom map supplies no input memo. "
                       "Map your memo column if it should be used.")
            input_warnings.append(message)
            print(f"WARNING: {message}", file=sys.stderr)
        if args.input_stats:
            with args.input_stats.open("x", encoding="utf-8") as stats_file:
                json.dump({"rows_in": rows_read, "rows_dropped": rows_read - len(df),
                           "rows_malformed": structural_drops,
                           "input_warnings": input_warnings}, stats_file)

        if args.impact_rules:
            os.makedirs(args.impact_output_dir, exist_ok=True)

            from finlang.tools.impact import run_impact, format_summary
            log(f"4. Applying baseline ({len(rules)} rule(s)) and candidate "
                f"({len(candidate_rules)} rule(s)) to {len(df)} transaction(s)...")
            impact_result = run_impact(
                df, rules, candidate_rules,
                input_file=os.path.basename(args.input),
                baseline_rules_file=", ".join(
                    os.path.basename(p) for p in (args.rules or [])) or "(packs)",
                candidate_rules_file=os.path.basename(args.impact_rules),
                output_dir=args.impact_output_dir,
                # Hash the rule text each pass actually consumed (the
                # combined files) — ties the report to the reviewed text.
                baseline_hash_source=str(combined_rules_path),
                candidate_hash_source=str(impact_combined_path),
                emit_html=args.impact_html,
            )
            # The summary IS the deliverable of an impact run — printed
            # regardless of --headless (which suppresses status chatter).
            for line in format_summary(impact_result):
                print(line, flush=True)
            sys.exit(3 if impact_result.behavioural_changed else 0)

        # 5) Engine
        if not df.empty:
            log(f"3. Applying {len(rules)} rule(s) to {len(df)} transaction(s)...")
            # Prepare DF for engine (select relevant columns)
            engine_cols = [c for c in ["counterparty", "amount", "date", "memo", "category", "flags", "status", "exclude"] if c in df.columns]
            engine_df = df[engine_cols].copy()
            
            # Execute engine
            proc_engine_df, audit_log = run_audit(engine_df, rules, audit_mode=args.audit_mode)

            # Assign results back to original df (efficient update)
            for col in ("category", "flags", "status", "memo", "exclude"):
                if col in proc_engine_df.columns:
                    df[col] = proc_engine_df[col]
        else:
            log("3. Skipping engine (0 transactions).")
            audit_log = []
            
        t_engine = time.perf_counter()

        # 6) Writes
        log(f"4. Writing {len(df)} rows to {os.path.basename(args.output)}...")
        out_path = safe_write_csv(df, args.output, verbose=not args.headless, encoding=args.output_encoding,
                                  reversible=args.output_text_format == "reversible")

        audit_path = None
        if args.audit and args.audit_mode != "none":
            log(f"5. Writing {len(audit_log)} audit entries to {os.path.basename(args.audit)}...")
            audit_path = safe_write_json(audit_log, args.audit, verbose=not args.headless)
        t_write = time.perf_counter()

        # 7) Timing
        elapsed = time.perf_counter() - t0
        log("-" * 20)
        log("OK. Processing complete.")
        if out_path != args.output:
            log(f"   Output written to fallback: {out_path}")
        if audit_path and audit_path != args.audit:
            log(f"   Audit written to fallback:  {audit_path}")
        log(f"   Total execution time: {elapsed:.4f} seconds")

        if args.timings and not args.headless:
            # Use max(0, ...) to ensure non-negative timings
            print("   Breakdown (s):")
            print(f"     parse rules : {max(0, t_rules - t0):8.4f}")
            print(f"     read csv    : {max(0, t_read - t_rules):8.4f}")
            print(f"     normalize   : {max(0, t_norm - t_read):8.4f}")
            print(f"     engine      : {max(0, t_engine - t_norm):8.4f}")
            print(f"     write       : {max(0, t_write - t_engine):8.4f}")

        # --- Post-engine validation phases (v0.7.6 verify, v0.7.8 reconcile) ---
        # Per SOL-040 spec: verify and reconcile are orthogonal and report
        # independently. Both run regardless of which (if any) fails. Exit
        # code 3 if either fails.
        post_engine_failure = False

        if args.verify or args.verify_full:
            from finlang.tools.verify import run_verification

            verify_mode = "full" if args.verify_full else "fast"
            verify_result = run_verification(
                input_path=args.input,
                output_path=out_path,
                mode=verify_mode,
                output_dir=args.verify_output_dir,
                headless=args.headless,
                decimal=args.decimal,
                thousands=args.thousands,
                dayfirst=args.dayfirst,
                date_format=args.date_format,
                header_map=header_map or {},
                input_encoding=input_encoding,
                output_encoding=args.output_encoding,
                input_safe_text=args.input_safe_text,
                output_text_format=args.output_text_format if safe_text_enabled() else "raw",
            )
            if args.verify_html and args.verify_output_dir:
                from finlang.tools.verify_html import generate_html_report as _verify_html
                _verify_html(
                    verify_result,
                    os.path.join(args.verify_output_dir, "verify_report.html"),
                )
                if not args.headless:
                    print(f"-> Wrote verify_report.html to {args.verify_output_dir}")

            if not verify_result.success:
                post_engine_failure = True

        if args.reconcile:
            from finlang.tools.reconcile import run_reconciliation

            reconcile_fields = [s.strip() for s in args.reconcile_fields.split(",") if s.strip()]
            identity_fields = None
            if args.reconcile_identity_fields is not None:
                identity_fields = [
                    s.strip() for s in args.reconcile_identity_fields.split(",") if s.strip()
                ]
            key_fields = None
            if args.reconcile_key is not None:
                key_fields = [
                    s.strip() for s in args.reconcile_key.split(",") if s.strip()
                ]
            try:
                reconcile_result = run_reconciliation(
                    finlang_output=out_path,
                    ml_output=args.reconcile,
                    reconcile_fields=reconcile_fields,
                    output_dir=args.reconcile_output_dir,
                    audit_path=audit_path,
                    finlang_encoding=args.output_encoding,
                    original_text=df,
                    headless=args.headless,
                    emit_html=args.reconcile_html,
                    identity_fields=identity_fields,
                    key_fields=key_fields,
                    # The ML side is a separate system's CSV and may carry a
                    # different date convention from --input, so it gets its own
                    # format flag; otherwise reconcile infers from the column.
                    ml_date_format=args.reconcile_date_format,
                    original_flags=df["flags"].array if any(
                        field.lower() == "flags" for field in reconcile_fields) else None,
                )
            except FileNotFoundError as e:
                print(f"FATAL: {e}", file=sys.stderr)
                sys.exit(1)
            except ValueError as e:
                # Row count mismatch and similar structural problems
                print(f"FATAL: {e}", file=sys.stderr)
                sys.exit(1)
            if not reconcile_result.success:
                post_engine_failure = True

        if post_engine_failure:
            sys.exit(3)  # Distinct exit code for post-engine check failure

    except SystemExit as e:
        # Handle controlled exits
        if e.code != 0:
             # Avoid redundant messages if the error was already printed
             pass
        # Ensure the process exits with the correct code
        if e.code is not None:
            sys.exit(e.code)
            
    except Exception as e:
        # Catch unexpected errors during execution
        print(f"An unexpected error occurred during processing: {type(e).__name__}: {e}", file=sys.stderr)
        # Optionally print traceback for debugging
        # import traceback; traceback.print_exc(file=sys.stderr)
        sys.exit(1)
    finally:
        try:
            if combined_rules_path and combined_rules_path.exists():
                combined_rules_path.unlink()
        except Exception as e:
            if 'args' in locals() and not args.headless:
                print(f"(Warning) Could not delete temporary file {combined_rules_path}: {e}", file=sys.stderr)
        try:
            if impact_combined_path and impact_combined_path.exists():
                impact_combined_path.unlink()
        except Exception as e:
            if 'args' in locals() and not args.headless:
                print(f"(Warning) Could not delete temporary file {impact_combined_path}: {e}", file=sys.stderr)


if __name__ == "__main__":
    # Ensure compatibility with PYTHONWARNINGS=error policy
    if not sys.warnoptions:
        import warnings
        warnings.simplefilter("default")
    main()