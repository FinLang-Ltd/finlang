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


"""Prepare a tool's report directory for one run."""
import os
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from inspect import signature
from pathlib import Path
from threading import get_ident

from finlang.utils.output_paths import require_distinct_outputs


LOCK_FILE = ".finlang-reports.lock"
_held = ContextVar("finlang_report_locks", default=frozenset())


@contextmanager
def report_directory_lock(directory):
    """Hold a process-released lock from cleanup through the final report write."""
    if directory is None:
        yield
        return
    folder = Path(directory).resolve()
    key = (os.getpid(), get_ident(), folder)
    held = _held.get()
    if key in held:
        yield  # the CLI already owns the lock for this synchronous job
        return
    folder.mkdir(parents=True, exist_ok=True)
    # Keep this stable pathname across runs. Unlinking a lock file can let two
    # POSIX processes lock different inodes for the same report directory.
    with (folder / LOCK_FILE).open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError(f"Report directory is busy or cannot be locked: {folder}") from error
        token = _held.set(held | {key})
        try:
            yield
        finally:
            _held.reset(token)
            # Closing the handle releases the lock, also on process termination.


def managed_reports(names, input_arguments, *, independent_pair=False):
    """Protect direct module calls and calls nested inside a CLI job alike."""
    def decorate(function):
        parameters = signature(function)

        @wraps(function)
        def run(*args, **kwargs):
            values = parameters.bind(*args, **kwargs).arguments
            if independent_pair:
                source, reference = (values[arg] for arg in input_arguments[:2])
                require_distinct_outputs((source,), (reference,))
            directory = values.get("output_dir")
            if directory is None:
                return function(*args, **kwargs)
            paths = [Path(directory) / name for name in names]
            inputs = [values.get(arg) for arg in input_arguments]
            require_distinct_outputs(inputs, [*paths, Path(directory) / LOCK_FILE])
            with report_directory_lock(directory):
                for path in paths:
                    path.unlink(missing_ok=True)
                return function(*args, **kwargs)

        return run
    return decorate
