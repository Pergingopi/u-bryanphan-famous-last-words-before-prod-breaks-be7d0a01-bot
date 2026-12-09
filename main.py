#!/usr/bin/env python3
"""Famous Last Words Before Prod Breaks -- make.fun entry.

Writes one line -- the thing an AI coding agent says in the instant
before it breaks production -- to $MAKEFUN_OUTPUT_DIR/entry.txt
(default /output).

The program is split into two small pieces with one job each. A
:class:`LineGate` proves the line fits the competition gate (UTF-8
text, 1 to 140 characters, a single line, no control characters,
more than whitespace) before any file is touched. A
:class:`AtomicSink` then lands the bytes with a temp file in the
same directory plus os.replace, so a run either produces the exact
entry or leaves the previous output alone. Both pieces are
deterministic: the same bytes on every run, mode 0644.

Python 3.13 standard library only.
"""

import os
import tempfile
import time
from pathlib import Path

ENTRY = (
    "I already pushed the fix. The tests passed, the backups are "
    "theoretical, and prod is just staging with users."
)

OUTPUT_ENV = "MAKEFUN_OUTPUT_DIR"
DEFAULT_OUTPUT_DIR = "/output"
MAX_CHARS = 140
CONTROL_LIMIT = 0x20
DELETE_CHAR = 0x7F
TMP_PREFIX = ".entry-"
TMP_SUFFIX = ".tmp"
FILE_MODE = 0o644
MAX_STALE_RETRIES = 3
STALE_RETRY_DELAY = 0.05


class LineGate:
    """The competition gate, as a checklist that names every failure."""

    def __init__(self, max_chars=MAX_CHARS):
        self.max_chars = max_chars

    def problems(self, text):
        """Return every rule *text* breaks, as a list of messages."""
        found = []
        if not isinstance(text, str):
            return ["entry must be a string, got %s" % type(text).__name__]
        if not text:
            found.append("entry is empty")
        elif not text.strip():
            found.append("entry is only white space")
        if len(text) > self.max_chars:
            found.append(
                "entry is %d characters, over the %d-character limit"
                % (len(text), self.max_chars)
            )
        if "\n" in text or "\r" in text:
            found.append("entry must be a single line")
        for ch in text:
            code = ord(ch)
            if code < CONTROL_LIMIT or code == DELETE_CHAR:
                found.append(
                    "entry contains a control character (U+%04X)" % code
                )
                break
        try:
            text.encode("utf-8")
        except UnicodeEncodeError as exc:
            found.append("entry is not encodable as UTF-8: %s" % exc)
        return found

    def check(self, text):
        """Raise ValueError naming the first broken rule, if any."""
        bad = self.problems(text)
        if bad:
            raise ValueError("; ".join(bad))


class AtomicSink:
    """Write bytes to entry.txt atomically, with read-back proof."""

    def __init__(self, out_dir):
        self.out_dir = Path(out_dir)
        self.target = self.out_dir / "entry.txt"

    def prepare(self):
        """Create the output directory and sweep our own stale temps."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._sweep_stale_temps()

    def _sweep_stale_temps(self):
        """Unlink temp files our own earlier runs left behind.

        Only our unique prefix is touched; the output directory
        itself is never removed. A file that is briefly busy is
        retried a few times and then left alone -- a leftover temp
        file is harmless, a crash here would not be.
        """
        try:
            names = os.listdir(self.out_dir)
        except OSError:
            return
        for name in names:
            if not (name.startswith(TMP_PREFIX) and name.endswith(TMP_SUFFIX)):
                continue
            path = self.out_dir / name
            for attempt in range(MAX_STALE_RETRIES):
                try:
                    path.unlink()
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    if attempt == MAX_STALE_RETRIES - 1:
                        break
                    time.sleep(STALE_RETRY_DELAY)

    def write(self, data):
        """Land *data* as entry.txt via temp file + replace."""
        fd, tmp_name = tempfile.mkstemp(
            prefix=TMP_PREFIX, suffix=TMP_SUFFIX, dir=self.out_dir
        )
        tmp_path = Path(tmp_name)
        try:
            tmp_path.chmod(FILE_MODE)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if tmp_path.read_bytes() != data:
                raise ValueError("read-back verification failed")
            tmp_path.chmod(FILE_MODE)
            os.replace(tmp_path, self.target)
            self.target.chmod(FILE_MODE)
            self._fsync_dir()
        except BaseException:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise

    def _fsync_dir(self):
        """Flush the directory entry so the rename survives a crash."""
        dir_fd = os.open(self.out_dir, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def resolve_output_dir():
    """Return the output directory, falling back on a blank env value.

    An unset variable, an empty string, or a value that is only
    whitespace all mean the default. A value that names an existing
    file instead of a directory is rejected loudly rather than
    failing later inside mkdir.
    """
    raw = os.environ.get(OUTPUT_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_OUTPUT_DIR
    out_dir = raw.strip()
    if os.path.exists(out_dir) and not os.path.isdir(out_dir):
        raise NotADirectoryError(
            "%s names a file, not a directory: %r" % (OUTPUT_ENV, out_dir)
        )
    return out_dir


def main():
    LineGate().check(ENTRY)
    sink = AtomicSink(resolve_output_dir())
    sink.prepare()
    sink.write(ENTRY.encode("utf-8"))


if __name__ == "__main__":
    main()
