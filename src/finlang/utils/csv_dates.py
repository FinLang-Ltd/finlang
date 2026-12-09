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


"""Keep the bank's date text intact until FinLang applies its date format."""
import os

import pandas as pd

from finlang.mapping.bank import amount_from_legs


class RetryDateReadWithC(ValueError):
    """The Arrow date projection could not be paired with the original rows."""


def canonical_date_header(columns):
    return next((name for name in columns if str(name).strip().lower() == "date"), None)


def _source_revision(path):
    stat = os.stat(path)
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def read_bank_csv(path, *, engine, bank_columns=None, number_format=(".", None), **options):
    """Keep source dates and debit/credit text available before CSV type inference."""
    def selected(headers):
        if bank_columns is None:
            return canonical_date_header(headers), {}
        return bank_columns(headers)

    revision = _source_revision(path)
    if engine != "pyarrow":
        probe = pd.read_csv(path, engine=engine, nrows=1, **{**options, "dtype": str})
        if not isinstance(probe.index, pd.RangeIndex):
            raise pd.errors.ParserError("The first bank record exceeds the header width.")
        date, legs = selected(probe.columns)
        if options.get("dtype") is None and date is not None:
            options["dtype"] = {date: str}
        frame = pd.read_csv(path, engine=engine, **options)
        if not legs:
            return frame
        # Never let native NA inference turn a bank's "N/A" into a blank leg.
        # The full read above has already validated record widths. Retain only
        # the source legs in this pass, even on a wide bank export.
        raw = pd.read_csv(path, engine=engine, usecols=list(legs.values()),
                          **{**options, "dtype": str, "keep_default_na": False})
    else:
        import pyarrow as pa
        import pyarrow.csv as arrow_csv

        frame = pd.read_csv(path, engine=engine, **options)
        if not frame.columns.is_unique:
            raise RetryDateReadWithC("Duplicate bank headers require the standard column names.")
        date, legs = selected(frame.columns)
        columns = list(legs.values())
        if date is not None and (options.get("dtype") is not None or not pd.api.types.is_string_dtype(frame[date])):
            columns.append(date)
        if not columns:
            return frame
        # pandas applies dtype=str after Arrow inference. Project the original
        # fields with the same record boundaries and source encoding.
        try:
            raw = arrow_csv.read_csv(
                path, read_options=arrow_csv.ReadOptions(encoding=options["encoding"]),
                parse_options=arrow_csv.ParseOptions(delimiter=options.get("sep", ","),
                                                     invalid_row_handler=lambda row: "skip"),
                convert_options=arrow_csv.ConvertOptions(include_columns=columns,
                                                         column_types={c: pa.string() for c in columns},
                                                         strings_can_be_null=False),
            ).to_pandas()
        except (pa.ArrowInvalid, pa.ArrowKeyError, UnicodeError) as exc:
            raise RetryDateReadWithC("Could not read original bank fields.") from exc

    if len(raw) != len(frame) or _source_revision(path) != revision:
        raise RetryDateReadWithC("Original bank fields and parsed rows do not match.")
    if engine == "pyarrow" and date in raw:
        frame[date] = raw[date].array
    if legs:
        source = raw[list(legs.values())].rename(columns={name: leg for leg, name in legs.items()})
        # Preserve native formatting of pass-through columns. The importer
        # consumes this amount before header mapping or any DataFrame copies.
        frame.attrs["bank_leg_amount"] = amount_from_legs(source, *number_format).array
    return frame
