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


"""Preserve bank CSV text until explicit field normalization."""

import pandas as pd

from finlang.mapping.bank import amount_from_legs


class RetryDateReadWithC(ValueError):
    """Read these irregular records with the standard CSV reader."""


def canonical_date_header(columns):
    return next((name for name in columns if str(name).strip().lower() == "date"), None)


def read_bank_csv(path, *, engine, bank_columns=None, number_format=(".", None), **options):
    """Read bank cells as written. Only mapped amounts and dates get typed later."""
    encoding = options.get("encoding", "utf-8-sig")
    delimiter = options.get("sep", ",")
    if engine == "pyarrow":
        import pyarrow as pa
        import pyarrow.csv as arrow_csv

        # pandas applies dtype=str after Arrow's inference, which loses leading
        # zeroes. Give the Arrow reader the source schema before reading the data.
        headers = pd.read_csv(path, encoding=encoding, sep=delimiter, nrows=0).columns
        try:
            table = arrow_csv.read_csv(
                path, read_options=arrow_csv.ReadOptions(encoding=encoding),
                parse_options=arrow_csv.ParseOptions(delimiter=delimiter, newlines_in_values=True),
                convert_options=arrow_csv.ConvertOptions(column_types={key: pa.string() for key in headers},
                                                         strings_can_be_null=False),
            )
        except (pa.ArrowInvalid, pa.ArrowKeyError, UnicodeError) as exc:
            raise RetryDateReadWithC("Read irregular bank records with the standard reader.") from exc
        if list(headers) != table.column_names:
            raise RetryDateReadWithC("Use the standard reader for repeated or unnamed bank headers.")
        frame = table.to_pandas()
    else:
        # The pandas C tokenizer discards everything after an embedded NUL.
        # The Python CSV reader preserves it for the canonical text sanitizer.
        if engine == "c":
            with open(path, "rb") as source:
                if any(b"\0" in chunk for chunk in iter(lambda: source.read(1024 * 1024), b"")):
                    engine = "python"
        options.update(dtype=str, keep_default_na=False)
        frame = pd.read_csv(path, engine=engine, **options)

    if bank_columns:
        _, legs = bank_columns(frame.columns)
        if legs:
            source = frame[list(legs.values())].rename(columns={name: leg for leg, name in legs.items()})
            frame.attrs["bank_leg_amount"] = amount_from_legs(source, *number_format).array
    return frame
