"""Bound diagnostic reads, retry transient failures once, and keep stderr private."""

import re
from pathlib import Path
import os
import subprocess
import time


TRANSIENT = re.compile(
    r"timeout|timed out|temporar|connection|websocket|service.?unavailable|"
    'too.?many.?requests|\x5cb(?:429|500|502|503|504)\x5cb',
    re.IGNORECASE,
)
MAX_STDERR_BYTES = 2048


def failure_stderr(value, limit=MAX_STDERR_BYTES):
    data = value if isinstance(value, bytes) else (value or "").encode("utf-8")
    chunk = data[:limit]
    os.umask(0o077)
    private = Path("ci-private")
    private.mkdir(mode=0o700, exist_ok=True)
    with (private / "diagnostic-stderr.log").open("ab") as capture:
        capture.write(chunk)
    return len(chunk)


def read(command, deadline, reject_stderr=False):
    remaining_stderr = MAX_STDERR_BYTES
    for attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, 0)
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    timeout=min(20, remaining), check=False)
        except subprocess.TimeoutExpired as error:
            remaining_stderr -= failure_stderr(error.stderr, remaining_stderr)
            if attempt == 0 and deadline - time.monotonic() > 1:
                time.sleep(1)
                continue
            raise
        except OSError as error:
            failure_stderr(str(error), remaining_stderr)
            raise
        if result.returncode or (reject_stderr and result.stderr):
            remaining_stderr -= failure_stderr(result.stderr, remaining_stderr)
            if attempt == 0 and TRANSIENT.search(result.stderr) and deadline - time.monotonic() > 1:
                time.sleep(1)
                continue
        return result
