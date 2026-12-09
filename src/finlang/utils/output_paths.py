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

"""Prevent a job from writing over its source data or another result."""
from pathlib import Path


def require_distinct_outputs(inputs, outputs):
    """Allow shared read-only inputs, and reject path, symlink and hard-link aliases."""
    seen_paths = {}
    seen_files = {}
    def remember(value, is_output):
        if value is None:
            return
        path = Path(value).resolve()
        try:
            stat = path.stat()
        except FileNotFoundError:
            identity = None
        else:
            identity = (stat.st_dev, stat.st_ino) if stat.st_ino else None
        previous = seen_paths.get(path) or seen_files.get(identity)
        if is_output and previous is not None:
            raise ValueError(f"Output {value!s} overlaps {previous!s}. Choose a separate destination.")
        seen_paths[path] = value
        if identity is not None:
            seen_files[identity] = value

    for source in inputs:
        remember(source, False)
    for destination in outputs:
        remember(destination, True)
