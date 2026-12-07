#!/usr/bin/env python3
"""Select an already cached Python 3.12 without exporting runner paths."""

import os
from pathlib import Path
import re
import subprocess
import sys


def main():
    try:
        root = Path(__file__).resolve().parents[2]
        cache = Path(os.environ["RUNNER_TOOL_CACHE"]) / "Python"
        versions = sorted(
            (path for path in cache.iterdir()
             if path.is_dir() and re.fullmatch(r"3\.12\.[0-9]+", path.name)),
            key=lambda path: int(path.name.split(".")[2]), reverse=True,
        )
        for version in versions:
            binary = version / "x64/bin/python3.12"
            if not binary.is_file():
                continue
            result = subprocess.run(
                [str(binary), "-I", "-c",
                 "import sys;sys.exit(sys.version_info[:2]!=(3,12))"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30, check=False,
            )
            if result.returncode:
                continue
            destination = root / ".ci-python"
            destination.mkdir(mode=0o700)
            (destination / "python").symlink_to(binary.resolve())
            return 0
    except BaseException:
        pass
    return 1


if __name__ == "__main__":
    sys.exit(main())
