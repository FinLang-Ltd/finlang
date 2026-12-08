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


class RetryDateReadWithC(ValueError):
    """The Arrow date projection could not be paired with the original rows."""


def canonical_date_header(columns):
    return next((name for name in columns if str(name).strip().lower() == "date"), None)


def _source_revision(path):
    stat = os.stat(path)
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def read_bank_csv(path, *, engine, date_header=canonical_date_header, **options):
    """Type only the mapped date column as text and preserve the reader's other dtypes."""
    if engine != "pyarrow":
        if options.get("dtype") is None:
            headers = pd.read_csv(path, engine=engine, nrows=0, **options).columns
            column = date_header(headers)
            if column is not None:
                options["dtype"] = {column: str}
        return pd.read_csv(path, engine=engine, **options)

    import pyarrow as pa
    import pyarrow.csv as arrow_csv

    revision = _source_revision(path)
    frame = pd.read_csv(path, engine=engine, **options)
    if not frame.columns.is_unique:
        # Arrow can retain exact duplicates. The standard reader assigns
        # positional suffixes before mapping, including any literal ".1" header.
        raise RetryDateReadWithC("Duplicate bank headers require the standard column names.")
    column = date_header(frame.columns)
    if column is None:
        return frame
    if options.get("dtype") is None and pd.api.types.is_string_dtype(frame[column]):
        return frame  # Arrow already inferred text from the source.

    # pandas applies dtype=str *after* Arrow inference. Recover just the raw
    # date field with the same Arrow CSV dialect and bad-record policy. Arrow
    # validates the complete record width before projecting the selected field.
    try:
        dates = arrow_csv.read_csv(
            path,
            read_options=arrow_csv.ReadOptions(encoding=options["encoding"]),
            parse_options=arrow_csv.ParseOptions(delimiter=options.get("sep", ","),
                                                 invalid_row_handler=lambda row: "skip"),
            convert_options=arrow_csv.ConvertOptions(include_columns=[column],
                                                     column_types={column: pa.string()}),
        )
    except (pa.ArrowInvalid, pa.ArrowKeyError, UnicodeError) as exc:
        raise RetryDateReadWithC("Could not read the original date column.") from exc
    if len(dates) != len(frame) or _source_revision(path) != revision:
        raise RetryDateReadWithC("The date projection and bank rows do not match.")
    frame[column] = dates.column(0).to_pandas().array
    return frame
