#!/usr/bin/env python3
"""Validate bounded acceptance records offline, without asserting approval."""

from datetime import datetime, timezone
import json
import re
import sys
from zoneinfo import ZoneInfo


CENTRAL = ZoneInfo("America/Chicago")


class EvidenceError(ValueError):
    def __init__(self, category):
        self.category = category
        super().__init__("acceptance evidence rejected")


def exact_fields(value, fields):
    if type(value) is not dict or set(value) != set(fields):
        raise EvidenceError("schema")


def unique_fields(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise EvidenceError("schema")
        value[key] = item
    return value


def invalid_constant(_value):
    raise EvidenceError("schema")


def timestamp(value):
    if type(value) is not str or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value,
    ):
        raise EvidenceError("schema")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise EvidenceError("schema") from None


def validate_evidence(raw, *, attempt, published_at, now):
    if type(raw) is not bytes or not 0 < len(raw) <= 4096:
        raise EvidenceError("schema")
    if any(byte not in (9, 10, 13) and not 32 <= byte <= 126 for byte in raw) or b"\\" in raw:
        raise EvidenceError("schema")
    try:
        record = json.loads(raw, object_pairs_hook=unique_fields, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        raise EvidenceError("schema") from None
    exact_fields(record, ("schema", "attempt", "m365", "teams"))
    if type(record["schema"]) is not int or record["schema"] != 1:
        raise EvidenceError("schema")
    if type(record["attempt"]) is not int or record["attempt"] <= 0:
        raise EvidenceError("schema")
    if type(attempt) is not int or attempt <= 0 or record["attempt"] != attempt:
        raise EvidenceError("stale")
    published, current = timestamp(published_at), timestamp(now)
    central_now = current.astimezone(CENTRAL)
    if central_now.hour >= 18:
        raise EvidenceError("window")
    intervals = []
    for name in ("m365", "teams"):
        surface = record[name]
        exact_fields(surface, ("started_at", "finished_at", "reset", "prechecks", "prompts"))
        for field in ("reset", "prechecks"):
            if type(surface[field]) is not str or surface[field] not in ("pass", "fail"):
                raise EvidenceError("schema")
            if surface[field] != "pass":
                raise EvidenceError("result")
        prompts = surface["prompts"]
        if type(prompts) is not list or len(prompts) != 5:
            raise EvidenceError("schema")
        for prompt in prompts:
            exact_fields(prompt, ("result", "connection_required"))
            if (
                type(prompt["result"]) is not str or prompt["result"] not in ("pass", "fail")
                or type(prompt["connection_required"]) is not bool
            ):
                raise EvidenceError("schema")
            if prompt["result"] != "pass":
                raise EvidenceError("result")
        start, finish = timestamp(surface["started_at"]), timestamp(surface["finished_at"])
        if not published <= start < finish <= current:
            raise EvidenceError("stale")
        if any(
            point.astimezone(CENTRAL).date() != central_now.date()
            or point.astimezone(CENTRAL).hour >= 18 for point in (start, finish)
        ):
            raise EvidenceError("window")
        intervals.append((start, finish))
    earlier, later = sorted(intervals)
    if earlier[1] > later[0]:
        raise EvidenceError("window")
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def main(args=None):
    args = sys.argv[1:] if args is None else args
    category = "internal"
    try:
        if len(args) != 3 or not re.fullmatch(r"[1-9][0-9]*", args[0]):
            raise EvidenceError("schema")
        try:
            attempt = int(args[0])
        except ValueError:
            raise EvidenceError("schema") from None
        validate_evidence(
            sys.stdin.buffer.read(4097), attempt=attempt, published_at=args[1], now=args[2],
        )
    except EvidenceError as error:
        if error.category in {"schema", "stale", "window", "result"}:
            category = error.category
    except KeyboardInterrupt:
        category = "interrupted"
    except Exception:
        pass
    else:
        print("acceptance evidence: valid (format only)")
        return 0
    print(f"acceptance evidence: failure ({category})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
