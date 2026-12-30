"""Export fixed, capped evidence files without following links from the benchmark."""

import os
import stat
import sys
from pathlib import Path

files = {
    "summary.md": 262144,
    "summary.json": 1 << 20,
    "rows.csv": 2 << 20,
    "events.jsonl": 16 << 20,
    "correctness.json": 2 << 20,
}


def main(root, name):
    if name not in files:
        raise ValueError("unsupported receipt")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open(root / "measure", flags | os.O_DIRECTORY)
    try:
        if name != "correctness.json":
            child = os.open("receipts", flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or not 0 < s.st_size <= files[name]:
                raise ValueError("invalid receipt")
            data = stream.read(files[name] + 1)
            if len(data) != s.st_size:
                raise ValueError("receipt size changed")
            sys.stdout.buffer.write(data)
    finally:
        os.close(directory)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError, IndexError):
        raise SystemExit(3) from None
