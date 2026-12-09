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


"""Count extra-width CSV records without shifting transaction fields."""
import csv
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Lock

import pandas as pd

from finlang.utils.csv_dates import RetryDateReadWithC, read_bank_csv


# csv.field_size_limit is interpreter-wide. Serialize the exceptional repair passes.
_repair_lock = Lock()


def _copy_valid_records(path, destination, *, encoding, delimiter):
    """Copy accepted records verbatim, including quoted newlines and short rows."""
    rejected = 0
    with open(path, encoding=encoding, newline="") as source, destination.open(
        "w", encoding=encoding, newline=""
    ) as output:
        record_lines = []

        def physical_lines():
            for line in source:
                record_lines.append(line)
                yield line

        width = None
        for fields in csv.reader(physical_lines(), delimiter=delimiter):
            if width is None and any(line.strip() for line in record_lines):
                width = len(fields)
            if width is not None and len(fields) > width:
                rejected += 1
            else:
                output.writelines(record_lines)
            record_lines.clear()
    return rejected


def read_bank_records(path, *, engine, **options):
    """Keep the native path for rectangular input. Count rejects on a recovery pass."""
    try:
        frame = read_bank_csv(path, engine=engine, on_bad_lines="error", **options)
        if not frame.empty and not isinstance(frame.index, pd.RangeIndex):
            # A wide first record can silently move its leading fields into an index.
            raise pd.errors.ParserError("The first record has more columns than the header.")
        return frame, 0
    except pd.errors.ParserError as exc:
        if engine == "pyarrow":
            # Arrow also rejects short records. The standard reader can pad them.
            raise RetryDateReadWithC("Check CSV record widths with the standard reader.") from exc
        with TemporaryDirectory(prefix="finlang-records-") as directory:
            filtered = Path(directory) / "records.csv"
            with _repair_lock:
                old_limit = csv.field_size_limit()
                try:
                    # Older Windows Python versions use a signed C long for this limit.
                    file_limit = min(Path(path).stat().st_size, 2**31 - 1)
                    csv.field_size_limit(max(old_limit, file_limit))
                    rejected = _copy_valid_records(path, filtered, encoding=options["encoding"],
                                                   delimiter=options.get("sep", ","))
                finally:
                    csv.field_size_limit(old_limit)
            if not rejected:
                raise
            return read_bank_csv(filtered, engine=engine, on_bad_lines="error", **options), rejected


def check_dropped_rows(*, total, invalid, malformed, strict, threshold, headless):
    """Apply one limit to all rejected input transactions."""
    stream = sys.stderr if headless else sys.stdout
    if malformed:
        print(f"-> Dropped {malformed} malformed CSV row(s) with more columns than the header", file=stream)
    if invalid:
        print(f"-> Dropped {invalid} row(s) with invalid date/amount", file=stream)
    dropped = malformed + invalid
    limit = 0.0 if strict else threshold
    if total and dropped / total > limit:
        phase = "import" if malformed else "normalization"
        prefix = "Strict parse: " if strict else ""
        print(f"{prefix}FATAL: Dropped {dropped}/{total} rows during {phase} (> {limit:.2%}).", file=sys.stderr)
        raise SystemExit(2)
