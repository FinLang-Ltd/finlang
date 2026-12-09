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

"""Reversible spreadsheet protection for text exported by FinLang."""
import os

import pandas as pd


_DANGER = ("=", "+", "-", "@", "\t")


def safe_text_enabled() -> bool:
    return os.getenv("FINLANG_SAFE_TEXT", "1").lower() not in ("0", "false", "no")


def encode_safe_value(value: str, *, reversible: bool = True) -> str:
    prefix = value.lstrip("'") if reversible else value
    if prefix.lstrip(" ").startswith(_DANGER):
        return "'" + value
    return value


def decode_safe_value(value: str) -> str:
    if value.startswith("'") and value.lstrip("'").lstrip(" ").startswith(_DANGER):
        return value[1:]
    return value


def encode_safe_text(series: pd.Series, *, reversible: bool = True) -> pd.Series:
    pattern = r"^'* *[=+\-@\t]" if reversible else r"^ *[=+\-@\t]"
    mask = series.str.match(pattern, na=False)
    return series.where(~mask, "'" + series) if mask.any() else series


def decode_safe_text(series: pd.Series) -> pd.Series:
    mask = series.str.match(r"^'+ *[=+\-@\t]", na=False)
    return series.where(~mask, series.str.slice(1)) if mask.any() else series


def has_legacy_ambiguity(frame: pd.DataFrame) -> bool:
    return any(frame[column].str.match(r"^'+ *[=+\-@\t]", na=False).any()
               for column in frame.select_dtypes(include=["object", "string"]))


def decode_safe_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Decode only when the caller identifies the input as a protected export."""
    decoded = frame.copy()
    for column in frame.select_dtypes(include=["object", "string"]):
        decoded[column] = decode_safe_text(frame[column])
    return decoded
