"""Stream CI diagnostics without endpoints or private identity values."""

from html import unescape
from html.entities import html5
import json
import re
import sys
from urllib.parse import unquote


ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
URL = re.compile('(?i)\x5cb(?:https?|wss?)://[^\\s<>\\"\'\\\\]+')
ARM = re.compile(r"(?i)/subscriptions/[^\s<>\"'\\]+")
GUID = re.compile(r"(?i)[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
COMPACT_ID = re.compile(r"(?i)[0-9a-f]{32,}")
EMAIL = re.compile(r"[^\s<>\"'()[\]{},;:@/\\]+@[^\s<>\"'()[\]{},;:@/\\]+", re.IGNORECASE)
JSON_ESCAPE = re.compile(r'(?:\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))+')
HTML_NAMES = sorted({name.removesuffix(";") for name in html5}, key=lambda name: (-len(name), name))
HTML_ENTITY = re.compile(r"&(?:#(?:[xX][0-9a-fA-F]+|[0-9]+);?|(?:"
                         + "|".join(HTML_NAMES) + r");?)")
HOST = re.compile(
    '(?i)\x5cb(?:(?:[a-z0-9_-]+\\.){2,}[a-z]{2,63}|'
    '(?:[a-z0-9_-]+\\.)+(?:com|net|org|io|ai|cloud|dev))\x5cb(?::\\d+)?'
)
ADDRESS_RUN = re.compile(r"[0-9a-f:.%\[\]]+", re.IGNORECASE)
OPAQUE_TAIL = re.compile(r"""[^\s/{}(),;"'\\<>]+""")
CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
SAFE_ADDRESS_RUNS = {
    "clock-hms": re.compile(CLOCK),
    "clock-hms-fraction": re.compile(CLOCK + r"\.[0-9]{1,7}"),
}


def address_runs(text):
    position = 0
    while match := ADDRESS_RUN.search(text, position):
        start, end = match.span()
        position = end
        run = match[0]
        if run.count(":") < 2 and run.count(".") < 3:
            continue
        if any(pattern.fullmatch(run) for pattern in SAFE_ADDRESS_RUNS.values()):
            continue
        # Decoding can consume a zone's percent sign; its remaining token is still private.
        tail = OPAQUE_TAIL.match(text, end)
        if tail:
            end = tail.end()
            position = end
        yield start, end


def normalize(text):
    for _ in range(4):
        decoded = unquote(text)
        decoded = JSON_ESCAPE.sub(lambda match: json.loads('"' + match[0] + '"'), decoded)
        decoded = HTML_ENTITY.sub(lambda match: unescape(match[0].removesuffix(";") + ";"), decoded)
        decoded = ANSI.sub("", decoded)
        if decoded == text:
            return decoded
        text = decoded
    raise ValueError("Diagnostic decoding did not reach a fixed point within four rounds.")


def canonicalize(text):
    decoded = normalize(text)
    # Even one opaque character must trigger whole-run redaction, not split an identifier.
    return "".join(character if character == '\x09' or " " <= character <= "~" else "::"
                   for character in decoded)


class Redactor:
    def __init__(self):
        self.names = set()
        self.resources = None

    def add_names(self, names):
        self.names.update(canonicalize(name) for name in names)
        alternatives = "|".join(re.escape(name) for name in sorted(self.names, key=len, reverse=True))
        if alternatives:
            self.resources = re.compile(rf"(?:{alternatives})(?:--[a-z0-9-]+)?", re.IGNORECASE)

    def redact(self, line):
        if any(character not in '\n\x09' and not " " <= character <= "~" for character in line):
            raise ValueError("Redaction requires canonical ASCII with only framing newlines.")
        rules = [
            (URL, "[redacted endpoint]"), (ARM, "[redacted ARM resource]"),
            (GUID, "[redacted ID]"), (COMPACT_ID, "[redacted ID]"),
            (EMAIL, "[redacted address]"), (HOST, "[redacted host]"),
        ]
        if self.resources:
            rules.append((self.resources, "[redacted resource]"))
        # Merge matches on the original text so one replacement cannot hide another identity.
        matches = [(match.start(), match.end(), replacement)
                   for pattern, replacement in rules for match in pattern.finditer(line)]
        matches.extend((start, end, "[redacted IP address]")
                       for start, end in address_runs(line))
        matches.sort(key=lambda match: (match[0], -match[1]))
        spans = []
        for start, end, replacement in matches:
            if spans and start <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], end)
            else:
                spans.append([start, end, replacement])
        parts = []
        cursor = 0
        for start, end, replacement in spans:
            parts.extend((line[cursor:start], replacement))
            cursor = end
        parts.append(line[cursor:])
        return "".join(parts)


if __name__ == "__main__":
    redactor = Redactor()
    for line in sys.stdin:
        print(redactor.redact(canonicalize(line.removesuffix("\n"))), flush=True)
