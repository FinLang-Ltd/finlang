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


"""Interpret bank dates using the selected order for each individual payment."""
from __future__ import annotations

import re
import warnings

import pandas as pd


# Match the date prefix only, preserving an optional time and offset.
_WEEKDAY_PREFIX = re.compile(
    r"^(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|"
    r"sat(?:urday)?|sun(?:day)?)(?:\s*,\s*|\s+)", re.IGNORECASE,
)
_SEPARATOR = r"(?:\s*[-/.,]\s*|\s+)"
_DATE_END = r"(?=$|[Tt\s]|,\s*\d)"
LOCAL_DATE_PREFIX = re.compile(
    rf"^(\d{{1,2}}){_SEPARATOR}(\d{{1,2}}){_SEPARATOR}(\d{{4}}|\d{{2}}){_DATE_END}"
)
COMPACT_LOCAL_PREFIX = re.compile(rf"^(\d{{2}})(\d{{2}})(\d{{2}}){_DATE_END}")
_YEAR_FIRST = re.compile(
    rf"^(?:\d{{4}}{_SEPARATOR}\d{{1,2}}{_SEPARATOR}\d{{1,2}}|\d{{8}}){_DATE_END}"
)
_TIME_START = re.compile(r"t(?=\d)|\s+(?=\d{1,2}(?::|\s*[ap]m\b))", re.IGNORECASE)
_MONTH_NAME = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b", re.IGNORECASE,
)


def strip_date_weekday(text: str) -> str:
    """Remove optional weekday metadata before interpreting a numeric date."""
    return _WEEKDAY_PREFIX.sub("", text, count=1)


def _input_text(value, dayfirst: bool, date_format: str | None) -> str | None:
    text = str(value).strip()
    if date_format and date_format != "mixed":
        return text
    text = strip_date_weekday(text)
    if _YEAR_FIRST.match(text):
        return text
    local = LOCAL_DATE_PREFIX.match(text) or COMPACT_LOCAL_PREFIX.match(text)
    if local:
        first, second, year = local.groups()
        month, day = (second, first) if dayfirst else (first, second)
        if not 1 <= int(month) <= 12:
            return None
        suffix = text[local.end():].lstrip(",")
        if len(year) == 4:
            return f"{year}-{month.zfill(2)}-{day.zfill(2)}{suffix}"
        return f"{month}/{day}/{year}{suffix}"

    # Only a named month can use the free-form parser: require both a day and
    # a year. Otherwise pandas can invent the missing date or guess its order.
    date_part = _TIME_START.split(text, maxsplit=1)[0]
    if _MONTH_NAME.search(date_part):
        numbers = re.findall(r"\d+", date_part)
        if len(numbers) == 2 and any(len(n) in (2, 4) for n in numbers):
            return text
    return None


def parse_input_date(value, *, dayfirst: bool = False, date_format: str | None = None):
    """Parse one date and keep the local wall time of an offset timestamp."""
    text = _input_text(value, dayfirst, date_format)
    if text is None:
        return pd.NaT
    parsed = pd.to_datetime(text, format=date_format or "mixed", errors="coerce")
    return parsed.tz_localize(None)


def parse_input_dates(values: pd.Series, *, dayfirst: bool = False, date_format: str | None = None) -> pd.Series:
    """Parse each distinct input once. A neighbouring row cannot set its format."""
    codes, unique = pd.factorize(values, use_na_sentinel=False)
    texts = pd.Series(unique).map(lambda value: _input_text(value, dayfirst, date_format))
    try:
        with warnings.catch_warnings():
            # pandas 2 announces the same mixed-offset condition that pandas 3 raises.
            warnings.filterwarnings("error", message="In a future version of pandas, parsing datetimes "
                                    "with mixed time zones", category=FutureWarning)
            parsed = pd.to_datetime(texts, format=date_format or "mixed", errors="coerce")
    except (FutureWarning, ValueError):
        parsed = None
    if parsed is None or not pd.api.types.is_datetime64_any_dtype(parsed):
        parsed = pd.Series(unique).map(
            lambda value: parse_input_date(value, dayfirst=dayfirst, date_format=date_format)
        )
    else:
        parsed = parsed.dt.tz_localize(None)
    return pd.Series(parsed.array.take(codes), index=values.index, name=values.name)
